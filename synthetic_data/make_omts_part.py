# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy==2.5.5",
#   "trimesh==5.2.5",
# ]
# ///
"""Writes a checked part into an OMTS checkout, so the workcell can use it.

Second step for a new part, after `check_part.py`:

    uv run make_omts_part.py parts/<name> --omts ~/intrinsic-omts-fork

OMTS knows a part through a "scene object" (mesh, description, manifest) and
an object-world update that places it in the cell. This script writes both
for whatever part `check_part.py` accepted, always under the fixed name
`workshop_part`, so the OMTS build only needs wiring once:

- `models/workshop_part/`: the mesh as GLB, its SDF, and its manifest
- `configs/omts_objects/workshop_part.updates.pbtxt`: where the part sits on
  the infeed table, resting in the pose chosen from the check's report, and
  where the robot sets it down mid-cycle

The workshop cell runs without the CNC machine: a part other than the stock
block may not fit its vise. The cycle's "load" step therefore sets the part
down on the table instead, at the frames this script writes (named as OMTS's
vise frames, so its behaviour tree runs unchanged).

The OMTS side (the `workshop_part` value of the `--//:workpiece` build flag,
the cell's waypoints without the stock block, and an app config without the
CNC machine) lives in our OMTS fork. Rebuild and deploy the solution after
running this.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import trimesh

# OMTS scene object name for the part. Fixed, so swapping parts needs no
# change to OMTS's build files.
PART_NAME = "workshop_part"

# Top of the infeed table's collision surface in the OMTS cell, in metres.
# The stock block (76.2 mm tall) is centred at z = 1.0634 in
# configs/omts/scene.updates.pbtxt, so its bottom is at 1.0253.
TABLE_Z = 1.0253
# Start the part this far above the table, as Intrinsic's demo parts do,
# so the simulator settles it instead of starting it inside the table.
DROP_M = 0.002
# Where the stock block starts on the infeed table (scene.updates.pbtxt).
DEFAULT_XY = (0.3807, 0.0167)
# Where the robot sets the part down instead of loading the CNC vise: on the
# same table, 20 cm from the infeed spot, clear of where the part starts.
SET_DOWN_XY = (0.3807, 0.2167)
# OMTS's tool frame sits this far above the jaw contacts (Hand-E,
# configs/common/grippers.yaml).
CONTACT_DEPTH_M = 0.022
# The pre-place frame is this far above the place frame, as in OMTS's cell.
PRE_PLACE_HEIGHT_M = 0.07
# Tool pointing straight down, the orientation of OMTS's vise frames.
TOOL_DOWN = (0.7071, -0.7071, 0.0, 0.0)

SDF_TEMPLATE = """<?xml version="1.0" ?>
<sdf xmlns:intrinsic="https://intrinsic.ai/" version="1.9">
  <model name="{name}">
    <link name="base_link">
      <visual name="{name}_visual">
        <geometry><mesh><uri>{name}.glb</uri></mesh></geometry>
      </visual>
      <collision name="{name}_collision">
        <geometry><mesh><uri>{name}.glb</uri></mesh></geometry>
      </collision>
    </link>
  </model>
</sdf>
"""

MANIFEST_TEMPLATE = """# proto-file: intrinsic/assets/scene_objects/proto/scene_object_manifest.proto
# proto-message: intrinsic_proto.scene_objects.SceneObjectManifest
metadata {{
  id {{ name: "{name}" package: "ai.intrinsic" }}
  vendor {{ display_name: "Voxel51 x Intrinsic workshop" }}
  display_name: "{display_name}"
}}
"""

PLACEMENT_TEMPLATE = """# proto-file: intrinsic/world/public/proto/object_world_updates.proto
# proto-message: intrinsic_proto.world.ObjectWorldUpdates
# Written by make_omts_part.py from {source}, resting pose {pose_number}.
updates {{
  update_transform {{
    node_a {{ by_name {{ object {{ object_name: "root" }} }} }}
    node_b {{ by_name {{ object {{ object_name: "{name}" }} }} }}
    node_to_update {{ by_name {{ object {{ object_name: "{name}" }} }} }}
    a_t_b {{
      position {{ x: {px:.6f} y: {py:.6f} z: {pz:.6f} }}
      orientation {{ x: {qx:.6f} y: {qy:.6f} z: {qz:.6f} w: {qw:.6f} }}
    }}
  }}
}}
"""

FRAME_TEMPLATE = """updates {{
  create_frame {{
    new_frame_name: "{frame}"
    parent_t_new_frame {{
      position {{ x: {x:.4f} y: {y:.4f} z: {z:.4f} }}
      orientation {{ x: {qx} y: {qy} z: {qz} w: {qw} }}
    }}
    parent_object_with_filter {{ reference {{ by_name {{ object_name: "root" }} }} }}
  }}
}}
"""


def choose_pose(report: dict, pose_number: int | None) -> int:
    """Picks the resting pose to place the part in.

    Args:
        report: the parsed `report.json` from `check_part.py`
        pose_number: 1-based pose asked for on the command line, or None to
            take the most likely pose that has a grip

    Returns:
        the 1-based number of the chosen pose

    Raises:
        SystemExit: if the asked-for pose doesn't exist or has no grip, or no
            pose has a grip
    """
    poses = report["resting_poses"]
    if pose_number is None:
        # Poses are stored most likely first.
        grippable = [i + 1 for i, p in enumerate(poses) if p["grips"]]
        if not grippable:
            sys.exit("No resting pose has a grip; run check_part.py on another part.")
        return grippable[0]
    if not 1 <= pose_number <= len(poses):
        sys.exit(f"--pose must be between 1 and {len(poses)}.")
    if not poses[pose_number - 1]["grips"]:
        sys.exit(f"Resting pose {pose_number} has no grip; choose another with --pose.")
    return pose_number


def placement(
    mesh: trimesh.Trimesh, pose: np.ndarray, xy: tuple[float, float]
) -> np.ndarray:
    """Computes where the part goes in the cell, as a transform from root.

    Args:
        mesh: the part in metres, in its own frame
        pose: 4x4 resting pose from the report: part frame to a frame where
            the table is z = 0
        xy: where the centre of the part's footprint goes on the table, metres

    Returns:
        4x4 transform from the cell's root frame to the part's frame
    """
    # Where the posed part's footprint centre ends up, so we can move it to xy.
    posed = mesh.copy().apply_transform(pose)
    center_x, center_y = posed.bounds.mean(axis=0)[:2]
    shift = np.eye(4)
    shift[:3, 3] = [xy[0] - center_x, xy[1] - center_y, TABLE_Z + DROP_M]
    return shift @ pose


def set_down_frames(contact_height_m: float) -> str:
    """Writes the frames where the robot sets the part down mid-cycle.

    The part rests in the same pose as at the pick, so the tool sits at the
    same height above the table as when it gripped the part. At run time the
    robot may choose a different grip, at a different height; that's fine,
    because OMTS lowers the part until it feels contact. Only if that times
    out twice does it move straight to this frame.

    Args:
        contact_height_m: height of the jaw contacts above the table at the
            pick, from the report's best grip

    Returns:
        object-world updates creating `machine_approach`, `vise_pre_place`
        and `vise_place` above the set-down spot
    """
    x, y = SET_DOWN_XY
    place_z = TABLE_Z + DROP_M + contact_height_m + CONTACT_DEPTH_M
    heights = {
        "machine_approach": place_z + 2 * PRE_PLACE_HEIGHT_M,
        "vise_pre_place": place_z + PRE_PLACE_HEIGHT_M,
        "vise_place": place_z,
    }
    qx, qy, qz, qw = TOOL_DOWN
    return "".join(
        FRAME_TEMPLATE.format(frame=frame, x=x, y=y, z=z, qx=qx, qy=qy, qz=qz, qw=qw)
        for frame, z in heights.items()
    )


def main() -> None:
    """Writes the part's OMTS files from a `check_part.py` result folder."""
    parser = argparse.ArgumentParser(
        description="Write a checked part into an OMTS checkout."
    )
    parser.add_argument(
        "part_dir", type=Path, help="a parts/<name> folder from check_part.py"
    )
    parser.add_argument(
        "--omts", type=Path, required=True, help="the OMTS checkout (our fork)"
    )
    parser.add_argument(
        "--pose",
        type=int,
        help="resting pose number (default: most likely with a grip)",
    )
    parser.add_argument(
        "--xy",
        type=float,
        nargs=2,
        default=DEFAULT_XY,
        metavar=("X", "Y"),
        help="where the part sits on the table, metres (default: the stock block's spot)",
    )
    args = parser.parse_args()

    report_path = args.part_dir / "report.json"
    if not report_path.is_file():
        parser.error(f"no report.json in {args.part_dir}; run check_part.py first")
    # The workshop_part slot exists only in our fork; upstream OMTS would take
    # the files and then fail to build.
    if not (args.omts / "models" / PART_NAME / "BUILD").is_file():
        parser.error(
            f"{args.omts} has no models/{PART_NAME}/BUILD: use our OMTS fork "
            "(github.com/harpreetsahota204/intrinsic-omts, branch workshop)"
        )
    report = json.loads(report_path.read_text())
    if not report.get("grippable"):
        sys.exit("check_part.py found no grip for this part; it can't be used.")

    pose_number = choose_pose(report, args.pose)
    chosen = report["resting_poses"][pose_number - 1]
    mesh = trimesh.load(args.part_dir / "part.ply", force="mesh")
    world_t_part = placement(mesh, np.array(chosen["pose"]), args.xy)
    # Both contacts of a top-down grip sit at the same height (the report's
    # pose frame has the table at z = 0).
    contact_height_m = chosen["best_contacts"][0][2]

    # The scene object: mesh, SDF and manifest, named like Intrinsic's demo parts.
    model_dir = args.omts / "models" / PART_NAME
    model_dir.mkdir(parents=True, exist_ok=True)
    mesh.export(model_dir / f"{PART_NAME}.glb")
    (model_dir / f"{PART_NAME}.sdf").write_text(SDF_TEMPLATE.format(name=PART_NAME))
    (model_dir / f"{PART_NAME}_manifest.textproto").write_text(
        MANIFEST_TEMPLATE.format(
            name=PART_NAME, display_name=f"Workshop part: {report['name']}"
        )
    )

    # The placement: an object-world update applied when the solution deploys.
    qw, qx, qy, qz = trimesh.transformations.quaternion_from_matrix(world_t_part)
    px, py, pz = world_t_part[:3, 3]
    objects_dir = args.omts / "configs" / "omts_objects"
    objects_dir.mkdir(parents=True, exist_ok=True)
    (objects_dir / f"{PART_NAME}.updates.pbtxt").write_text(
        PLACEMENT_TEMPLATE.format(
            source=report["name"],
            pose_number=pose_number,
            name=PART_NAME,
            px=px,
            py=py,
            pz=pz,
            qx=qx,
            qy=qy,
            qz=qz,
            qw=qw,
        )
        + set_down_frames(contact_height_m)
    )

    print(f"Wrote {report['name']} as {PART_NAME}, resting pose {pose_number}:")
    print(f"  {model_dir}/")
    print(f"  {objects_dir / f'{PART_NAME}.updates.pbtxt'}")


if __name__ == "__main__":
    main()
