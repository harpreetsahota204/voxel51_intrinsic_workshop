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
