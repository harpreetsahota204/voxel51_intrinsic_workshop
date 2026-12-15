# Synthetic data

Makes labeled training images of a part from its CAD model. [`LOOP.md`](../LOOP.md#2-curate) explains where this fits in the workshop.

The scripts work for any part that fits the workcell, so you can swap in your own CAD model. Check the part first: putting it in the simulated workcell and rendering training images both start from the checked part.

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/). Each script lists its own pinned dependencies, and `uv run` installs them the first time.
- Any machine: the part check needs no GPU and no simulator.
- Rendering (section 3): Linux with an NVIDIA GPU, and [BlenderProc](https://github.com/DLR-RM/BlenderProc). It runs on the CPU too, about four times slower.

## 1. Check the part

Before rendering a part or adding it to the simulated workcell, check that the robot can pick it. The robot's gripper (a Robotiq Hand-E) closes two parallel jaws from above, and OMTS's grasp planner accepts only some meshes. `check_part.py` applies the same rules, using a copy of OMTS's own grasp code ([`third_party/omts/`](third_party/omts/)).

Download an example part: an industrial bracket from the [IPD dataset](https://huggingface.co/datasets/bop-benchmark/ipd) (CC BY 4.0, 5 MB).

```bash
cd synthetic_data
curl -L -o downloads/ipd_models.zip --create-dirs \
  https://huggingface.co/datasets/bop-benchmark/ipd/resolve/main/ipd_models.zip
unzip -j downloads/ipd_models.zip models/obj_000004.ply -d downloads/
```

Run the check. `--units` is the unit the file is in: IPD and most STL files use millimetres.

```bash
uv run check_part.py downloads/obj_000004.ply --units mm --name ipd_obj_000004
```

Expected output (the first run takes under a minute while `uv` installs the dependencies):

```text
ipd_obj_000004: 1636 triangles, 51 x 51 x 51 mm
  resting pose 1 (35% likely): no grip
  resting pose 2 (24% likely): 20 grips, best 15.0 mm wide
  resting pose 3 (20% likely): no grip
  resting pose 4 (11% likely): 18 grips, best 15.0 mm wide
  resting pose 5 (11% likely): 19 grips, best 15.0 mm wide
Checked 5 resting poses, 100% of drops.
OK: grippable in 3 of 5 resting poses.
Results in parts/ipd_obj_000004/
```

What it checked, in order:

1. **The mesh rules.** The mesh must be closed, with outward-facing triangles, and have at most 10,000 triangles. If it fails, the check stops and names the problem. Fix the mesh in an editor such as Blender, then run the check again.
2. **How the part rests.** A part dropped on a table settles into one of a few poses. The check estimates how likely each pose is and checks every pose at least 5% likely. A near-round part spreads its odds over many poses, so "of drops" tells you how much the checked poses cover.
3. **Whether it can be gripped in each pose.** It searches for two opposite faces between 10 and 60 mm apart that the jaws can close on from above.

A part that can be gripped in only some poses still works: the workcell places the part in a pose you choose and never tips it over. For this bracket, pose 2 is the most likely pose with a grip.

What it writes to `parts/<name>/`:

| File | Contents |
| --- | --- |
| `part.ply` | The mesh in metres, for the next steps: rendering and the simulated workcell |
| `report.json` | The checks, and each resting pose with its grip count and best grip |
| `poses.png` | Each resting pose, with the best grip's two contact points in red |

Exit codes: `0` if the part can be gripped in at least one resting pose, `1` if not, `2` if the mesh breaks a rule or the command is wrong.

The check doesn't test whether the arm can reach the grip without hitting the table. That happens in the simulated workcell.

## 2. Put the part in the simulated workcell

`make_omts_part.py` writes a checked part into OMTS, so the robot can pick it in simulation. It needs our fork of OMTS, which adds a `workshop_part` slot to the workcell. Intrinsic's OMTS, which `setup/02_intrinsic_core` installs in `~/intrinsic-omts`, has no such slot, and the setup doesn't install the fork yet. So run this section on the machine with the simulation (after setup step 04), and clone the fork next to Intrinsic's copy:

```bash
git clone -b workshop https://github.com/harpreetsahota204/intrinsic-omts.git ~/intrinsic-omts-fork
uv run make_omts_part.py parts/ipd_obj_000004 --omts ~/intrinsic-omts-fork
```

It writes two things into the OMTS checkout, always under the name `workshop_part`, so swapping parts never changes OMTS's build files:

| Path in OMTS | Contents |
| --- | --- |
| `models/workshop_part/` | The mesh (GLB), its description (SDF) and its manifest |
| `configs/omts_objects/workshop_part.updates.pbtxt` | Where the part starts on the infeed table, in the most likely resting pose with a grip (`--pose N` picks another), and where the robot sets it down mid-cycle |

The workshop cell skips the CNC machine: a new part may not fit its vise. The cycle picks the part, sets it down on the table, picks it again, and returns it to the infeed, where OMTS moves it to a new random spot for the next cycle.

Then rebuild and deploy, reinstall the perception models, and register the part with a text prompt that describes it. Run these from the fork's checkout (`cd ~/intrinsic-omts-fork`). The first build of a fresh clone is a full OMTS build, 40 to 60 minutes; after that, a rebuild for a new part takes about a minute.

```bash
bazel run -c opt //:omts_solution --//:workpiece=workshop_part -- \
  --address=localhost:17080 --operation_mode=sim --validation_policy=recoverable

# Once per clone: build the three model bundles. Setup
# step 04 already exported the SAM 3 weights to this folder.
P=@intrinsic-core//intrinsic_perception/intrinsic/perception/service/nvidia_pose_estimator
bazel build --repo_env=NVIDIA_POSE_ESTIMATOR_MODELS_DIR="$HOME/.cache/intrinsic/nvidia_pose_estimator_models" \
  "$P:foundationpose_model_data_asset" "$P:foundationstereo_model_data_asset" "$P:sam3_model_data_asset"

# The perception models must be reinstalled after every deploy:
D=bazel-bin/external/intrinsic-core+/intrinsic_perception/intrinsic/perception/service/nvidia_pose_estimator
for m in foundationpose foundationstereo sam3; do
  inctl asset install --address=localhost:17080 "$D/${m}_model_data_asset.bundle.tar"
done

# Register the part. Every part uses the same ID, and registering over an
# installed ID keeps the old one, so remove it first:
inctl asset uninstall --address=localhost:17080 ai.intrinsic.workshop_part_estimator_text || true
bazel run -c opt @intrinsic-core//intrinsic_perception/intrinsic/perception/service/tools:register_using_ioc_train_service -- \
  --address=localhost:17080 \
  --scene_object_id=ai.intrinsic.workshop_part \
  --pose_estimator_id=ai.intrinsic.workshop_part_estimator_text \
  --confidence_threshold=0.5 --visibility_threshold=0.5 \
  --text_prompt="metal bracket"

# Recreate the pose estimator so it loads the models and the new registration
# (it caches the prompt per ID). It takes a few minutes to be ready the first time.
inctl service delete --address=localhost:17080 nvidia_pose_estimator_service
inctl service add --address=localhost:17080 ai.intrinsic.nvidia_pose_estimator_service
```

Run one cycle. This is the zero-shot baseline: the robot has only the CAD model and the text prompt.

```bash
inctl world reset --address=localhost:17080
bazel run -c opt //src:omts_app -- --address=localhost:17080 \
  --config=configs/omts_objects/app_config.yaml --num_cycles=1
```

It ends with `Execution successful` when every step of the cycle ran without an error. The simulated gripper doesn't model friction, so a pick that reaches the part counts as held.

## 3. Render training images

A detector learns from examples: an image plus the right answer. `render_part.py` makes them with [BlenderProc](https://github.com/DLR-RM/BlenderProc), which renders scenes in Blender and knows where every pixel came from, so each image comes with exact labels: box, mask and 6D pose.

The images vary what we can't know about the place the robot will work (table, light, clutter, the part's colour) and stay close to what we do know (the robot's camera). A model trained on them then has to learn the part's shape, the one thing that never changes.

Install BlenderProc, download the table textures (16 surfaces from [ambientCG](https://ambientcg.com), CC0, about 340 MB), and unpack the other IPD parts to use as clutter (the zip from section 1):

```bash
uv tool install blenderproc==2.8.0
./download_textures.sh
unzip -j downloads/ipd_models.zip 'models/*.ply' -d downloads/ipd_models/
```

Render, for a part checked in section 1:

```bash
blenderproc run render_part.py parts/ipd_obj_000004 --out renders/ipd_obj_000004 \
  --num-images 1000 --clutter downloads/ipd_models
```

The first run takes longer, once: BlenderProc downloads Blender 4.2 into `~/blender/` (pass `--blender-install-path DIR` on every run to put it elsewhere), the GPU compiles its render code (about 4 minutes), and the first write fetches the [BOP toolkit](https://github.com/thodan/bop_toolkit) from GitHub. After that, each image takes about 2.4 s on an RTX laptop GPU, so 1,000 images take about 40 minutes, using 2 to 3 GB of GPU memory. With no NVIDIA GPU it renders on the CPU instead: about 8 s per image on 24 cores.

Options: `--seed N` (default 0) picks the random scenes, and the same seed gives the same images. `--clutter FOLDER` takes half the clutter from the mesh files in a folder, in any units, and the other half from simple shapes. We use the other IPD parts: metal machined parts look like the part, so the model has to learn its holes and edges, not only "the thing that isn't a sphere". Leave it out for simple shapes only. A mesh with the same file name as the part's source mesh is skipped, so the part never appears unlabelled.

Check the results by eye:

```bash
uv run contact_sheet.py renders/ipd_obj_000004
```

It writes `contact_sheet.png`: 24 images with the visible box in green and the part's mesh drawn in red dots from its pose label. The dots should sit on the part.

What each image varies, and why:

| What | Range | Why |
| --- | --- | --- |
| Part pose | One of the resting poses from `report.json`, by how likely it is; any turn and spot | Parts lie where gravity puts them, never balanced on an edge |
| Part material | Light grey to near-black, matte to fairly shiny, sometimes a muted colour | The CAD file has no colour, and the real part's may be unknown |
| Table and walls | About 60% of tables are plain near-black to mid grey, matte to satin (half the scenes below, plus every sim-look scene); the rest get one of the 16 textures. The walls get a texture or a plain colour | The workcell's table is plain and dark (the sim's is near-black), so most images should look like it; the textures keep the model from learning "dark grey means table" |
| Clutter | 0 to 10 objects, 0.4 to 2 times the part's size, half simple shapes and half other metal parts, dropped with physics | Other things on the table, look-alikes the model must tell apart, and parts partly hidden behind them |
| Lights | 1 to 4, dim to bright, warm to cool, hard or soft shadows, sometimes glare off the table | Lighting changes between places and times of day |
| Camera | 50 to 70 cm away, 30 to 45 degrees from vertical, any roll, focal length within 10% of the robot camera's | Close to the robot's wrist camera (38.5 degrees from vertical in the sim), so the part is the size in pixels the robot will see. Tilted further, the wide lens sees more wall |
| The sim's look | 15% of scenes: near-black table, light grey part, flat shadowless light, no clutter | The model is tested in the simulated workcell first |

Images where under 10% of the part is visible, hidden or cut off by the image edge, are dropped and replaced (`--min-visib` changes the threshold). Below that, the label would say "part here" over pixels that barely show it. Mostly-hidden views above 10% stay, because they're the hard cases: each image's `visib_fract` is in `image_settings.json`, so you decide which to throw out when you curate. The check measures hiding, not contrast: a dark part on a dark table still counts as visible, so look for those in Voxel51.

What it writes to `renders/<name>/`, in [BOP format](https://github.com/thodan/bop_toolkit/blob/master/docs/bop_datasets_format.md), plus one COCO file:

```text
renders/ipd_obj_000004/
├── camera.json
├── coco_annotations.json     # all images: visible box and visible mask, for training a detector
├── image_settings.json       # each image's render settings, to filter on in Voxel51
├── models/obj_000001.ply     # the part, in mm
├── render_info.json          # seed, image count, how many were dropped, time taken
└── train_pbr/000000/         # 1,000 images per folder
    ├── rgb/000000.jpg        # the image
    ├── depth/000000.png      # distance per pixel, in mm
    ├── mask/000000_000000.png       # the part's whole outline, hidden bits included
    ├── mask_visib/000000_000000.png # only the visible pixels
    ├── scene_gt.json         # 6D pose of the part, relative to the camera
    ├── scene_gt_info.json    # visible share (visib_fract), whole and visible boxes
    ├── scene_gt_coco.json    # BOP's own COCO file for the folder: boxes include hidden bits
    └── scene_camera.json     # lens and camera pose for each image
```

The detector trains on the visible box (`bbox_visib`), because that's what the camera sees. The pose step fits the whole CAD model to the visible pixels, so it handles the hidden side.

### Per-image settings

`image_settings.json` records the random choices behind every image, so you can filter the pool in Voxel51 ("only dim lighting", "only images where most of the part shows") before picking a training set. It's one JSON object keyed by image path, the same path as `file_name` in `coco_annotations.json`, so each entry joins to its COCO image:

```python
import json
from pathlib import Path

settings = json.loads(Path("renders/ipd_obj_000004/image_settings.json").read_text())
settings["train_pbr/000000/rgb/000000.jpg"]["total_light_power_w"]
```

Views of one scene share its table, walls, part material and clutter; camera and lights change per view.

| Field | Meaning |
| --- | --- |
| `bop_scene_id`, `bop_image_id` | The image's BOP chunk and frame id (`train_pbr/<scene>/rgb/<image>.jpg`) |
| `seed`, `scene_index`, `view_index` | The run's `--seed`; which rendered scene the image came from (counted from 0), and which view of it |
| `sim_look` | `true` if the scene copies the OMTS sim's look |
| `part_resting_pose` | The resting pose the part lies in, numbered as `check_part.py` prints it |
| `part_colour_rgb`, `part_brightness` | The part's base colour (linear RGB, 0 to 1) and its mean: near 0 is a black part |
| `part_roughness`, `part_metallic` | The part's surface, each 0 to 1 |
| `table_texture`, `table_colour_rgb` | The table's ambientCG texture, e.g. `Wood049`, or `null` and its plain colour instead (linear RGB; sim-look scenes are plain near-black) |
| `wall_texture`, `wall_colour_rgb` | The walls' texture, or `null` and their plain colour instead |
| `clutter_simple`, `clutter_meshes` | How many simple shapes and how many mesh objects (from `--clutter`) are on the table |
| `num_lights`, `light_power_w`, `total_light_power_w` | Lights in the view, and each one's brightness as watts at 1 m from the part. Power and colour are `null` in sim-look scenes, whose two flat sun lights don't compare |
| `light_colour_temp_k` | Each light's colour temperature: 2,700 K is warm, 7,500 K cool |
| `hard_shadow_lights`, `glare_light` | How many lights cast hard shadows; whether one sits where its glare off the table reaches the lens |
| `ambient_strength` | The room's ambient light, 0.05 (almost none) to 1 |
| `camera_distance_m`, `camera_tilt_deg`, `camera_roll_deg`, `aim_offset_m` | The camera: distance to the point it aims at, angle from vertical, turn about its own axis, and how far that point is from the part |
| `part_distance_m` | Camera to the part's centre: this sets the part's size in pixels |
| `focal_length_px`, `horizontal_fov_deg` | The lens of this scene |
| `visib_fract`, `bbox_visib_w_px`, `bbox_visib_h_px` | Share of the part visible, and its visible box size in pixels, copied from `scene_gt_info.json` |
