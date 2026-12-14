# Voxel51 × Intrinsic workshop

Run a simulated robot workcell on a cloud GPU, then collect and explore its data with Voxel51.

The workcell is Intrinsic's [Open Machine Tending Solution (OMTS)](https://github.com/intrinsic-ai/intrinsic-omts): a UR5e arm with a gripper and a 3D camera picks a part and loads it into a CNC machine. It runs on [Intrinsic Core](https://github.com/intrinsic-ai/intrinsic-core), in simulation, on a Nebius GPU machine you create.

![The simulated workcell in RViz](setup/03_viewer/rviz.png)

## What the workshop shows

We take a part the OMTS workcell has never seen and run it through this loop:

1. **Baseline.** Run the part zero-shot in OMTS with a CAD model and a text prompt, and record the cycles.
2. **Curate.** Generate synthetic images of the part and use Voxel51 to choose what to train on.
3. **Fine-tune and evaluate.** Fine-tune a model and evaluate it in Voxel51. Some of the models in the perception pipeline (e.g., SAM 3, FoundationPose) can be swapped out to try something else.
4. **Deploy.** Run the fine-tuned model in OMTS as a ROS node, re-run the cycles, and compare against the baseline.
5. **Live pick.** Pick the real part on the real cart.

[`LOOP.md`](LOOP.md) walks through each step in detail: what the CAD model is used for, how cycles are recorded, and where the data in Voxel51 comes from.

Intrinsic runs the workcell. Voxel51 is where you look at what the robot saw and did, choose the training data, and score the model.

At the workshop we show the results of steps 1 to 4, which we run beforehand, and do step 5 live on the cart. You don't need to follow along. The setup below gets you the simulated workcell so you can try the loop at home afterward.

This is the plan as of 2026-12-10. The part and the model we fine-tune are not chosen yet.

## Set up the simulated workcell

Do these in order. Each step's README has every command, a time and cost estimate, and a "done when" check.

| Step | What you get | Time |
| --- | --- | --- |
| [01 · Get a GPU machine](setup/01_nebius_vm/README.md) | A Nebius machine with an L40S GPU that you can `ssh omts-sim` into | 20 min |
| [02 · Install Intrinsic Core](setup/02_intrinsic_core/README.md) | Intrinsic Core and OMTS running in simulation | 1 h 10 min, mostly an unattended build |
| [03 · Watch the robot](setup/03_viewer/README.md) | The workcell in your browser | 2 min |
| [04 · Perception](setup/04_perception/README.md) | The robot finds the block and runs its whole job: pick, load the CNC machine, return | 15 min |
| 05 · The loop | Record cycles, curate, fine-tune, evaluate, and redeploy. *Not written yet* | |

**Cost:** about $0.90/hour while the machine runs, and roughly $5 in total if you delete it after the workshop. Stop it when you're not using it ([how](setup/01_nebius_vm/README.md#stop-start-delete)).

**Start now:** request access to [facebook/sam3](https://huggingface.co/facebook/sam3) on Hugging Face. Step 04 needs it, and approval can take days.

## API keys

[`.env.example`](.env.example) lists every key the workshop needs and where to get each one. So far that's a Hugging Face token. Nebius needs none; its CLI logs in through your browser.

```bash
cp .env.example .env   # then fill it in; .env is never committed
```

## Using a coding agent

Point your agent (Claude Code, Codex, Cursor, …) at this repo. It reads [`AGENTS.md`](AGENTS.md), which tells it how to run the setup scripts and handle their results. It asks before creating anything that costs money, and asks you to do the logins yourself.
