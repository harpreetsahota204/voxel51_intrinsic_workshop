#!/usr/bin/env bash
# Record N OMTS cycles in simulation, each as its own episode with an outcome.
#
# For each cycle: start an odograph recorder, run one OMTS cycle, stop the
# recorder (which closes the MCAP), write outcome.json, and optionally add the
# episode to a Voxel51 dataset. After a failed or timed-out cycle it resets the
# simulated world so the next cycle (or run) starts clean. Ctrl-C stops the cycle in
# progress, saves it as "interrupted", and keeps every finished episode.
#
# Each episode lands in <recordings>/episodes/<name>_<NNN>/:
#   <name>_<NNN>.mcap   everything the recorder heard during the cycle
#   outcome.json        what happened (see README.md for each field)
#   cycle.log           the cycle's full output
#   recorder.log        the recorder's output
#
# Needs: podman, uv, inctl, kubectl, bazel, the OMTS checkout the sim was deployed from,
# and the publisher containers from README.md running.
set -euo pipefail

usage() {
  cat <<'EOF'
Usage: record_cycle.sh -n N --omts DIR [options]

  -n N                 cycles to record (required)
  --omts DIR           the OMTS checkout the sim was deployed from (required)
  --name PREFIX        episode name prefix (default: cycles_<UTC date-time>)
  --recordings DIR     where perception/ is synced and episodes/ is written
                       (default: $RECORDINGS_DIR, else ~/recordings)
  --config PATH        OMTS app config, relative to --omts
                       (default: configs/omts_objects/app_config.yaml)
  --address HOST:PORT  Intrinsic solution address (default: localhost:17080)
  --timeout SECONDS    stop a cycle that runs longer than this (default: 360)
  --part NAME          part name for outcome.json (default: read from OMTS)
  --dataset NAME       add each episode to this Voxel51 dataset; runs
                       add_episodes.py with $FIFTYONE_PYTHON (default: python3)
  -h, --help           show this help
EOF
}

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
num_cycles=""
omts=""
name="cycles_$(date -u +%Y%m%d_%H%M%S)"
recordings="${RECORDINGS_DIR:-$HOME/recordings}"
config="configs/omts_objects/app_config.yaml"
address="localhost:17080"
timeout_s=360
part=""
dataset=""

while (($#)); do
  case "$1" in
    -n) num_cycles="$2"; shift 2 ;;
    --omts) omts="$2"; shift 2 ;;
    --name) name="$2"; shift 2 ;;
    --recordings) recordings="$2"; shift 2 ;;
    --config) config="$2"; shift 2 ;;
    --address) address="$2"; shift 2 ;;
    --timeout) timeout_s="$2"; shift 2 ;;
    --part) part="$2"; shift 2 ;;
    --dataset) dataset="$2"; shift 2 ;;
    -h | --help) usage; exit 0 ;;
    *) echo "unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

if [[ ! "$num_cycles" =~ ^[1-9][0-9]*$ || -z "$omts" ]]; then
  usage >&2
  exit 2
fi
for tool in podman uv inctl kubectl bazel timeout; do
  command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done
[[ -f "$omts/$config" ]] || { echo "no OMTS config at $omts/$config" >&2; exit 2; }

# Absolute paths: the recorder container mounts them, and a relative path would
# resolve against whatever directory a background shell happens to be in.
omts=$(realpath "$omts")
mkdir -p "$recordings/episodes"
recordings=$(realpath "$recordings")
episodes="$recordings/episodes"

# The recorder is the odograph ROS bridge, on its own port so the live bridge
# (8765) keeps running. It skips /tf_sim, which sim_tf_relay.py republishes as /sim/tf.
recorder=record-cycle-recorder
recorder_image="${RECORDER_IMAGE:-localhost/omts-recorder:latest}"
ros_env=(--network host -e RMW_IMPLEMENTATION=rmw_zenoh_cpp
  -e 'ZENOH_CONFIG_OVERRIDE=mode="client";connect/endpoints=["tcp/127.0.0.1:17447"]')

# Seconds to keep recording after a cycle ends, so the last perception dump
# (synced every 2 s) and the final arm position make it into the episode.
settle_s=5

log() { echo "[$(date +%H:%M:%S)] $*"; }

start_recorder() {
  local dir=$1 episode=$2
  podman run -d --name "$recorder" "${ros_env[@]}" -v "$dir":/rec "$recorder_image" \
    --port 8766 --exclude /tf_sim --record "/rec/$episode.mcap" >/dev/null
  # Wait until it subscribes to the topics that matter, or the episode would
  # start late. Discovery takes from 2 to about 20 s.
  local waited logs
  for waited in $(seq 60); do
    # Read the log into a variable first: `podman logs | grep -q` fails under
    # pipefail when grep exits early and podman gets SIGPIPE.
    logs=$(podman logs "$recorder" 2>&1)
    if [[ "$logs" == *"bridging /sim/tf "* && "$logs" == *"bridging /camera/rgb "* ]]; then
      return 0
    fi
    sleep 1
  done
  podman logs "$recorder" >"$dir/recorder.log" 2>&1 || true
  echo "recorder did not see /sim/tf and /camera/rgb after ${waited} s; are the publisher containers running?" >&2
  return 1
}

stop_recorder() {
  local dir=$1
  podman container exists "$recorder" || return 0
  # Stopping lets the bridge finish and close the MCAP; 60 s covers a large file.
  podman stop -t 60 "$recorder" >/dev/null
  podman logs "$recorder" >"$dir/recorder.log" 2>&1 || true
  podman rm "$recorder" >/dev/null
}

wait_for_sim() {
  # A reset can restart the simulator pod a few seconds after it returns, and
  # the camera and executive need a few seconds more once it is back. A cycle
  # started too early fails with "Cannot start operation" or no camera.
  sleep 15
  kubectl wait --for=condition=Ready pod --all -n app-resources --timeout=300s >/dev/null
  sleep 15
}

world_reset() {
  # A reset sometimes crashes the simulator on its way down; Kubernetes
  # restarts it, and resets fail with "Connection refused" for about 40 s.
  local try
  for try in 1 2 3 4 5 6; do
    if inctl world reset --address="$address" >/dev/null 2>&1; then
      log "world reset"
      wait_for_sim
      return 0
    fi
    log "world reset failed (try $try)"
    # After repeated crashes Kubernetes waits longer before each restart (up
    # to 5 min), so wait for the pods instead of a fixed pause.
    sleep 15
    kubectl wait --for=condition=Ready pod --all -n app-resources --timeout=300s >/dev/null 2>&1 || true
  done
  return 1
}

# Ctrl-C (or a TERM) asks the running cycle to stop. OMTS then suspends the
# robot's plan in the executive and exits; the loop below saves the episode
# and stops. `wait` returns early when a trap fires, so the cycle runs in the
# background and is waited on.
interrupted=0
cycle_pid=""
on_signal() {
  interrupted=1
  [[ -n "$cycle_pid" ]] && kill -INT "$cycle_pid" 2>/dev/null || true
}
trap on_signal INT TERM
# Never leave our recorder running, whatever stops the script.
trap 'podman rm -f "$recorder" >/dev/null 2>&1 || true' EXIT

if podman container exists "$recorder"; then
  echo "container $recorder already exists (left by an earlier run?); remove it with: podman rm -f $recorder" >&2
  exit 1
fi

passed=0
for ((i = 1; i <= num_cycles; i++)); do
  if ((interrupted)); then
    log "stopped by Ctrl-C before cycle $i"
    exit 130
  fi
  episode=$(printf '%s_%03d' "$name" "$i")
  dir="$episodes/$episode"
  if [[ -e "$dir" ]]; then
    echo "$dir already exists; pick another --name" >&2
    exit 1
  fi
  mkdir -p "$dir"

  log "cycle $i/$num_cycles: $episode"
  start_recorder "$dir" "$episode"
  if ((interrupted)); then
    stop_recorder "$dir"
    log "stopped by Ctrl-C before cycle $i ran"
    exit 130
  fi

  started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
  # timeout sends SIGINT, the same as Ctrl-C, so OMTS suspends the plan
  # instead of leaving it running; it kills the cycle 30 s later if needed.
  (cd "$omts" && exec timeout --signal=INT --kill-after=30 "$timeout_s" \
    bazel run -c opt //src:omts_app -- --address="$address" \
    --config="$config" --num_cycles=1) >"$dir/cycle.log" 2>&1 &
  cycle_pid=$!
  # A trap interrupts `wait`; keep waiting until the cycle has really exited.
  exit_code=0
  wait "$cycle_pid" || exit_code=$?
  while kill -0 "$cycle_pid" 2>/dev/null; do
    exit_code=0
    wait "$cycle_pid" || exit_code=$?
  done
  cycle_pid=""
  ended=$(date -u +%Y-%m-%dT%H:%M:%SZ)

  sleep "$settle_s"
  stop_recorder "$dir"

  outcome_args=(--index "$i" --start "$started" --end "$ended" --exit-code "$exit_code"
    --perception-dir "$recordings/perception" --omts "$omts")
  [[ -n "$part" ]] && outcome_args+=(--part "$part")
  ((interrupted)) && outcome_args+=(--interrupted)
  status=$(uv run --quiet "$here/episode_outcome.py" "$dir" "${outcome_args[@]}")
  log "cycle $i/$num_cycles: $status (exit $exit_code), $dir"
  [[ "$status" == success ]] && passed=$((passed + 1))

  if [[ -n "$dataset" ]]; then
    "${FIFTYONE_PYTHON:-python3}" "$here/add_episodes.py" "$episodes" \
      --dataset "$dataset" --episode "$episode" ||
      log "could not add $episode to $dataset; add it later with: python add_episodes.py $episodes --dataset $dataset"
  fi

  if ((interrupted)); then
    log "stopped by Ctrl-C after $i cycle(s); run 'inctl world reset --address=$address' before the next run"
    exit 130
  fi
  # Reset after the last cycle too, so the next run starts from a clean world.
  if [[ "$status" != success ]]; then
    world_reset || { log "world reset kept failing; stopping"; exit 1; }
  fi
done

log "done: $passed of $num_cycles cycles succeeded, episodes in $episodes"
