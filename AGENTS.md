# Agent guide: Voxel51 x Intrinsic workshop materials

This repo gets a workshop attendee from nothing to a simulated robot workcell they can collect data from. It uses [Intrinsic Core](https://github.com/intrinsic-ai/intrinsic-core) and the [Open Machine Tending Solution (OMTS)](https://github.com/intrinsic-ai/intrinsic-omts), running on a Nebius GPU machine.

## The workshop story

The README's [What the workshop shows](README.md#what-the-workshop-shows) section has the loop the workshop walks through: run a new part zero-shot as a baseline, curate synthetic images in Voxel51, fine-tune and evaluate a model, deploy it in OMTS as a ROS node, and compare against the baseline. The setup in `setup/01`–`04` works, and so do the three tools in `synthetic_data/` (part check, sim part, renderer) and `recorder/record_cycle.sh` (records N cycles with their outcomes). The rest of the loop (curating in Voxel51, the fine-tuning notebook, deploying, `setup/05`) isn't built yet, so don't describe it as working. [`LOOP.md`](LOOP.md) has each step's status and the decided plan (fine-tune RF-DETR-Seg Nano to find the part in place of SAM 3; FoundationPose stays zero-shot).

`setup/02_intrinsic_core` installs Intrinsic's OMTS release `20261102.0`. `make_omts_part.py` and `record_cycle.sh` need our OMTS fork instead, cloned, built and deployed by hand as in [`synthetic_data/README.md`](synthetic_data/README.md#2-put-the-part-in-the-simulated-workcell). Don't point them at `~/intrinsic-omts`, the release checkout: it has no `workshop_part` slot.

## Layout

| Folder | What it does | Runs on |
| --- | --- | --- |
| `setup/01_nebius_vm/` | Create a Nebius machine with an L40S GPU | The user's laptop |
| `setup/02_intrinsic_core/` | Install Intrinsic Core, build OMTS, start it in simulation (`setup.sh`, `status.sh`) | The Nebius machine |
| `setup/03_viewer/` | RViz in the user's browser, to watch the simulated robot (`viewer.sh`) | The Nebius machine; the browser on the laptop |
| `setup/04_perception/` | Install the perception models and register the block, so the robot can run its full cycle (`perception.sh`) | The Nebius machine |
| `recorder/` | Records the running sim into MCAP files Voxel51 can play, live and after the fact; `record_cycle.sh` records N cycles, one episode each with an `outcome.json`, and adds them to a Voxel51 dataset; `score_episodes.py` adds whether the robot saw the part right (`pose_ok`) | The machine running the sim |
| `synthetic_data/` | Checks whether the robot can pick a part from its mesh (`check_part.py`), puts a checked part into the OMTS workcell (`make_omts_part.py`), and renders labeled training images of it (`render_part.py`) | Any machine with `uv`; the second needs our OMTS fork, the third an NVIDIA GPU (or a slow CPU run) |
| `training/` | Builds the held-out test set from recorded cycles: the robot camera's images labeled from simulator truth, plus the zero-shot model's predictions (`make_sim_test_set.py`). The fine-tuning notebook isn't written yet | Any machine with `uv` and the recordings |
| `voxel51/` | Empty so far | |

Do the `setup/` folders in order. Each folder's `README.md` is written for humans and has every command.

Changes to OMTS itself (a new part, a new cell config, a different perception model) go in our fork, [`harpreetsahota204/intrinsic-omts`](https://github.com/harpreetsahota204/intrinsic-omts), not in this repo.

## Setting up

Use the **`omts-setup`** skill: [`.agents/skills/omts-setup/SKILL.md`](.agents/skills/omts-setup/SKILL.md). It has the procedure, the steps only the user can do, how to act on the scripts' exit codes, and the known problems with fixes.

If the simulation looks broken (no robot in RViz, failed cycles, empty recordings), run `status.sh` from `setup/02_intrinsic_core/` on the machine first (`ssh omts-sim '~/workshop_setup/status.sh'`). Its health checks catch pods that are up but stuck, and print the fix.

## Rules

1. **Simulation only.** Never use `--operation_mode=real`.
2. **Ask before creating anything billable** on Nebius.
3. **Never read, print, or copy secrets**: `.env`, tokens, credentials, private keys. `.env.example` lists the keys and is safe to read. Ask the user to log in themselves, and never commit `.env`.
4. **Stop the machine with the Nebius CLI**, never with `shutdown` on the machine (billing continues).
5. **Use the scripts.** They encode fixes found during testing. If a step fails, fix the cause and rerun `setup.sh`.
6. **Never accept a changed SSH host key** for `omts-sim`, and never remove it from `known_hosts`. It means the address belongs to a different machine (see the skill's known problems).
7. **Never expose the viewer's port 6080** beyond `localhost`. It has no password; the user reaches it through an SSH port forward.
