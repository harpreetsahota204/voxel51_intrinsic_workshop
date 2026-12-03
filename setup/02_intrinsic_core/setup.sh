#!/usr/bin/env bash
# Installs Intrinsic Core and builds OMTS in simulation on a Nebius L40S machine.
#
# Run it on the machine, as intrinsic_core_user:   ./setup.sh
# Rerun it as often as you like: finished steps are skipped.
#
# Exit codes (also printed as the last line):
#   0   everything is set up
#   1   a step failed; its log is printed and saved under ~/omts_setup/logs
#   10  reconnect over SSH, then rerun (a group change needs a new login)
#   20  the OMTS build is running in the background; rerun later
#
# Steps, in order:
#   1 packages   apt packages and the adm group
#   2 sources    Intrinsic Core and OMTS at pinned release tags
#   3 k3s        local Kubernetes, via Intrinsic's setup_k3s.sh
#   4 nvidia     NVIDIA driver and GPU support in k3s, via setup_nvidia.sh
#   5 runtime    Intrinsic Core runtime and the inctl CLI
#   6 omts       build OMTS and deploy it in simulation (~1 hour, in tmux)

# The install_* functions are called by name from run_step ("install_$name").
# A directive before the first command applies to the whole file.
# shellcheck disable=SC2317

set -euo pipefail
cd "$(dirname "$0")"
source ./lib.sh
mkdir -p "$LOG_DIR" "$WORK_TMP"

finish() { echo "RESULT: $2"; exit "$1"; }

# Runs a step's install function unless its check already passes, logging the
# output to a file so the terminal stays readable.
run_step() {
  local number="$1" name="$2"
  local log="$LOG_DIR/${number}_${name}.log"
  if "check_$name"; then
    echo "[$number] $name: already done"
    return
  fi
  echo "[$number] $name: running (log: $log)"
  # Not `if ! install_...`: bash ignores `set -e` inside a tested command, so
  # a failing apt-get would not stop the step. Run it in a subshell with
  # errexit on, and read its status afterwards.
  local status=0
  set +e
  (set -e; "install_$name") >"$log" 2>&1
  status=$?
  set -e
  if [[ "$status" -ne 0 ]]; then
    echo "[$number] $name: FAILED. Last lines of $log:"
    tail -n 20 "$log"
    finish "$EXIT_FAILED" "failed at step $number ($name)"
  fi
  if ! "check_$name"; then
    # Installed, but the session lacks a new group: only a new login fixes it.
    if [[ "$name" == packages || "$name" == k3s ]]; then
      echo "[$number] $name: installed. Your user was added to a group."
      finish "$EXIT_RECONNECT" "reconnect over SSH, then rerun ./setup.sh"
    fi
    echo "[$number] $name: installed, but its check still fails. See $log"
    finish "$EXIT_FAILED" "check failed after step $number ($name)"
  fi
  echo "[$number] $name: done"
}

install_packages() {
  sudo apt-get update
  sudo apt-get install -y git git-lfs curl tmux util-linux-extra
  git lfs install
  sudo usermod -aG adm "$USER"
}

install_sources() {
  # Clean up a partial or wrong-version clone before cloning again.
  repo_at_tag "$CORE_DIR" "$CORE_TAG" || {
    rm -rf "$CORE_DIR"
    git clone --depth 1 --branch "$CORE_TAG" \
      https://github.com/intrinsic-ai/intrinsic-core.git "$CORE_DIR"
  }
  repo_at_tag "$OMTS_DIR" "$OMTS_TAG" || {
    rm -rf "$OMTS_DIR"
    git clone --depth 1 --branch "$OMTS_TAG" \
      https://github.com/intrinsic-ai/intrinsic-omts.git "$OMTS_DIR"
  }
}

install_k3s() { "$CORE_DIR/intrinsic_runtime/setup_k3s.sh"; }

install_nvidia() {
  sudo --preserve-env=DEBIAN_FRONTEND \
    "$CORE_DIR/intrinsic_runtime/setup_nvidia.sh"
}

install_runtime() {
  local release="https://github.com/intrinsic-ai/intrinsic-core/releases/download/$CORE_TAG"
  curl -fsSL -o "$WORK_TMP/intrinsic-base-linux-amd64.tar" \
    "$release/intrinsic-base-linux-amd64.tar"
  curl -fsSL -o "$WORK_TMP/inctl-linux-amd64" "$release/inctl-linux-amd64"
  sudo install -m 0755 "$WORK_TMP/inctl-linux-amd64" /usr/local/bin/inctl
  tar -C "$WORK_TMP" -xf "$WORK_TMP/intrinsic-base-linux-amd64.tar"
  (cd "$WORK_TMP" && TMPDIR="$WORK_TMP" ./intrinsic-base)
}

install_bazel() {
  command -v bazel >/dev/null && return
  curl -fsSL -o "$WORK_TMP/bazelisk" \
    https://github.com/bazelbuild/bazelisk/releases/latest/download/bazelisk-linux-amd64
  sudo install -m 0755 "$WORK_TMP/bazelisk" /usr/local/bin/bazelisk
  sudo ln -sf /usr/local/bin/bazelisk /usr/local/bin/bazel
}

# The build takes about an hour, longer than an SSH session or an agent's
# command timeout, so it runs in a detached tmux session. Its exit code lands
# in a file, which the next run of this script reads.
step_omts() {
  local log="$LOG_DIR/06_omts.log" exit_file="$STATE_DIR/06_omts.exit"
  if check_omts; then
    rm -f "$exit_file"
    echo "[6] omts: already done"
    return
  fi
  if tmux has-session -t "$BUILD_SESSION" 2>/dev/null; then
    echo "[6] omts: build in progress. Watch it: tmux attach -t $BUILD_SESSION"
    echo "    (detach again with Ctrl+B, then D). Last log line:"
    tail -c 400 "$log" | tr '\r' '\n' | grep -v '^\s*$' | tail -n 1
    finish "$EXIT_IN_PROGRESS" "build running; rerun ./setup.sh later"
  fi
  if [[ -f "$exit_file" && "$(cat "$exit_file")" != 0 ]]; then
    echo "[6] omts: the last build FAILED. Last lines of $log:"
    tail -n 20 "$log"
    rm -f "$exit_file" # the next run retries the build
    finish "$EXIT_FAILED" "build failed; fix the cause, then rerun ./setup.sh"
  fi
  if [[ -f "$exit_file" ]]; then
    # The build succeeded but the check fails: the solution is still starting.
    echo "[6] omts: built; waiting for the simulation to come up (up to 5 min)"
    for _ in $(seq 30); do
      check_omts && {
        rm -f "$exit_file"
        echo "[6] omts: done"
        return
      }
      sleep 10
    done
    rm -f "$exit_file" # not up after 5 minutes: rebuild and redeploy next run
    finish "$EXIT_FAILED" "simulation did not come up; rerun ./setup.sh to redeploy"
  fi
  install_bazel >"$LOG_DIR/06_bazel.log" 2>&1
  echo "[6] omts: starting the build (about 1 hour). Log: $log"
  # bash -c explicitly: PIPESTATUS (bazel's exit code, not tee's) is bash-only.
  tmux new-session -d -s "$BUILD_SESSION" bash -c "cd '$OMTS_DIR' &&
    TMPDIR='$WORK_TMP' bazel run //:omts_solution -c opt -- \
      --address=$GATEWAY --operation_mode=sim 2>&1 | tee '$log';
    echo \${PIPESTATUS[0]} > '$exit_file'"
  echo "    Watch it: tmux attach -t $BUILD_SESSION (detach with Ctrl+B, then D)"
  finish "$EXIT_IN_PROGRESS" "build started; rerun ./setup.sh in about an hour"
}

# Right after a boot (a restart or a preemption), the cluster takes a minute or
# two to bring its pods back. Checked too early, steps 3 to 6 look undone and
# would be reinstalled and rebuilt for nothing. So on a recently booted machine
# with k3s already installed, wait for whatever was set up before to come back.
wait_for_boot() {
  booted_recently && systemctl is-enabled --quiet k3s 2>/dev/null &&
    command -v inctl >/dev/null || return 0
  echo "Machine booted recently; waiting for the cluster to start (up to 3 min)"
  for _ in $(seq 18); do
    # OMTS counts only if it was deployed before, i.e. it has pods.
    check_nvidia && check_runtime && {
      [[ -z "$(kubectl get pods -n app-resources --no-headers 2>/dev/null)" ]] ||
        check_omts
    } && return
    sleep 10
  done
}

wait_for_boot
run_step 1 packages
run_step 2 sources
run_step 3 k3s
run_step 4 nvidia
run_step 5 runtime
step_omts
finish "$EXIT_OK" "Intrinsic Core and OMTS are running in simulation"
