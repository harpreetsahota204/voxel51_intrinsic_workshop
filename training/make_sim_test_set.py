# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "mcap==1.7.0",
#   "mcap-ros2-support==0.7.0",
#   "numpy==2.5.5",
#   "pillow==12.1.0",
#   "scipy==1.18.1",
#   "trimesh==5.2.5",
# ]
# ///
"""Builds the held-out test set: the robot's own camera images, labeled from simulator truth.

Run it on recorded cycles (`recorder/record_cycle.sh`), for one part:

    uv run make_sim_test_set.py RECORDINGS/episodes --perception RECORDINGS/perception \\
        --part-dir ../synthetic_data/parts/<name> --out test_sets/<name>

Every model is scored on these images, so none of them may ever go into a
training set. For each finished cycle it takes the image the pose estimator
used and labels the part in it with a box and a mask, worked out from where
the simulator really had the camera and the part, not from any model:

1. The image. Each cycle's `outcome.json` lists the pose estimator's debug
   dumps, one per estimate. A failed estimate is retried, and each retry
   writes its own dump, so the last one is the estimate the cycle went on
   with (or gave up on). Its `detection_view_rgb.png` is the test image.
2. The camera. The dump's `summary.json` has the lens (`camera_matrix`) and
   the camera's pose when the request was made (`world_t_camera`, from the
   robot's belief). The camera rides on the robot's wrist, and the recording's
   `/sim/tf` holds the simulator's own pose for it (`sim/orbbec_camera/rgb`,
   under `root`). The labels use the simulator's pose; the belief is only a
   check, and the two should agree to well under a millimetre.
3. The moment. A dump folder is named by the UTC second of its request. The
   camera sits still at its viewing pose from before the photo until after
   that second, so the poses are read at the request time. `camera_check_mm`
   says how far the camera was from the dump's pose then, and
   `part_motion_mm` how far the part moved while the camera sat there (both
   should be about 0; such images are flagged, not dropped).
4. The labels. The part's pose in the camera frame is the inverse of the
   camera's pose times the part's, both from `/sim/tf`. Its mesh
   (`part.ply`, metres) is drawn at that pose with the dump's lens into a
   per-pixel depth. Pixels where the camera's own depth image saw something
   more than OCCLUSION_M closer than the part are hidden, by the gripper or
   anything else, and are left out of the mask. The box is the visible
   mask's box, as in the synthetic renders (`bbox_visib`). Where the part
   shows, the depth image should equal the drawn depth; `depth_match_mm` is
   the median difference, a check on the whole alignment.

Outputs, in `--out`:

- `images/<episode>.png`: the test images, as the robot's camera took them
- `annotations.json`: COCO instance segmentation, in the same layout as the
  renderer's `coco_annotations.json` (uncompressed RLE masks, one category)
- `zero_shot_predictions.json`: the same images with the zero-shot model's
  own boxes, masks and scores from each dump, as COCO annotations with a
  `score`; load them as the `zero_shot` predictions next to a fine-tuned
  model's
- `metadata.json`: per image, the cycle's outcome (status, `pose_ok`,
  ADD-S), the checks above, and the IoU of the zero-shot model's top mask
  with the true mask
- `contact_sheet.png`: a crop around the part in every image, the true mask
  outlined in green and the zero-shot top box in red, to check by eye

Rerunning rebuilds the whole set from every finished episode, replacing the
files above; record more cycles and run it again to grow the set. Episodes
still being recorded, or of another part, are skipped, and so are cycles
without a dump (the debug dump was off); the summary lists them.
"""

import argparse
import json
import shutil
import sys
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import trimesh
from mcap.reader import make_reader
from mcap_ros2.decoder import DecoderFactory
from PIL import Image, ImageDraw

# The recorder's scorer already finds the finished episodes and reads `/tf`
# transforms; reuse it so both agree on which episodes count and on the frames.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "recorder"))
from score_episodes import ROOT, SIM_PART_FRAME, find_episodes, to_matrix

# The workcell camera's colour frame in the simulator's truth. Its axes are
# the ones `world_t_camera` in the dump uses with `camera_matrix`.
SIM_CAMERA_FRAME = "sim/orbbec_camera/rgb"

# The pose estimator names each dump folder by the UTC second of its request.
DUMP_NAME_FORMAT = "%Y%m%d-%H%M%S"

# A measured depth this much closer than the drawn part means something hides
# it. The sim's depth matches the drawn part to well under a millimetre; this
# leaves room for a noisier depth camera and stays below a part's size.
OCCLUSION_M = 0.01

# The camera counts as at the dump's pose within these, and the part as
# still if it moved less than PART_STILL_M; otherwise the image is flagged in
# metadata.json (`pose_checks_ok`).
CAMERA_MATCH_M = 0.001
CAMERA_MATCH_DEG = 0.1
PART_STILL_M = 0.001

# COCO category id for the part, the same as in the renderer's COCO file.
CATEGORY_ID = 1

# Contact sheet: a square crop around the part per tile, this many per row.
TILE_PX = 240
TILES_PER_ROW = 6

OUTPUT_FILES = (
    "annotations.json",
    "zero_shot_predictions.json",
    "metadata.json",
    "contact_sheet.png",
)


def rotation_deg(a: np.ndarray, b: np.ndarray) -> float:
    """Returns the angle between two poses' rotations, in degrees.

    Args:
        a: 4x4 pose
        b: 4x4 pose

    Returns:
        the angle of the rotation taking one to the other
    """
    relative = a[:3, :3].T @ b[:3, :3]
    return float(np.degrees(np.arccos(np.clip((np.trace(relative) - 1) / 2, -1, 1))))


def frame_in_root(
    edges: dict[str, tuple[str, np.ndarray]], frame: str
) -> np.ndarray | None:
    """Chains transforms from `root` down to a frame.

    Args:
        edges: per child frame, its parent and the 4x4 parent-from-child transform
        frame: the frame to find

    Returns:
        the 4x4 pose of the frame in `root`, or None if the chain is incomplete
    """
    pose = np.eye(4)
    while frame != ROOT:
        if frame not in edges:
            return None
        frame, parent_from_child = edges[frame]
        pose = parent_from_child @ pose
    return pose


def read_sim_poses(mcap_path: Path) -> list[tuple[float, np.ndarray, np.ndarray]]:
    """Reads the simulator's camera and part poses over the recording.

    Args:
        mcap_path: the episode's recording

    Returns:
        (UTC seconds, camera pose, part pose) per `/sim/tf` message once both
        poses are known, both 4x4 in `root`, metres
    """
    edges: dict[str, tuple[str, np.ndarray]] = {}
    samples = []
    with mcap_path.open("rb") as stream:
        reader = make_reader(stream, decoder_factories=[DecoderFactory()])
        for _, _, message, decoded in reader.iter_decoded_messages(
            topics=["/sim/tf"], log_time_order=True
        ):
            for transform in decoded.transforms:
                edges[transform.child_frame_id] = (
                    transform.header.frame_id,
                    to_matrix(transform.transform),
                )
            camera = frame_in_root(edges, SIM_CAMERA_FRAME)
            part = frame_in_root(edges, SIM_PART_FRAME)
            if camera is not None and part is not None:
                samples.append((message.log_time / 1e9, camera, part))
    return samples


def capture_poses(
    samples: list[tuple[float, np.ndarray, np.ndarray]],
    request_time: float,
    dump_camera: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, dict]:
    """Picks the true camera and part poses for the photo, and checks them.

    Args:
        samples: the output of `read_sim_poses`, in time order
        request_time: the dump's request time, UTC seconds
        dump_camera: the dump's `world_t_camera`, 4x4

    Returns:
        (camera pose, part pose, checks): the poses at the request time, and
        how far the camera was from the dump's pose then and how far the part
        moved while the camera sat at that pose, rounded for metadata.json
    """
    # The folder name drops the fraction of a second: aim at the middle of it.
    target = request_time + 0.5
    index = min(range(len(samples)), key=lambda i: abs(samples[i][0] - target))
    _, camera, part = samples[index]

    # Walk back over the time the camera sat at this pose: the photo was taken then.
    still = [index]
    while still[-1] > 0:
        _, earlier_camera, _ = samples[still[-1] - 1]
        if np.linalg.norm(earlier_camera[:3, 3] - camera[:3, 3]) > CAMERA_MATCH_M:
            break
        still.append(still[-1] - 1)
    part_motion = max(np.linalg.norm(samples[i][2][:3, 3] - part[:3, 3]) for i in still)

    camera_m = float(np.linalg.norm(camera[:3, 3] - dump_camera[:3, 3]))
    camera_deg = rotation_deg(camera, dump_camera)
    checks = {
        "camera_check_mm": round(camera_m * 1000, 3),
        "camera_check_deg": round(camera_deg, 3),
        "camera_still_s": round(samples[index][0] - samples[still[-1]][0], 1),
        "part_motion_mm": round(float(part_motion) * 1000, 3),
        "pose_checks_ok": bool(
            camera_m < CAMERA_MATCH_M
            and camera_deg < CAMERA_MATCH_DEG
            and part_motion < PART_STILL_M
        ),
    }
    return camera, part, checks


def render_depth(
    mesh: trimesh.Trimesh,
    camera_from_part: np.ndarray,
    lens: np.ndarray,
    shape: tuple[int, int],
) -> np.ndarray:
    """Draws the part's mesh into a depth image, the way the camera sees it.

    A small z-buffer rasteriser: a pixel belongs to a triangle when its centre
    is inside it, and keeps the nearest triangle's depth. The part has at most
    10,000 triangles (the grasp planner's limit), so plain numpy is fast enough.

    Args:
        mesh: the part, metres
        camera_from_part: 4x4 pose of the part in the camera frame
        lens: 3x3 camera matrix
        shape: (height, width) of the image

    Returns:
        (height, width) depth along the camera's z, metres; inf off the part
    """
    height, width = shape
    depth = np.full(shape, np.inf)
    points = mesh.vertices @ camera_from_part[:3, :3].T + camera_from_part[:3, 3]
    projected = points @ lens.T
    pixels = projected[:, :2] / projected[:, 2:]
    for face in mesh.faces:
        if (points[face, 2] <= 0).any():
            continue  # behind the camera: never the case for a part on the table
        (x0, y0), (x1, y1), (x2, y2) = pixels[face]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if area == 0:
            continue  # seen edge-on: covers no pixel centre
        # Pixel (i, j) covers [i, i + 1) x [j, j + 1), so its centre is at
        # (i + 0.5, j + 0.5): the convention the sim's images match (checked
        # against the images themselves; whole-pixel centres sit half a pixel off).
        left = max(int(np.ceil(min(x0, x1, x2) - 0.5)), 0)
        right = min(int(np.floor(max(x0, x1, x2) - 0.5)), width - 1)
        top = max(int(np.ceil(min(y0, y1, y2) - 0.5)), 0)
        bottom = min(int(np.floor(max(y0, y1, y2) - 0.5)), height - 1)
        if left > right or top > bottom:
            continue
        xs, ys = np.meshgrid(
            np.arange(left, right + 1) + 0.5, np.arange(top, bottom + 1) + 0.5
        )
        # Barycentric weights of each pixel centre; all >= 0 means inside.
        w0 = ((x1 - xs) * (y2 - ys) - (x2 - xs) * (y1 - ys)) / area
        w1 = ((x2 - xs) * (y0 - ys) - (x0 - xs) * (y2 - ys)) / area
        w2 = 1 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue
        # Depth is linear in 1/z across a projected triangle.
        z = 1 / (
            w0 / points[face[0], 2] + w1 / points[face[1], 2] + w2 / points[face[2], 2]
        )
        region = depth[top : bottom + 1, left : right + 1]
        nearer = inside & (z < region)
        region[nearer] = z[nearer]
    return depth


def mask_to_rle(mask: np.ndarray) -> dict:
    """Encodes a mask as COCO uncompressed RLE, as BOP's COCO export does.

    Args:
        mask: (height, width) bool

    Returns:
        `{"counts": [...], "size": [height, width]}`, runs in column-major
        order starting with a run of zeros
    """
    flat = mask.ravel(order="F").astype(np.int8)
    changes = np.flatnonzero(np.diff(flat)) + 1
    bounds = np.concatenate([[0], changes, [flat.size]])
    counts = np.diff(bounds).tolist()
    if flat[0]:
        counts = [0, *counts]
    return {"counts": counts, "size": list(mask.shape)}


def mask_box(mask: np.ndarray) -> list[int]:
    """Returns a mask's box as COCO `[x, y, width, height]`, in whole pixels.

    Args:
        mask: (height, width) bool with at least one pixel set

    Returns:
        the box around the set pixels, as BOP's `bbox_visib`
    """
    ys, xs = np.nonzero(mask)
    return [
        int(xs.min()),
        int(ys.min()),
        int(xs.max() - xs.min() + 1),
        int(ys.max() - ys.min() + 1),
    ]


def iou(a: np.ndarray, b: np.ndarray) -> float:
    """Returns the intersection over union of two masks.

    Args:
        a: bool mask
        b: bool mask of the same shape

    Returns:
        IoU from 0 to 1; 0 when both are empty
    """
    union = np.logical_or(a, b).sum()
    return float(np.logical_and(a, b).sum() / union) if union else 0.0


def zero_shot_annotations(
    dump: Path, summary: dict
) -> list[tuple[dict, np.ndarray | None]]:
    """Reads the zero-shot model's proposals from a dump.

    Args:
        dump: the dump folder
        summary: its `summary.json`

    Returns:
        per proposal, highest score first: a COCO annotation without ids
        (box, score, mask if the dump has it) and its mask, or None
    """
    # The dump names the zero-shot model's proposals after the model.
    proposals = summary.get("sam3") or {}
    found = []
    for i, ((x0, y0, x1, y1), score) in enumerate(
        zip(proposals.get("boxes_xyxy", []), proposals.get("scores", []), strict=True)
    ):
        annotation = {
            "category_id": CATEGORY_ID,
            "bbox": [x0, y0, x1 - x0, y1 - y0],
            "score": score,
            "iscrowd": 0,
        }
        mask_path = dump / f"sam3_mask_{i}.png"
        mask = np.array(Image.open(mask_path)) > 0 if mask_path.is_file() else None
        if mask is not None:
            annotation["segmentation"] = mask_to_rle(mask)
            annotation["area"] = int(mask.sum())
        found.append((annotation, mask))
    return sorted(found, key=lambda item: -item[0]["score"])


def build_image(
    folder: Path, outcome: dict, dump: Path, mesh: trimesh.Trimesh
) -> tuple[dict, dict | None, list[dict], dict, Image.Image]:
    """Labels one episode's test image.

    Args:
        folder: the episode folder
        outcome: its `outcome.json`
        dump: the perception dump the image comes from
        mesh: the part, metres

    Returns:
        (image entry, true annotation or None if the part isn't visible,
        zero-shot annotations, metadata, contact sheet tile); annotations
        and image entry without ids
    """
    summary = json.loads((dump / "summary.json").read_text())
    sensor = summary["sensors"][summary["detection_sensor"]]
    lens = np.array(summary["camera_matrix"])
    dump_camera = np.array(sensor["world_t_camera"]["matrix_4x4"])
    image = Image.open(dump / "detection_view_rgb.png").convert("RGB")
    shape = (image.height, image.width)

    request = datetime.strptime(dump.name, DUMP_NAME_FORMAT).replace(tzinfo=UTC)
    samples = read_sim_poses(folder / f"{folder.name}.mcap")
    if not samples:
        raise ValueError("no simulator pose for the camera and part in the recording")
    camera, part, checks = capture_poses(samples, request.timestamp(), dump_camera)
    camera_from_part = np.linalg.inv(camera) @ part

    depth = render_depth(mesh, camera_from_part, lens, shape)
    whole = np.isfinite(depth)
    measured = np.load(dump / "depth_metric.npy")
    hidden = whole & np.isfinite(measured) & (measured < depth - OCCLUSION_M)
    visible = whole & ~hidden
    # Where the part shows, the camera's depth should equal the drawn depth:
    # a check on the whole alignment (poses, lens, pixel convention).
    seen = visible & np.isfinite(measured)
    depth_match = (
        float(np.median(np.abs(measured[seen] - depth[seen]))) if seen.any() else None
    )

    file_name = f"images/{folder.name}.png"
    entry = {"file_name": file_name, "width": image.width, "height": image.height}
    truth = None
    if visible.any():
        truth = {
            "category_id": CATEGORY_ID,
            "iscrowd": 0,
            "area": int(visible.sum()),
            "bbox": mask_box(visible),
            "segmentation": mask_to_rle(visible),
            "width": image.width,
            "height": image.height,
            "ignore": False,
        }

    predictions = zero_shot_annotations(dump, summary)
    top_annotation, top_mask = predictions[0] if predictions else (None, None)
    metadata = {
        "episode": outcome["episode"],
        "part": outcome["part"],
        "status": outcome["status"],
        "success": outcome["success"],
        "error": outcome.get("error"),
        "pose_ok": outcome.get("pose_ok"),
        "pose_add_s_mm": outcome.get("pose_add_s_mm"),
        "success_ran_and_seen": outcome.get("success_ran_and_seen"),
        "perception_dump": dump.name,
        "dumps_in_cycle": len(outcome["perception_dumps"]),
        "visib_fract": round(float(visible.sum() / whole.sum()), 3)
        if whole.any()
        else 0.0,
        "hidden_px": int(hidden.sum()),
        "depth_match_mm": round(depth_match * 1000, 3)
        if depth_match is not None
        else None,
        "camera_from_part": np.round(camera_from_part, 6).tolist(),
        **checks,
        "zero_shot_num_proposals": len(predictions),
        "zero_shot_top_score": top_annotation["score"] if top_annotation else None,
        "zero_shot_top_mask_iou": (
            round(iou(top_mask, visible), 3) if top_mask is not None else None
        ),
    }
    tile = draw_tile(image, visible, top_annotation, metadata)
    return entry, truth, [annotation for annotation, _ in predictions], metadata, tile


def draw_tile(
    image: Image.Image, visible: np.ndarray, top: dict | None, metadata: dict
) -> Image.Image:
    """Crops the image around the part and draws the labels on it.

    Args:
        image: the test image
        visible: the true visible mask
        top: the zero-shot model's top annotation, or None
        metadata: the image's metadata, for the caption

    Returns:
        a TILE_PX square tile
    """
    tile = image.copy()
    draw = ImageDraw.Draw(tile)
    # The mask's outline: set pixels with an unset neighbour.
    inner = visible.copy()
    inner[1:-1, 1:-1] = (
        visible[1:-1, 1:-1]
        & visible[:-2, 1:-1]
        & visible[2:, 1:-1]
        & visible[1:-1, :-2]
        & visible[1:-1, 2:]
    )
    ys, xs = np.nonzero(visible & ~inner)
    draw.point(list(zip(xs.tolist(), ys.tolist(), strict=True)), fill=(0, 255, 0))
    if top:
        x, y, w, h = top["bbox"]
        draw.rectangle([x, y, x + w, y + h], outline=(255, 0, 0), width=2)

    if visible.any():
        x, y, w, h = mask_box(visible)
        cx, cy = x + w // 2, y + h // 2
    else:
        cx, cy = image.width // 2, image.height // 2
    half = TILE_PX // 2
    left = min(max(cx - half, 0), image.width - TILE_PX)
    top_edge = min(max(cy - half, 0), image.height - TILE_PX)
    tile = tile.crop((left, top_edge, left + TILE_PX, top_edge + TILE_PX))
    score = metadata["zero_shot_top_mask_iou"]
    caption = f"{metadata['episode']} IoU {score if score is not None else '-'}"
    ImageDraw.Draw(tile).text((4, 4), caption, fill=(255, 255, 0))
    return tile


def write_contact_sheet(tiles: list[Image.Image], path: Path) -> None:
    """Tiles the per-image crops into one picture.

    Args:
        tiles: one TILE_PX square per image
        path: where to write the PNG
    """
    rows = (len(tiles) + TILES_PER_ROW - 1) // TILES_PER_ROW
    sheet = Image.new("RGB", (TILES_PER_ROW * TILE_PX, max(rows, 1) * TILE_PX))
    for i, tile in enumerate(tiles):
        sheet.paste(
            tile, ((i % TILES_PER_ROW) * TILE_PX, (i // TILES_PER_ROW) * TILE_PX)
        )
    sheet.save(path)


def coco_file(
    description: str, part: str, images: list[dict], annotations: list[dict]
) -> dict:
    """Assembles a COCO file with one category, the part.

    Args:
        description: what the file holds
        part: the part's name, the category name
        images: COCO image entries, with ids
        annotations: COCO annotations, with ids

    Returns:
        the COCO dict
    """
    return {
        "info": {"description": description},
        "categories": [{"id": CATEGORY_ID, "name": part}],
        "images": images,
        "annotations": annotations,
    }


def main() -> None:
    """Builds the test set from every finished episode and prints a summary."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "episodes_dir", type=Path, help="the folder holding one folder per episode"
    )
    parser.add_argument(
        "--perception",
        type=Path,
        required=True,
        help="the folder holding the pose estimator's dump folders",
    )
    parser.add_argument(
        "--part-dir",
        type=Path,
        required=True,
        help="the part's folder from check_part.py",
    )
    parser.add_argument("--out", type=Path, required=True, help="the test set's folder")
    args = parser.parse_args()

    part = args.part_dir.resolve().name
    mesh = trimesh.load(args.part_dir / "part.ply", force="mesh")

    # Rebuild from scratch: drop what an earlier run wrote, nothing else.
    (args.out / "images").mkdir(parents=True, exist_ok=True)
    for old in [
        *(args.out / "images").glob("*.png"),
        *(args.out / n for n in OUTPUT_FILES),
    ]:
        old.unlink(missing_ok=True)

    images, truths, predictions, metadata, tiles = [], [], [], {}, []
    skipped: list[str] = []
    for folder in find_episodes(args.episodes_dir):
        outcome = json.loads((folder / "outcome.json").read_text())
        if outcome.get("part") != part:
            skipped.append(f"{folder.name}: part {outcome.get('part')!r}, not {part!r}")
            continue
        if not outcome["perception_dumps"]:
            skipped.append(f"{folder.name}: no perception dump")
            continue
        # The recorded path is from the machine that ran the cycle; find it by name here.
        dump = args.perception / Path(outcome["perception_dumps"][-1]).name
        if not (dump / "summary.json").is_file():
            skipped.append(f"{folder.name}: dump {dump.name} not in {args.perception}")
            continue
        try:
            entry, truth, zero_shot, meta, tile = build_image(
                folder, outcome, dump, mesh
            )
        except ValueError as error:
            skipped.append(f"{folder.name}: {error}")
            continue

        image_id = len(images)
        images.append({"id": image_id, **entry})
        shutil.copyfile(dump / "detection_view_rgb.png", args.out / entry["file_name"])
        if truth:
            truths.append({"id": len(truths), "image_id": image_id, **truth})
        for annotation in zero_shot:
            predictions.append(
                {"id": len(predictions), "image_id": image_id, **annotation}
            )
        metadata[entry["file_name"]] = {"image_id": image_id, **meta}
        tiles.append(tile)
        print(
            f"{folder.name}: {meta['status']}, visible {meta['visib_fract']}, "
            f"zero-shot top mask IoU {meta['zero_shot_top_mask_iou']}"
            + ("" if meta["pose_checks_ok"] else "  (pose checks failed)")
        )

    (args.out / "annotations.json").write_text(
        json.dumps(coco_file(f"Held-out sim test set for {part}", part, images, truths))
    )
    (args.out / "zero_shot_predictions.json").write_text(
        json.dumps(
            coco_file(
                f"Zero-shot model predictions on the {part} sim test set",
                part,
                images,
                predictions,
            )
        )
    )
    (args.out / "metadata.json").write_text(json.dumps(metadata, indent=2) + "\n")
    write_contact_sheet(tiles, args.out / "contact_sheet.png")

    ious = [m["zero_shot_top_mask_iou"] for m in metadata.values()]
    scored = [value for value in ious if value is not None]
    print(f"\n{len(images)} images, {len(truths)} with the part visible, in {args.out}")
    if scored:
        print(
            f"zero-shot top mask IoU: median {np.median(scored):.3f}, min {min(scored):.3f} "
            f"({len(scored)} images; {len(ious) - len(scored)} with no zero-shot mask)"
        )
    flagged = [m["episode"] for m in metadata.values() if not m["pose_checks_ok"]]
    if flagged:
        print(f"pose checks failed (see metadata.json): {', '.join(flagged)}")
    if skipped:
        print(f"skipped {len(skipped)}:")
        for line in skipped:
            print(f"  {line}")


if __name__ == "__main__":
    main()
