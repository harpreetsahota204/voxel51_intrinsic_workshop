# 02 · Install Intrinsic Core and the robot simulation

**Do this before the workshop, after [01 · Get a GPU machine](../01_nebius_vm/README.md).** One script installs Intrinsic Core on your Nebius machine, then builds the Open Machine Tending Solution (OMTS) and starts it in simulation.

| | |
| --- | --- |
| Time | About 1 hour 10 minutes: ~10 minutes of setup, then a ~57-minute build that runs on its own |
| Cost | About $0.90/hour while the machine runs ([01](../01_nebius_vm/README.md#stop-start-delete)) |
| You need | Your `omts-sim` machine from step 01, running |

**Done when:** `./status.sh` on the machine prints `Everything is set up.`

> **Using a coding agent?** Point it at [`AGENTS.md`](../../AGENTS.md). It explains how to drive these scripts.

## What gets installed

| Step | Installs | Time |
| --- | --- | --- |
| 1 packages | git, curl, tmux; adds you to the `adm` group | 1 min |
| 2 sources | [Intrinsic Core](https://github.com/intrinsic-ai/intrinsic-core) `20261022.0` and [OMTS](https://github.com/intrinsic-ai/intrinsic-omts) `20261102.0`, a version pair released together | 1 min |
| 3 k3s | A small Kubernetes; Intrinsic Core runs as containers on it | 30 s |
| 4 nvidia | The NVIDIA driver, and GPU access for those containers | 2 min |
| 5 runtime | The Intrinsic Core runtime and the `inctl` command-line tool | 1 min |
| 6 omts | Builds the robot application and the Gazebo simulator from source, then starts the simulated workcell: a UR5e arm, a gripper, a 3D camera, and a CNC machine | 57 min |

Steps 3 and 4 run Intrinsic's own setup scripts. Every step was tested on the machine from step 01.

## Run it

From your laptop, in this repo's folder, copy the scripts to the machine:

```bash
ssh omts-sim 'mkdir -p ~/workshop_setup'
scp setup/02_intrinsic_core/*.sh omts-sim:~/workshop_setup/
```

Log in and start the setup:

```bash
ssh omts-sim
cd ~/workshop_setup
./setup.sh
```

**Run `./setup.sh` again until it says it's done.** It stops on purpose twice, and each time it tells you what to do:

| It ends with | Exit code | Do this |
| --- | --- | --- |
| `reconnect over SSH, then rerun ./setup.sh` | 10 | `exit`, then `ssh omts-sim`, `cd ~/workshop_setup`, `./setup.sh`. Happens after steps 1 and 3: you were added to a group, and only a new login picks that up. |
| `build started; rerun ./setup.sh in about an hour` | 20 | The build runs in the background. Log out if you like, and come back later. |
| `build running; rerun ./setup.sh later` | 20 | Still building. |
| `Intrinsic Core and OMTS are running in simulation` | 0 | Done. |
| `failed at step ...` | 1 | See [Troubleshooting](#troubleshooting). The last lines of the step's log are printed above this message. |

Finished steps are skipped, so rerunning is always safe.

### Watch the build

```bash
tmux attach -t omts_build
```

Press `Ctrl+B`, then `D`, to leave it running in the background. The full log is in `~/omts_setup/logs/06_omts.log`.

### Check where you are

```bash
./status.sh
```

It lists the six steps as `done` or `NOT done`, and changes nothing.

## If your machine was preempted or restarted

Start it ([01](../01_nebius_vm/README.md#if-your-machine-gets-preempted)), log in, and run `./setup.sh` again. It waits up to 3 minutes for the cluster to come back, then skips what's done. If the build was cut off, it starts it again, and Bazel reuses everything it had already built. Then restart the viewer from [03](../03_viewer/README.md).

## Troubleshooting

Each step's full log is in `~/omts_setup/logs/`.

| Problem | Fix |
| --- | --- |
| Step 3 fails with `cp: cannot open '/etc/rancher/k3s/k3s.yaml' for reading: Permission denied` | You skipped a reconnect after step 1. `exit`, `ssh omts-sim`, rerun. |
| Step 6 fails with `no space left on device` or `disk quota exceeded` | The boot disk is too small. Recreate the machine with the 300 GB disk from [01](../01_nebius_vm/README.md#5-create-the-machine). |
| `simulation did not come up` | Rerun `./setup.sh`; it redeploys. If it happens again, run `kubectl get pods -n app-resources` and look for pods that aren't `Running`. |
| `nvidia-pose-estimator-service` keeps restarting | Expected for now: its model files are installed in step 04 (perception). |
| Anything else | Read the step's log, or ask your agent to (see [`AGENTS.md`](../../AGENTS.md)). |

## How this differs from Intrinsic's guide

The script follows Intrinsic's [Getting Started guide](https://github.com/intrinsic-ai/intrinsic-core/blob/main/developer_resources/learn/tutorials/getting_started.md), with these changes for a Nebius machine:

| Intrinsic's guide | Here | Why |
| --- | --- | --- |
| Ubuntu 26.04 | Ubuntu 24.04 | Nebius has no 26.04 image. Intrinsic Core's README lists 24.04 as supported, and every step was tested on it. |
| Your user is already in `adm` | `usermod -aG adm` | The first user on Ubuntu Desktop is in `adm`; a cloud machine's user isn't, and the k3s script needs it |
| `newgrp containerd` | Reconnect over SSH | Does the same, and also picks up the `adm` group |
| `gh repo clone`, `gh release download` | `git clone`, `curl` | Both repos are public, so you don't need a GitHub login |
| Latest OMTS release | OMTS `20261102.0`, pinned | Everyone gets the same version |
| `libxml2.so.2` symlink | Skipped | Only needed on Ubuntu 26.04 |
| Files in `/tmp` | Files in `~/tmp` | Avoids running out of space in `/tmp`, as Intrinsic's own troubleshooting guide recommends |

**Next:** [03 · Watch the robot](../03_viewer/README.md).
