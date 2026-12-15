# Voxel51 × Intrinsic workshop

Run a simulated robot workcell on a cloud GPU, then collect and explore its data with Voxel51.

The workcell is Intrinsic's [Open Machine Tending Solution (OMTS)](https://github.com/intrinsic-ai/intrinsic-omts): a UR5e arm with a gripper and a 3D camera picks a part and loads it into a CNC machine. It runs on [Intrinsic Core](https://github.com/intrinsic-ai/intrinsic-core), in simulation, on a Nebius GPU machine you create.

![The simulated workcell in RViz](setup/03_viewer/rviz.png)

## What the workshop shows

We take a part the OMTS workcell has never seen and run it through this loop:

1. **Baseline.** Run the part zero-shot in OMTS with a CAD model and a text prompt, and record the cycles.
2. **Curate.** Generate synthetic images of the part and use Voxel51 to choose what to train on.
3. **Fine-tune and evaluate.** Fine-tune a small model that finds the part in the camera image, taking over that job from SAM 3, and score it in Voxel51 on the robot's own pick photos. FoundationPose still works out the part's pose, with no training.
4. **Deploy.** Run the fine-tuned model in OMTS as a ROS node, re-run the cycles, and compare against the baseline.
5. **Live pick.** Pick the real part on the real cart.

[`LOOP.md`](LOOP.md) walks through each step in detail: what the CAD model is used for, how cycles are recorded, and where the data in Voxel51 comes from.

Intrinsic runs the workcell. Voxel51 is where you look at what the robot saw and did, choose the training data, and score the model.

## At the workshop

The workshop is 90 minutes, a guided demo of the full Intrinsic stack. We run steps 1 to 4 beforehand and walk through their results, then do step 5 live on the cart.

You don't run the simulator on the day; setting it up takes too long for a 90-minute session. Your hands-on part is step 2: curate the training data in Voxel51 (sign-up is free), or pull the same dataset from Hugging Face.

We also plan a challenge, if it fits in the time. You fine-tune a model on your curated set in a notebook we provide and push it to Hugging Face. We score every submission on the same held-out pick photos, and the top model runs on the live cart.

Afterward, this repo, a blog post and the recording let you run the whole loop yourself. The setup below gets you the simulated workcell.

This is the plan as of 2026-12-15. The part comes from Intrinsic and isn't final yet; until it is, we use a stand-in, an industrial bracket from the IPD dataset (`obj_000004`). The model we fine-tune is [RF-DETR-Seg](https://github.com/roboflow/rf-detr) Nano.

## Set up the simulated workcell

Do these in order. Each step's README has every command, a time and cost estimate, and a "done when" check.

| Step | What you get | Time |
| --- | --- | --- |
| [01 · Get a GPU machine](setup/01_nebius_vm/README.md) | A Nebius machine with an L40S GPU that you can `ssh omts-sim` into | 20 min |
| [02 · Install Intrinsic Core](setup/02_intrinsic_core/README.md) | Intrinsic Core and OMTS running in simulation | 1 h 10 min, mostly an unattended build |
| [03 · Watch the robot](setup/03_viewer/README.md) | The workcell in your browser | 2 min |
| [04 · Perception](setup/04_perception/README.md) | The robot finds the block and runs its whole job: pick, load the CNC machine, return | 15 min |
| 05 · The loop | Record cycles, curate, fine-tune, evaluate, and redeploy. *Partly built*: the tools that exist so far are in [`synthetic_data/`](synthetic_data/README.md) (check a part, put it in the sim, render training images) and [`recorder/`](recorder/README.md) (record cycles with outcomes). [`LOOP.md`](LOOP.md) has the status of each step | |

**Known gap:** step 02 installs Intrinsic's OMTS release `20261102.0`. The loop tools in step 05 need [our fork of OMTS](https://github.com/harpreetsahota204/intrinsic-omts) (branch `workshop`), which adds a slot for a new part. Step 02 doesn't install the fork yet: you clone, build and deploy it yourself, as [`synthetic_data/README.md`](synthetic_data/README.md#2-put-the-part-in-the-simulated-workcell) shows.

**Cost:** about $0.90/hour while the machine runs, and roughly $5 in total if you delete it after the workshop. Stop it when you're not using it ([how](setup/01_nebius_vm/README.md#stop-start-delete)).

**Start now:** request access to [facebook/sam3](https://huggingface.co/facebook/sam3) on Hugging Face. Step 04 needs it, and approval can take days.

## API keys

[`.env.example`](.env.example) lists every key the workshop needs and where to get each one. So far that's a Hugging Face token. Nebius needs none; its CLI logs in through your browser.

```bash
cp .env.example .env   # then fill it in; .env is never committed
```

## Using a coding agent

Point your agent (Claude Code, Codex, Cursor, …) at this repo. It reads [`AGENTS.md`](AGENTS.md), which tells it how to run the setup scripts and handle their results. It asks before creating anything that costs money, and asks you to do the logins yourself.
