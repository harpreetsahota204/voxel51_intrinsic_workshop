# The workshop loop, step by step

This expands the five steps in the README's [What the workshop shows](README.md#what-the-workshop-shows). It is a plan: each step says whether it is built yet.

At the workshop we show the results of steps 1 to 4, which we run beforehand, and run step 5 live on the cart. Attendees do step 2 hands-on in Voxel51; the README's [At the workshop](README.md#at-the-workshop) has the format.

| Step | Status |
| --- | --- |
| 1. Baseline | In progress. Checking a part (`check_part.py`), putting it in the sim (`make_omts_part.py`) and recording N cycles with their outcomes (`record_cycle.sh`) work. Baseline scores not computed yet; pose error not measured yet |
| 2. Curate | In progress. The renderer works (`render_part.py`); curating in Voxel51 not started |
| 3. Fine-tune and evaluate | Planned. Model chosen (RF-DETR-Seg Nano); the notebook isn't written yet |
| 4. Deploy | Planned, not designed yet |
| 5. Live pick | Planned |

## The part

The workshop part comes from Intrinsic and isn't final yet. Until it is, we use a stand-in: `obj_000004`, an industrial bracket from the [Industrial Plenoptic Dataset (IPD)](https://huggingface.co/datasets/bop-benchmark/ipd), part of the [BOP benchmark](https://bop.felk.cvut.cz/) for 6D pose estimation. IPD is licensed CC BY 4.0. It ships each part as a CAD model, plus real photos and synthetic images labeled with the part's exact pose, so we also get a real-world test set.

The robot's gripper (a Robotiq Hand-E) and OMTS's mesh grasp planner limit which parts work. The mesh must be closed and have at most 10,000 triangles, and the part needs two opposite sides between 10 and 60 mm apart for the jaws to close on.

The CAD model is used in two places:

- **In the simulated workcell.** `make_omts_part.py` writes the mesh, its description file (SDF) and a placement in the cell into [our fork of OMTS](https://github.com/harpreetsahota204/intrinsic-omts) (branch `workshop`). The setup in `setup/02_intrinsic_core` installs Intrinsic's original OMTS, not the fork, so for now you clone and deploy the fork yourself ([how](synthetic_data/README.md#2-put-the-part-in-the-simulated-workcell)). The pose estimator is registered with the mesh and a text prompt naming the part. The workcell is then rebuilt and redeployed.
- **In a renderer.** `render_part.py` draws the same mesh thousands of times to make synthetic training images (step 2).

## 1. Baseline

Run the new part with no training: the pose estimator gets only the CAD model and a text prompt. SAM 3 finds the part in the camera image, and FoundationPose fits the mesh to get its position and rotation.

One command, [`recorder/record_cycle.sh`](recorder/README.md), records each cycle as an MCAP file, saves whether the pick worked in `outcome.json`, and can add each recording to a Voxel51 dataset. We run it for 100 cycles. It resets the simulated world after a failed cycle.

Nobody moves the part by hand. After each cycle OMTS puts it back at a random spot up to 5 cm from the center in each direction, turned up to 20 degrees either way, so every cycle starts from a new pose.

The recordings give the baseline scores:

- how often the pick worked
- how far the robot's pose estimate was from where the simulator really placed the part (both are in every recording; the measurement isn't written yet)

## 2. Curate

Training images come from a renderer, not from the robot's camera. The camera takes one photo per cycle, always of the same table, under the same light, from the same angle. A model trained on those would learn that one scene. The camera photos are still useful as a test set, because they show exactly what the robot sees and the simulator knows the true pose.

The renderer ([BlenderProc](https://github.com/DLR-RM/BlenderProc)) places the part in many scenes, varying its pose, the lighting, the materials, the background and the objects around it. It knows where every pixel came from, so it writes the box, the mask and the 6D pose for every image. The renders use the workcell camera's resolution, and a lens within 10% of its focal length. [`synthetic_data/README.md`](synthetic_data/README.md#3-render-training-images) has the command and every range.

In Voxel51 we look through the renders, find gaps (for example, no images in dim light, or none that look like the cases where the baseline failed), and choose the subset to train on. This part isn't built yet.

## 3. Fine-tune and evaluate

Train a model on the chosen renders, then score it in Voxel51 on images it has not seen. The model is [RF-DETR-Seg](https://github.com/roboflow/rf-detr) Nano, a small detector that also draws masks. It takes over SAM 3's job of finding the part; FoundationPose still estimates the pose, with no training. So the renders need boxes and masks only.

The held-out test set is the robot's pick photos from the simulator (one per cycle), labeled from the simulator's true pose. The training notebook isn't written yet.

## 4. Deploy

Run the fine-tuned model in OMTS as a ROS node, record the same 100 cycles again, and compare pick success and pose error against the baseline. How the model plugs into OMTS isn't designed yet; that code will go in our fork.

## 5. Live pick

Pick the real part on the real cart. There is no simulator there to give the true pose, so we judge by whether the pick works.

## Where the data in Voxel51 comes from

| Source | How it's made | How many | Labels | Used for |
| --- | --- | --- | --- | --- |
| Synthetic renders | BlenderProc | Thousands | Written by the renderer | The training pool you curate |
| Cycle recordings | The recording script | 100 per run | The simulator's truth next to the robot's estimate | Before and after scores |
| Pick photos | Extracted from the recordings | One per cycle | The simulator's truth | Held-out test set, from the robot's own view |
| Real photos | IPD's real images, or photos of the printed part | 20 or more | Labeled or checked in Voxel51 | Real-world test |

Most labeling work is checking and fixing labels the renderer or simulator produced. Only real photos need labels drawn from scratch.
