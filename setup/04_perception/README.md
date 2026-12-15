# 04 · Perception: let the robot find the block

**After [02 · Install Intrinsic Core](../02_intrinsic_core/README.md).** One script installs the models the robot uses to find the block, then tells it what the block looks like. After this, the robot can run its whole job: pick the block, load it into the CNC machine, and put it back.

| | |
| --- | --- |
| Time | About 15 minutes: ~5 to install the models, ~4 for the pose estimator to start, ~1 to register the block, then a 2-minute test cycle |
| Cost | About $0.90/hour while the machine runs |
| You need | Access to [facebook/sam3](https://huggingface.co/facebook/sam3) on Hugging Face, and a Hugging Face token (see [`.env.example`](../../.env.example)) |

**Done when:** one cycle of the robot's job prints `Execution successful` ([step 4 below](#run-it)).

> **Using a coding agent?** Point it at [`AGENTS.md`](../../AGENTS.md). You still do the Hugging Face login yourself (step 3).

## How the robot finds the block

No training happens. The robot uses three pretrained models in a chain, run by Intrinsic's pose-estimator service:

| Model | Input | Output |
| --- | --- | --- |
| **SAM 3** | Color image and a text prompt (`"block"`) | Which pixels are the block |
| **FoundationStereo** | The camera's two infrared images | How far away each pixel is |
| **FoundationPose** | Those pixels, that depth, and the block's CAD model | Where the block is and how it's rotated (its 6D pose) |

"Registering" the block saves the CAD model, the prompt, and confidence thresholds under the ID the robot's app looks up. In RViz ([03](../03_viewer/README.md)), the top-left panel shows what SAM 3 detected.

## Run it

1. Copy the script to the machine. From this repo's folder on your laptop:

   ```bash
   ssh omts-sim 'mkdir -p ~/workshop_setup/perception'
   scp setup/04_perception/perception.sh omts-sim:~/workshop_setup/perception/
   ```

2. Run the script on the machine:

   ```bash
   ssh omts-sim
   cd ~/workshop_setup/perception
   ./perception.sh
   ```

   The first time, it installs the Hugging Face CLI and stops with exit code 30, asking you to log in.

3. Log in, then run the script again. Paste your token when asked, and answer `n` to "Add token as git credential?":

   ```bash
   ~/.local/bin/hf auth login
   ./perception.sh
   ```

   It ends with a line starting with `RESULT:`. Exit code 0 means perception is ready; 1 means a step failed, and its log is printed.

4. Run one cycle of the robot's job, and watch it in RViz:

   ```bash
   cd ~/intrinsic-omts
   bazel run //src:omts_app -- --address=localhost:17080 \
     --config=configs/omts/app_config.yaml --num_cycles=1
   ```

   It takes about 2 minutes and ends with `Execution successful`.

## If your machine was preempted or restarted

Run `./perception.sh` again. The models and the registration survive a restart; the script only waits for the pose estimator, which takes a few minutes to start.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `Pose estimation resulted in 0 detections` | Rerun `./perception.sh`. If it says everything is done, reset the simulated world and retry the cycle: `inctl world reset --address=localhost:17080`. The physics simulation can nudge the block out of the camera's view. |
| The cycle fails with a collision near the vise or the table | Same fix: `inctl world reset --address=localhost:17080`, then run the cycle again. The simulation doesn't model the vise's grip, so the block can fall out. |
| Step 2 (models) fails with a Hugging Face 401 or 403 error | Your account doesn't have access to [facebook/sam3](https://huggingface.co/facebook/sam3) yet, or the token is wrong. Check the model page, then run `hf auth login` again. |

## How this differs from Intrinsic's guide

| Intrinsic's [release README](https://github.com/intrinsic-ai/intrinsic-omts/tree/20261102.0#41-build-and-install-nvidia-pose-estimator-model-dataassets-one-time-per-cluster) | This step | Why |
| --- | --- | --- |
| Prompt `"cuboid"`, thresholds 0.15 | Prompt `"block"`, thresholds 0.5 | In simulation SAM 3 scores "cuboid" at most 0.12, so the robot finds nothing. Intrinsic switched to "block" after this release ([`36b65f5`](https://github.com/intrinsic-ai/intrinsic-omts/commit/36b65f5)); it scores up to 0.96. |
| Register again to change the prompt | Uninstall the old registration, register, restart the service | Registering an ID that's already installed silently keeps the old one, and the service caches the prompt. |
| FoundationStereo target `intrinsic_perception/intrinsic_perception/...` | `intrinsic_perception/intrinsic/perception/...` | Typo in the release README, fixed upstream later. |
| `pip` and `python3 -m venv` | `uv` | uv needs no extra Ubuntu packages, and Intrinsic's export script uses it when it finds it. |

**Next:** the workshop loop. [`LOOP.md`](../../LOOP.md) has the status of each step. The tools built so far are in [`synthetic_data/`](../../synthetic_data/README.md) (check a part, put it in the sim, render training images) and [`recorder/`](../../recorder/README.md) (record cycles with their outcomes). Putting a part in the sim and recording cycles need our fork of OMTS, which [`synthetic_data/README.md`](../../synthetic_data/README.md#2-put-the-part-in-the-simulated-workcell) shows how to deploy.
