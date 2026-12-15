# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "mcap==1.7.0",
#   "mcap-ros2-support==0.7.0",
#   "numpy==2.5.5",
#   "scipy==1.18.1",
#   "trimesh==5.2.5",
# ]
# ///
"""Scores whether the robot saw the part correctly in each recorded cycle.

Run it after `record_cycle.sh`, on the folder holding the episodes:

    uv run score_episodes.py RECORDINGS/episodes

`outcome.json`'s `success` only says that OMTS ran every step without an
error. This script adds whether the pose the robot acted on was right, by
comparing it with where the simulator really had the part, and writes the
result into each episode's `outcome.json`:

- `pose_ok`: the pose estimate was within the threshold (below), or null with
  a `pose_note` when it can't be scored (no estimate in the cycle, no `/tf`)
- `success_ran_and_seen`: `success` (OMTS ran) AND `pose_ok`
- `pose_add_s_mm`, `pose_add_mm`, `pose_translation_error_mm`,
  `pose_rotation_error_deg`, `pose_threshold_mm`: the errors and threshold
- `pose_true_resting_pose`, `pose_estimated_resting_pose`: which of
  `check_part.py`'s resting poses the part was really in, and which one the
  estimate put it in (numbered as in the part's `report.json`, from 1)

The rule: `pose_ok` when the ADD-S error is under 10% of the part's diameter
(the largest distance between two of its mesh vertices), the cut-off pose
results on LINEMOD and YCB-Video are reported with. ADD-S moves the part's surface points by
the estimated pose and by the true pose, and averages, over the estimated
points, the distance to the nearest true point. A part that looks the same
turned around (a cube, a cylinder) scores about 0 (the spacing of the
points) in any of its look-alike poses, so it needs no list of the part's symmetries and works for any CAD file. ADD,
the same average without the nearest-point search (each point against its own
moved copy), is kept for information: it is large for a symmetric part even
when the estimate is as good as it can be.

Which poses are compared. The pose estimator's result reaches the robot by
moving the part in the robot's belief world: on `/tf`, the frame
`workshop_part/base_link` under `root` jumps to the estimate (it equals the
estimator's camera-frame pose times its `world_t_camera`, from the debug
dump). Before the estimate, `/tf` holds whatever the belief world had (the
configured start pose, or the last cycle's estimate). When the gripper picks
the part, the frame is re-parented to `gripper/gripper_body`. So the estimate
the robot acted on is the last change of `root` -> `workshop_part/base_link`
before that re-parenting (the last one in the recording if the pick never
happened). The truth is `/sim/tf`'s `root` -> `sim/workshop_part/base_link`
(the simulator's own transforms, renamed by `sim_tf_relay.py`) at that same
moment, while the part lies still on the table. Both are from the same
`root` frame, in metres, and use the same part frame as the mesh: the
estimator's CAD model, the simulator's part and `part.ply` are the same file.

The surface points are 5,000 points sampled evenly over the mesh (fixed
seed), not the vertices: CAD meshes put many vertices on curves and few on
flat faces, which would weight the average towards the curves.

Episodes still being written (a `.mcap.partial` file, or no `outcome.json`)
are skipped. Rerunning rewrites only the keys above. Rerunning
`episode_outcome.py` on an episode drops them, so score again after it.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from mcap.reader import make_reader
from mcap_ros2.decoder import DecoderFactory
from scipy.spatial import KDTree
from scipy.spatial.distance import pdist
from scipy.spatial.transform import Rotation

# The part's frame in the robot's belief (`/tf`) and in the simulator's truth
# (`/sim/tf`, where `sim_tf_relay.py` prefixes every frame but `root`).
ROOT = "root"
PART_FRAME = "workshop_part/base_link"
SIM_PART_FRAME = "sim/" + PART_FRAME

# pose_ok when ADD-S is under this fraction of the part's diameter.
THRESHOLD_FRACTION = 0.10

# Surface points for ADD and ADD-S; at 5,000 a 5 cm part has a point about
# every millimetre. A fixed seed gives the same numbers on every run.
NUM_POINTS = 5000
SEED = 0

# A rotation error this large means the estimate turned the part over
# (about 90 or 180 degrees), not a small misfit.
FLIP_DEG = 45.0

# Two `/tf` values closer than this (metres, or quaternion components) are the
# same pose republished, not a new estimate.
SAME_POSE = 1e-6

# `check_part.py` writes the part folders here, one per part name.
PARTS_DIR = Path(__file__).resolve().parent.parent / "synthetic_data" / "parts"

# The keys this script owns in outcome.json; a rerun replaces exactly these.
SCORE_KEYS = (
    "pose_ok",
    "pose_note",
    "success_ran_and_seen",
    "pose_add_s_mm",
    "pose_add_mm",
    "pose_translation_error_mm",
    "pose_rotation_error_deg",
    "pose_threshold_mm",
    "pose_true_resting_pose",
    "pose_estimated_resting_pose",
)

# The grasp planner's error when it finds no grip on the part as it believes it lies.
NO_GRASPS = "(0 found)"


class Part:
    """A part's mesh, reduced to what scoring needs.

    Attributes:
        points: NUM_POINTS surface points in the part's frame, metres, (N, 3)
        diameter_m: the largest distance between two mesh vertices, metres
        resting_ups: for each resting pose in `report.json`, the part-frame
            direction that points up when the part lies that way, (K, 3);
            empty if the folder has no report
        resting_grips: the number of grips `check_part.py` found per resting pose
    """

    def __init__(self, part_dir: Path) -> None:
        """Loads `part.ply` (metres) and, if present, `report.json`.

        Args:
            part_dir: a part folder made by `check_part.py`
        """
        mesh = trimesh.load(part_dir / "part.ply", force="mesh")
        self.points, _ = trimesh.sample.sample_surface(mesh, NUM_POINTS, seed=SEED)
        # The farthest two vertices are both on the convex hull, which is far
        # smaller than the mesh, so the all-pairs distance stays cheap.
        self.diameter_m = float(pdist(mesh.convex_hull.vertices).max())

        report = part_dir / "report.json"
        poses = (
            json.loads(report.read_text())["resting_poses"] if report.exists() else []
        )
        # A resting pose maps the part frame to a frame whose z is up from the
        # table, so the part-frame up direction is the rotation's third row.
        self.resting_ups = np.array([np.array(pose["pose"])[2, :3] for pose in poses])
        self.resting_grips = [pose["grips"] for pose in poses]

    def resting_pose(self, world_from_part: np.ndarray) -> int | None:
        """Finds which resting pose a posed part is closest to lying in.

        Args:
            world_from_part: 4x4 pose of the part in `root`, whose z is up

        Returns:
            the resting pose's number in `report.json`, from 1; None without a report
        """
        if not len(self.resting_ups):
            return None
        up_in_part = world_from_part[2, :3]  # world z, expressed in the part frame
        return int(np.argmax(self.resting_ups @ up_in_part)) + 1


def to_matrix(transform: Any) -> np.ndarray:
    """Converts a ROS `geometry_msgs/Transform` into a 4x4 matrix.

    Args:
        transform: a decoded message's `transform` field (`translation`,
            `rotation` as a quaternion)

    Returns:
        the 4x4 homogeneous transform, metres
    """
    t, q = transform.translation, transform.rotation
    matrix = np.eye(4)
    matrix[:3, :3] = Rotation.from_quat([q.x, q.y, q.z, q.w]).as_matrix()
    matrix[:3, 3] = [t.x, t.y, t.z]
    return matrix


def read_poses(
    mcap_path: Path,
) -> tuple[np.ndarray | None, np.ndarray | None, str | None]:
    """Reads the estimate the robot acted on and the true pose at that moment.

    Args:
        mcap_path: the episode's recording

    Returns:
        (estimate, truth, note): the two 4x4 poses in `root`, or Nones and a
        note saying why they couldn't be read
    """
    belief = None  # the latest root-parented belief value, as (translation, quaternion)
    estimate = estimate_time = None
    truths: list[tuple[int, np.ndarray]] = []
    attached = False
    with mcap_path.open("rb") as stream:
        reader = make_reader(stream, decoder_factories=[DecoderFactory()])
        messages = reader.iter_decoded_messages(
            topics=["/tf", "/sim/tf"], log_time_order=True
        )
        for _, channel, message, decoded in messages:
            for transform in decoded.transforms:
                if (
                    channel.topic == "/sim/tf"
                    and transform.child_frame_id == SIM_PART_FRAME
                ):
                    truths.append((message.log_time, to_matrix(transform.transform)))
                elif channel.topic == "/tf" and transform.child_frame_id == PART_FRAME:
                    if transform.header.frame_id != ROOT:
                        # The gripper took the part: the estimate has been used.
                        attached = True
                        break
                    t, q = transform.transform.translation, transform.transform.rotation
                    value = np.array([t.x, t.y, t.z, q.x, q.y, q.z, q.w])
                    if belief is not None and np.abs(value - belief).max() > SAME_POSE:
                        estimate = to_matrix(transform.transform)
                        estimate_time = message.log_time
                    belief = value
            if attached:
                break

    if belief is None:
        return None, None, "no /tf for the part in the recording"
    if estimate is None:
        return None, None, "no pose estimate reached the robot in this cycle"
    if not truths:
        return None, None, "no /sim/tf for the part in the recording"
    # The truth sample nearest the estimate; the part lies still then.
    _, truth = min(truths, key=lambda sample: abs(sample[0] - estimate_time))
    return estimate, truth, None


def pose_errors(points: np.ndarray, estimate: np.ndarray, truth: np.ndarray) -> dict:
    """Computes the pose error metrics between an estimate and the truth.

    Args:
        points: surface points in the part's frame, metres, (N, 3)
        estimate: 4x4 estimated pose
        truth: 4x4 true pose, in the same frame as `estimate`

    Returns:
        ADD-S, ADD and translation error in millimetres, rotation error in
        degrees, under their outcome.json keys, unrounded
    """
    moved_estimate = points @ estimate[:3, :3].T + estimate[:3, 3]
    moved_truth = points @ truth[:3, :3].T + truth[:3, 3]
    nearest, _ = KDTree(moved_truth).query(moved_estimate)
    paired = np.linalg.norm(moved_estimate - moved_truth, axis=1)
    shift = np.linalg.norm(estimate[:3, 3] - truth[:3, 3])
    relative = estimate[:3, :3].T @ truth[:3, :3]
    # The rotation angle from the trace, clipped against rounding just past +-1.
    angle = np.arccos(np.clip((np.trace(relative) - 1) / 2, -1.0, 1.0))
    return {
        "pose_add_s_mm": float(nearest.mean()) * 1000,
        "pose_add_mm": float(paired.mean()) * 1000,
        "pose_translation_error_mm": float(shift) * 1000,
        "pose_rotation_error_deg": float(np.degrees(angle)),
    }


def score(outcome: dict, mcap_path: Path, part: Part | None) -> dict:
    """Computes this script's outcome keys for one episode.

    Args:
        outcome: the episode's current `outcome.json`
        mcap_path: the episode's recording
        part: the part in the cycle; None if its folder wasn't found

    Returns:
        a value for every key in SCORE_KEYS
    """
    scores: dict = dict.fromkeys(SCORE_KEYS)
    if part is None:
        scores["pose_note"] = f"no part folder for {outcome.get('part')!r}"
    else:
        estimate, truth, scores["pose_note"] = read_poses(mcap_path)
        if scores["pose_note"] is None:
            errors = pose_errors(part.points, estimate, truth)
            threshold_mm = THRESHOLD_FRACTION * part.diameter_m * 1000
            scores["pose_ok"] = errors["pose_add_s_mm"] < threshold_mm
            # Rounded only for storage: hundredths of a millimetre, tenths of a degree.
            for key, value in errors.items():
                scores[key] = round(value, 1 if key.endswith("_deg") else 2)
            scores["pose_threshold_mm"] = round(threshold_mm, 2)
            scores["pose_true_resting_pose"] = part.resting_pose(truth)
            scores["pose_estimated_resting_pose"] = part.resting_pose(estimate)
    # A cycle that didn't run through failed whatever the pose; one that did is
    # only as good as its pose, unknown if the pose couldn't be scored.
    scores["success_ran_and_seen"] = scores["pose_ok"] if outcome["success"] else False
    return scores


def find_episodes(episodes_dir: Path) -> list[Path]:
    """Lists the finished episode folders.

    Args:
        episodes_dir: the folder holding one subfolder per episode

    Returns:
        folders with `<name>.mcap` and `outcome.json` and no `.mcap.partial`
        (the recorder still writing), sorted by name
    """
    return [
        folder
        for folder in sorted(episodes_dir.iterdir())
        if (folder / f"{folder.name}.mcap").is_file()
        and (folder / "outcome.json").is_file()
        and not (folder / f"{folder.name}.mcap.partial").exists()
    ]


def rate(count: int, total: int) -> str:
    """Formats a count as a share of a total.

    Args:
        count: how many cycles passed
        total: how many cycles were counted

    Returns:
        `count/total (percent)`, or `0/0` when there was nothing to count
    """
    return f"{count}/{total} ({100 * count / total:.0f}%)" if total else "0/0"


def describe_resting(number: int | None, grips: list[int]) -> str:
    """Formats a resting pose number with its grip count, such as `1 (0 grips)`.

    Args:
        number: the resting pose's number, from 1; None if unknown
        grips: grip counts per resting pose, from the part's report

    Returns:
        the description, or `?` when the pose or its grips aren't known
    """
    if number is None or number > len(grips):
        return "?"
    return f"{number} ({grips[number - 1]} grips)"


def print_summary(outcomes: list[dict], parts: dict[str, Part | None]) -> None:
    """Prints the success rates, the failure breakdown, and the 0-grasp cycles.

    Args:
        outcomes: the scored outcome records
        parts: the loaded parts by name, for their resting poses' grip counts
    """
    total = len(outcomes)
    scored = [o for o in outcomes if o["pose_ok"] is not None]
    ran_ok = sum(o["success"] for o in outcomes)
    pose_ok = sum(o["pose_ok"] for o in scored)
    both = sum(o["success_ran_and_seen"] is True for o in outcomes)
    print(f"\n{total} cycles")
    print(f"  ran_ok (success):      {rate(ran_ok, total)}")
    print(f"  pose_ok:               {rate(pose_ok, len(scored))} of scored cycles")
    print(f"  success_ran_and_seen:  {rate(both, total)}")

    reasons = Counter()
    for o in outcomes:
        if not o["success"]:
            reasons[f"{o['failed_step'] or o['status']}: {o['error'] or ''}"] += 1
        elif o["pose_ok"] is False:
            reasons["ran, but the pose was off"] += 1
        elif o["pose_ok"] is None:
            reasons[f"ran, pose not scored: {o['pose_note']}"] += 1
    if reasons:
        print("\nWhy cycles didn't succeed:")
        for reason, count in reasons.most_common():
            print(f"  {count:3d}  {reason[:100]}")

    no_grasps = [
        o for o in outcomes if not o["success"] and NO_GRASPS in (o["error"] or "")
    ]
    if not no_grasps:
        return
    print("\n'0 grasps found' cycles: was the estimate flipped?")
    print(
        f"  {'episode':<16} {'ADD-S mm':>8} {'rot deg':>8}  {'estimate':<8}  "
        f"{'part really lay in':<20} estimate said"
    )
    for o in no_grasps:
        if o["pose_ok"] is None:
            print(f"  {o['episode']:<16} not scored: {o['pose_note']}")
            continue
        if o["pose_ok"]:
            verdict = "right"
        else:
            verdict = "flipped" if o["pose_rotation_error_deg"] >= FLIP_DEG else "off"
        part = parts.get(o["part"])
        grips = part.resting_grips if part else []
        true_pose = describe_resting(o["pose_true_resting_pose"], grips)
        estimated_pose = describe_resting(o["pose_estimated_resting_pose"], grips)
        print(
            f"  {o['episode']:<16} {o['pose_add_s_mm']:>8.1f} "
            f"{o['pose_rotation_error_deg']:>8.1f}  {verdict:<8}  "
            f"{true_pose:<20} {estimated_pose}"
        )


def write_outcome(path: Path, outcome: dict) -> None:
    """Writes `outcome.json` so a reader never sees half a file.

    Args:
        path: the episode's `outcome.json`
        outcome: the record to write
    """
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(outcome, indent=2) + "\n")
    temporary.replace(path)


def main() -> None:
    """Scores every finished episode, updates its outcome.json, prints a summary."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "episodes_dir", type=Path, help="the folder holding one folder per episode"
    )
    parser.add_argument(
        "--part-dir",
        type=Path,
        help="the part's folder from check_part.py; "
        "default: synthetic_data/parts/<the part in outcome.json>",
    )
    args = parser.parse_args()

    parts: dict[str, Part | None] = {}
    outcomes = []
    for folder in find_episodes(args.episodes_dir):
        outcome_path = folder / "outcome.json"
        outcome = json.loads(outcome_path.read_text())
        name = outcome.get("part")
        if name not in parts:
            part_dir = args.part_dir or PARTS_DIR / str(name)
            has_mesh = (part_dir / "part.ply").is_file()
            parts[name] = Part(part_dir) if has_mesh else None

        scores = score(outcome, folder / f"{folder.name}.mcap", parts[name])
        kept = {key: value for key, value in outcome.items() if key not in SCORE_KEYS}
        outcome = kept | scores
        write_outcome(outcome_path, outcome)
        outcomes.append(outcome)
        result = (
            f"ADD-S {outcome['pose_add_s_mm']} mm"
            if outcome["pose_note"] is None
            else outcome["pose_note"]
        )
        print(f"{folder.name}: pose_ok={outcome['pose_ok']}, {result}")

    print_summary(outcomes, parts)


if __name__ == "__main__":
    main()
