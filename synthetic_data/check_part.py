# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "matplotlib==3.11.2",
#   "networkx==3.7",
#   "numpy==2.5.5",
#   "scipy==1.18.1",
#   "trimesh==5.2.5",
# ]
# ///
"""Checks whether the OMTS robot can pick a part, from its CAD mesh alone.

This is the first step for any new part in the workshop. Run it before
rendering synthetic images or adding the part to the simulated workcell:

    uv run check_part.py path/to/part.stl --units mm

It loads the mesh, converts it to metres, checks the mesh rules OMTS's grasp
planner enforces, finds the poses the part settles into when dropped on a
table, and runs OMTS's own top-down grasp search (`third_party/omts/`) on
each pose. Results go to `parts/<name>/`:

- `part.ply`: the mesh in metres, which later steps (rendering, the sim) read
- `report.json`: the checks, and each resting pose with its grips
- `poses.png`: a picture of each resting pose, with the best grip marked

Exit codes: 0 if at least one likely resting pose can be gripped, 1 if none
can, 2 if the mesh breaks a rule or the command is wrong.
"""

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # write PNGs without needing a display
import matplotlib.pyplot as plt
import numpy as np
import trimesh
from mpl_toolkits.mplot3d.art3d import Poly3DCollection

# OMTS's grasp code is copied unchanged into third_party/omts (see its README).
sys.path.insert(0, str(Path(__file__).resolve().parent / "third_party" / "omts"))
import candidates

# Robotiq Hand-E jaw geometry, from OMTS configs/common/grippers.yaml.
HAND_E = candidates.GripperModel(
    min_width_m=0.01, max_width_m=0.06, contact_depth_m=0.022
)

UNIT_SCALE: dict[str, float] = {"m": 1.0, "cm": 0.01, "mm": 0.001}

# Resting poses less likely than this are rare enough to ignore: the part is
# placed on purpose in the workcell, never tossed.
MIN_POSE_PROBABILITY = 0.05


def plural(count: int, noun: str) -> str:
    """Formats a count with its noun, e.g. "1 grip" or "3 grips"."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def load_mesh(path: Path, units: str) -> trimesh.Trimesh:
    """Loads a mesh file and converts it to metres.

    Args:
        path: STL, PLY, OBJ or GLB file. A file with several pieces (a GLB
            scene, say) is merged into one mesh.
        units: unit the file's coordinates are in, a key of `UNIT_SCALE`

    Returns:
        the mesh in metres, with exact duplicate vertices merged
    """
    mesh = trimesh.load(path, force="mesh")
    # Many exporters store a seam vertex twice; merge only exact copies (the
    # same rule OMTS uses), since rounding can collapse tiny real triangles.
    mesh.merge_vertices()
    mesh.apply_scale(UNIT_SCALE[units])
    return mesh


def check_mesh_rules(mesh: trimesh.Trimesh) -> str | None:
    """Applies the mesh rules of OMTS's grasp planner.

    Args:
        mesh: the part in metres

    Returns:
        None if the mesh passes, else the planner's reason for rejecting it
    """
    try:
        candidates.validate_mesh(mesh.vertices, mesh.faces)
    except ValueError as error:
        return str(error)
    return None


def find_resting_poses(mesh: trimesh.Trimesh) -> list[tuple[np.ndarray, float]]:
    """Finds the poses the part is likely to settle into on a flat table.

    Args:
        mesh: the part in metres

    Returns:
        (pose, probability) pairs, most likely first: every pose at least
        `MIN_POSE_PROBABILITY` likely, or the single most likely pose if none
        is (a near-round part spreads its probability over many poses). Each
        pose is a 4x4 transform from the part's frame to a world frame where
        the table is the plane z = 0.
    """
    # trimesh perturbs the centre of mass at random to estimate probabilities;
    # a fixed seed makes the report the same on every run.
    np.random.seed(0)
    poses, probabilities = trimesh.poses.compute_stable_poses(mesh, n_samples=5)
    likely = [
        (pose, float(p))
        for pose, p in zip(poses, probabilities)
        if p >= MIN_POSE_PROBABILITY
    ]
    if not likely and len(poses):
        likely = [(poses[0], float(probabilities[0]))]
    return likely


def contact_points(grasp: candidates.Candidate) -> np.ndarray:
    """Returns the two jaw contact points of a grasp candidate.

    Args:
        grasp: a candidate from `candidates.top_down_grasps`

    Returns:
        array of shape (2, 3), world coordinates in metres
    """
    # The tool frame sits contact_depth_m above the point midway between the
    # contacts; its x axis is the jaw closing axis.
    center = grasp.grasp[:3, 3] - np.array([0.0, 0.0, HAND_E.contact_depth_m])
    jaw_axis = grasp.grasp[:3, 0]
    return np.stack(
        [center - jaw_axis * grasp.width_m / 2, center + jaw_axis * grasp.width_m / 2]
    )


def draw_poses(mesh: trimesh.Trimesh, results: list[dict], out_path: Path) -> None:
    """Draws each resting pose, with the best grip's contacts in red.

    Args:
        mesh: the part in metres, in its own frame
        results: one dict per pose from `main`, with "pose", "probability",
            "grips" and "best_contacts" keys
        out_path: PNG file to write
    """
    light = np.array([0.4, 0.3, 0.85])
    light /= np.linalg.norm(light)
    # At most 5 poses per row, so a part with many poses stays readable.
    cols = min(5, len(results))
    rows = -(-len(results) // cols)
    fig = plt.figure(figsize=(3.5 * cols, 3.8 * rows))
    for i, result in enumerate(results):
        posed = mesh.copy().apply_transform(np.array(result["pose"]))
        # Simple diffuse shading so the shape reads without a real renderer.
        shade = 0.35 + 0.65 * np.clip(posed.face_normals @ light, 0, 1)
        colors = np.column_stack(
            [shade * 0.55, shade * 0.62, shade * 0.72, np.ones_like(shade)]
        )
        ax = fig.add_subplot(rows, cols, i + 1, projection="3d")
        ax.add_collection3d(
            Poly3DCollection(posed.triangles, facecolors=colors, edgecolor="none")
        )
        if result["best_contacts"] is not None:
            contacts = np.array(result["best_contacts"])
            ax.plot(*contacts.T, color="red", marker="o", markersize=8, linewidth=3)
        # Equal axis ranges, so the part isn't stretched.
        center = posed.bounds.mean(axis=0)
        half = posed.extents.max() / 2
        for set_limits, c in zip((ax.set_xlim, ax.set_ylim, ax.set_zlim), center):
            set_limits(c - half, c + half)
        ax.set_box_aspect((1, 1, 1))
        ax.view_init(elev=30, azim=35)
        ax.set_axis_off()
        verdict = plural(result["grips"], "grip") if result["grips"] else "no grip"
        ax.set_title(
            f"pose {i + 1}: {result['probability']:.0%} likely, {verdict}", fontsize=10
        )
    fig.tight_layout()
    fig.savefig(out_path, dpi=90)
    plt.close(fig)


def main() -> int:
    """Runs the checks for one part and writes its report.

    Returns:
        the process exit code: 0 grippable, 1 not grippable, 2 mesh rejected
        (argparse also exits with 2 on a bad command line)
    """
    parser = argparse.ArgumentParser(
        description="Check whether the OMTS robot can pick a part."
    )
    parser.add_argument("mesh", type=Path, help="STL, PLY, OBJ or GLB file")
    parser.add_argument(
        "--units", required=True, choices=UNIT_SCALE, help="unit the file is in"
    )
    parser.add_argument(
        "--name", help="part name (default: the file name without extension)"
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("parts"),
        help="folder for results (default: parts)",
    )
    args = parser.parse_args()
    if not args.mesh.is_file():
        parser.error(f"no such file: {args.mesh}")

    name = args.name or args.mesh.stem
    out_dir = args.out / name
    out_dir.mkdir(parents=True, exist_ok=True)

    mesh = load_mesh(args.mesh, args.units)
    # A file with no triangles (a point cloud, say) has no extents; the mesh
    # rules below reject it.
    size_mm = (
        sorted(round(e * 1000) for e in mesh.extents)
        if mesh.extents is not None
        else None
    )
    size_text = " x ".join(map(str, size_mm)) + " mm" if size_mm else "no size"
    print(f"{name}: {len(mesh.faces)} triangles, {size_text}")
    report: dict = {
        "name": name,
        "source": str(args.mesh),
        "units": args.units,
        "triangles": len(mesh.faces),
        "size_mm": size_mm,
    }

    # Stage 1: mesh rules. A rejected mesh can't be planned on, so stop here.
    problem = check_mesh_rules(mesh)
    report["mesh_problem"] = problem
    if problem:
        print(f"REJECTED: {problem}")
        print(
            "Fix the mesh (close holes, reduce triangles) in a mesh editor such as Blender, then run again."
        )
        (out_dir / "report.json").write_text(json.dumps(report, indent=2))
        return 2
    mesh.export(out_dir / "part.ply")

    # Stage 2: for each likely resting pose, run OMTS's grasp search.
    results = []
    for pose, probability in find_resting_poses(mesh):
        grips = candidates.top_down_grasps(mesh.vertices, mesh.faces, pose, HAND_E)
        results.append(
            {
                "probability": round(probability, 3),
                "pose": pose.round(6).tolist(),
                "grips": len(grips),
                # Candidates come best first: closest to the part's centre.
                "best_width_mm": round(grips[0].width_m * 1000, 1) if grips else None,
                "best_contacts": contact_points(grips[0]).round(6).tolist()
                if grips
                else None,
            }
        )
        verdict = (
            f"{plural(len(grips), 'grip')}, best {results[-1]['best_width_mm']} mm wide"
            if grips
            else "no grip"
        )
        print(f"  resting pose {len(results)} ({probability:.0%} likely): {verdict}")

    report["resting_poses"] = results
    report["grippable"] = any(r["grips"] for r in results)
    (out_dir / "report.json").write_text(json.dumps(report, indent=2))
    if not results:
        print("NOT CHECKED: found no stable resting pose for this mesh.")
        return 1
    draw_poses(mesh, results, out_dir / "poses.png")

    # Near-round parts spread their probability over many unlikely poses;
    # say how much of it the checked poses cover.
    covered = sum(r["probability"] for r in results)
    print(f"Checked {plural(len(results), 'resting pose')}, {covered:.0%} of drops.")
    if report["grippable"]:
        gripped = sum(1 for r in results if r["grips"])
        print(f"OK: grippable in {gripped} of {plural(len(results), 'resting pose')}.")
    else:
        print("NOT GRIPPABLE: no checked resting pose has a top-down Hand-E grip.")
    print(f"Results in {out_dir}/")
    return 0 if report["grippable"] else 1


if __name__ == "__main__":
    sys.exit(main())
