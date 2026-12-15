# Recorder

Records the simulated OMTS workcell into [MCAP](https://mcap.dev) files that Voxel51 can play back, one file per robot cycle, each with an `outcome.json` that says how the cycle went. `record_cycle.sh` does it for N cycles in one command, and adds each one to a Voxel51 dataset where you can filter by outcome.

## How the data flows

Intrinsic's simulator publishes most of what the robot does on ROS 2: joint angles, where it believes things are (`/tf`), and where things really are (`/tf_sim`). Three small publishers in this folder add what isn't on ROS. The [odograph](https://github.com/voxel51/odograph) ROS bridge records every topic into one MCAP file per cycle.

```text
OMTS simulation ──▶ /joint_states, /tf, /workcell_markers ─────────────┐
               ──▶ /tf_sim ─▶ sim_tf_relay.py ─▶ /sim/tf ──────────────┤
camera service ◀── camera_publisher.py ─▶ /camera/rgb ─────────────────┼─▶ recorder ─▶ <episode>.mcap
pose estimator ─▶ sync_perception_dumps.sh ─▶ perception_publisher.py ─┘     (odograph)
                  (copies its debug dumps)    ─▶ /perception/*
```

- `/sim/tf` is the simulator's truth, renamed so it doesn't clash with the robot's belief on `/tf`. The gap between the two is the pose error.
- `/camera/rgb` is the robot's wrist camera at about 6 frames a second.
- `/perception/*` is what the pose estimator saw and decided, once per estimate: the image it segmented, its boxes and candidate poses, masks, depth and a summary.

## Prerequisites

- The OMTS simulation running, with your part deployed from our OMTS fork, and that fork's checkout. `setup/02_intrinsic_core` doesn't install the fork yet; [`synthetic_data/README.md`](../synthetic_data/README.md#2-put-the-part-in-the-simulated-workcell) shows how.
- `podman`, [`uv`](https://docs.astral.sh/uv/getting-started/installation/), `inctl`, `kubectl` and `bazel` on the machine running the simulation.
- odograph's ROS bridge image for ROS 2 Lyrical, built with [odograph](https://github.com/voxel51/odograph)'s `ros/Dockerfile` at commit `ec3efa7` (on `main`) and tagged `localhost/odograph-ros-bridge:lyrical-ec3efa7`. The [bridge guide](https://github.com/voxel51/odograph/blob/main/docs/ros.md) covers the build.
- For the Voxel51 step: a Python environment with the FiftyOne Enterprise SDK (multimodal support), configured to reach your deployment.

## Start the publishers (once per boot)

From this folder. The ROS settings point every container at the simulator's ROS network.

```bash
export RECORDINGS_DIR=$HOME/recordings
mkdir -p "$RECORDINGS_DIR/perception"

# Python code for Intrinsic's camera and config protos, from the intrinsic-core
# checkout that setup/02_intrinsic_core made
INTRINSIC_CORE=~/intrinsic-core ./gen_protos.sh
podman build -t localhost/omts-recorder:latest -f Containerfile.recorder .

ROS_ENV=(--network host -e RMW_IMPLEMENTATION=rmw_zenoh_cpp
  -e 'ZENOH_CONFIG_OVERRIDE=mode="client";connect/endpoints=["tcp/127.0.0.1:17447"]')
RUN=(podman run -d --stop-signal SIGINT "${ROS_ENV[@]}" -v "$PWD":/recorder:ro
  --entrypoint /ros_entrypoint.sh)
"${RUN[@]}" --name sim-tf-relay localhost/omts-recorder:latest python3 /recorder/sim_tf_relay.py
"${RUN[@]}" --name camera-publisher localhost/omts-recorder:latest python3 /recorder/camera_publisher.py
"${RUN[@]}" --name perception-publisher -v "$RECORDINGS_DIR/perception":/recordings/perception:ro \
  localhost/omts-recorder:latest python3 /recorder/perception_publisher.py

# Turn on the pose estimator's debug dump (restarts its pod, about a minute),
# then copy each dump out of the pod as it appears. Leave the copy loop running.
uv run --python 3.11 --with protobuf==4.21.12 --with "googleapis-common-protos<1.60" \
  python pose_debug_dump.py enable
./sync_perception_dumps.sh "$RECORDINGS_DIR/perception" > "$RECORDINGS_DIR/perception-sync.log" 2>&1 &
```

The debug dump changes the pose estimator's settings in the cluster. `pose_debug_dump.py disable` turns it off, and redeploying the solution resets it.

## Record N cycles

```bash
export RECORDINGS_DIR=$HOME/recordings   # the folder sync_perception_dumps.sh writes perception/ into
./record_cycle.sh -n 100 --omts ~/intrinsic-omts-fork --name baseline
```

For each cycle it:

1. starts a recorder for this episode (its own odograph bridge on port 8766, so a live bridge on the default port 8765, if you run one, keeps running),
2. runs one OMTS cycle (`bazel run //src:omts_app -- --num_cycles=1`, about 90 s for a successful one),
3. keeps recording 5 s more, then stops the recorder, which closes the MCAP,
4. writes `outcome.json`,
5. with `--dataset NAME`, adds the episode to that Voxel51 dataset,
6. after a failed or timed-out cycle, runs `inctl world reset` and waits until the simulator's pods are ready again, so the next cycle (or run) starts from a clean world. This adds about 30 s to 1.5 min.

It prints one line per cycle and a count of successes at the end. Options:

| Option | Default | What it does |
| --- | --- | --- |
| `-n N` | required | Cycles to record |
| `--omts DIR` | required | The OMTS checkout the simulation was deployed from (our fork) |
| `--name PREFIX` | `cycles_<UTC time>` | Episodes are named `PREFIX_001`, `PREFIX_002`, ... |
| `--recordings DIR` | `$RECORDINGS_DIR`, else `~/recordings` | Reads `DIR/perception/`, writes `DIR/episodes/` |
| `--config PATH` | `configs/omts_objects/app_config.yaml` | OMTS app config, relative to `--omts` |
| `--address HOST:PORT` | `localhost:17080` | Where Intrinsic Core listens |
| `--timeout SECONDS` | `360` | A cycle still running after this is stopped and counted as `timeout` |
| `--part NAME` | read from OMTS | Part name for `outcome.json`; by default the name `make_omts_part.py` wrote into the `workshop_part` slot |
| `--dataset NAME` | none | Add each episode to this Voxel51 dataset |

Press Ctrl-C to stop early. The cycle in progress is stopped (OMTS suspends the robot's plan), saved with status `interrupted`, and every finished episode is kept. Run `inctl world reset` before the next run.

## What you get

One folder per cycle, under `<recordings>/episodes/`:

```text
baseline_001/
├── baseline_001.mcap   # every topic, for the whole cycle
├── outcome.json        # how the cycle went (below)
├── cycle.log           # OMTS's full output
└── recorder.log        # the recorder's output: which topics it recorded
```

`outcome.json`:

| Field | Meaning |
| --- | --- |
| `schema_version` | `1`. Goes up only if a field changes meaning or is removed |
| `episode` | The folder name, and the episode's name in Voxel51 |
| `cycle_index` | Which cycle of this run, from 1 |
| `started_at`, `ended_at` | When the cycle command started and ended, UTC |
| `duration_s` | Seconds between the two |
| `status` | `success`, `failed` (OMTS reported an error), `timeout` (stopped after `--timeout`) or `interrupted` (Ctrl-C) |
| `success` | `true` if OMTS printed `Execution successful` and exited 0: every step of the cycle ran without an error |
| `omts_exit_code` | Exit code of the cycle command. 124 means the timeout stopped it, 137 that it had to kill it |
| `failed_step` | On failure, the Intrinsic component that raised the deepest error, such as `ai.intrinsic.estimate_pose_multi_view` |
| `error` | On failure, that error's message, such as `Pose estimation resulted in 0 detections` |
| `part` | The part in the workcell |
| `prompt` | The text prompt the pose estimator used, from its own summary |
| `perception_dumps` | The pose estimator's debug folders from this cycle, one per estimate (a retried estimate has several) |
| `mcap`, `cycle_log` | Paths to the recording and the log |

`success` is the robot's own verdict. The simulated gripper has no friction, so a pick that reaches the part counts as held, and a pose that is a few millimetres off can still pass. The recording holds the truth (`/sim/tf`) next to the estimate, which is where a stricter, pose-error-based success measure will come from.

## See the episodes in Voxel51

Each episode is one sample of a multimodal dataset. Open the dataset, filter the sidebar on `success`, `status` or `failed_step`, and open a sample to play the cycle: the 3D workcell, the camera, and the pose estimator's images and boxes on one timeline.

If Voxel51 was unreachable during recording, the script says so and carries on. Add the missing episodes later; episodes already in the dataset are skipped:

```bash
python add_episodes.py $RECORDINGS_DIR/episodes --dataset baseline
```

Run it with the Python that has the FiftyOne Enterprise SDK. Set `FIFTYONE_PYTHON` to that interpreter's path and `record_cycle.sh` uses it too.

## Add a field to the outcome

Every key in `outcome.json` becomes a field of the Voxel51 sample, so a new field takes one change:

1. Compute it in `build_outcome()` in [`episode_outcome.py`](episode_outcome.py) and add it to the returned dict. Keep values plain JSON (number, string, true/false, list).
2. Record a cycle, or rerun `episode_outcome.py` on an old episode folder with the same arguments.

New episodes carry the field; older samples show it as empty. A pose-error success measure, for example, would read `/sim/tf` and `/tf` from the episode's MCAP and add `pose_error_mm` and `pose_ok` here.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| A cycle fails with `Pose estimation resulted in 0 detections` | The estimator didn't find the part in that view | Nothing to fix: it's a real outcome. The script resets the world and goes on |
| `world reset failed (try 1)` | A reset can crash the simulator on its way down; Kubernetes restarts it and resets are refused for about 40 s | Nothing: the script tries six times, waiting for the simulator's pod to be ready between tries (after many crashes Kubernetes can take up to 5 minutes to restart it). If it gives up, wait for `kubectl get pods -n app-resources` to show all pods ready, then run `inctl world reset --address=localhost:17080` |
| `recorder did not see /sim/tf and /camera/rgb` | `sim_tf_relay.py` or `camera_publisher.py` isn't running | `podman ps`, then start the missing container. `recorder.log` in the episode folder shows what the recorder did see |
| `container record-cycle-recorder already exists` | An earlier run was killed hard | `podman rm -f record-cycle-recorder` |
| `could not add ... to <dataset>` | Voxel51 is unreachable, or the Python lacks the SDK | Fix the connection, then run `add_episodes.py` as above |
| `perception_dumps` is empty | The debug dump is off, or `sync_perception_dumps.sh` isn't running or writes elsewhere | `pose_debug_dump.py status`; start the sync loop with `<recordings>/perception` as its argument |
