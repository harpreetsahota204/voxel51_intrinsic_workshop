# Synthetic data

Makes labeled training images of a part from its CAD model. [`LOOP.md`](../LOOP.md#2-curate) explains where this fits in the workshop.

The scripts work for any part that fits the workcell, so you can swap in your own CAD model. So far there is one script, the part check. The renderer comes next.

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/). Each script lists its own pinned dependencies, and `uv run` installs them the first time.
- Any machine: the part check needs no GPU and no simulator.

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

`make_omts_part.py` writes a checked part into OMTS, so the robot can pick it in simulation. It needs our fork of OMTS, which adds a `workshop_part` slot to the workcell. (Not yet installed by `setup/02_intrinsic_core`; for now, clone [`harpreetsahota204/intrinsic-omts`](https://github.com/harpreetsahota204/intrinsic-omts), branch `workshop`.)

```bash
uv run make_omts_part.py parts/ipd_obj_000004 --omts path/to/intrinsic-omts
```

It writes two things into the OMTS checkout, always under the name `workshop_part`, so swapping parts never changes OMTS's build files:

| Path in OMTS | Contents |
| --- | --- |
| `models/workshop_part/` | The mesh (GLB), its description (SDF) and its manifest |
| `configs/omts_objects/workshop_part.updates.pbtxt` | Where the part starts on the infeed table, in the most likely resting pose with a grip (`--pose N` picks another), and where the robot sets it down mid-cycle |

The workshop cell skips the CNC machine: a new part may not fit its vise. The cycle picks the part, sets it down on the table, picks it again, and returns it to the infeed, where OMTS moves it to a new random spot for the next cycle.

Then rebuild and deploy, reinstall the perception models, and register the part with a text prompt that describes it. From the OMTS checkout (about a minute once OMTS has been built once):

```bash
bazel run -c opt //:omts_solution --//:workpiece=workshop_part -- \
  --address=localhost:17080 --operation_mode=sim --validation_policy=recoverable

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
