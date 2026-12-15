# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "numpy==2.5.5",
#   "pillow==12.1.0",
#   "trimesh==5.2.5",
# ]
# ///
"""Tiles rendered images into one picture, with their labels drawn on.

A quick visual check of a render run from render_part.py:

    uv run contact_sheet.py renders/<name>

On each image it draws two labels, so a wrong label shows at a glance:

- green box: the visible box (`bbox_visib`), what the detector trains on
- red dots: the part's mesh corners, projected with the image's 6D pose
  label and lens. They should sit on the part's outline and corners.

The caption is the image id and how much of the part is visible.
"""

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import trimesh
from PIL import Image, ImageDraw

# Half of 1280x800: small enough to tile, large enough to see the part.
TILE_W, TILE_H = 640, 400
MAX_DOTS = 400  # projected mesh vertices per tile; more only hide the part


def project(points_mm: np.ndarray, gt: dict, camera: dict) -> np.ndarray:
    """Projects model points into the image with a BOP pose and lens.

    Args:
        points_mm: (N, 3) points in the model's frame, in mm
        gt: a `scene_gt.json` entry, with `cam_R_m2c` and `cam_t_m2c` (mm)
        camera: a `scene_camera.json` entry, with `cam_K`

    Returns:
        (N, 2) pixel coordinates
    """
    rotation = np.array(gt["cam_R_m2c"]).reshape(3, 3)
    in_camera = points_mm @ rotation.T + np.array(gt["cam_t_m2c"])
    pixels = in_camera @ np.array(camera["cam_K"]).reshape(3, 3).T
    return pixels[:, :2] / pixels[:, 2:]


def draw_tile(
    image_path: Path,
    gt: dict,
    info: dict,
    camera: dict,
    points_mm: np.ndarray,
    label: str,
) -> Image.Image:
    """Draws one image's labels on it and shrinks it to a tile.

    Args:
        image_path: the RGB image
        gt: the part's `scene_gt.json` entry
        info: the part's `scene_gt_info.json` entry
        camera: the image's `scene_camera.json` entry
        points_mm: mesh vertices to project, in mm
        label: caption text

    Returns:
        the tile
    """
    image = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(image)
    for x, y in project(points_mm, gt, camera):
        draw.point((x, y), fill=(255, 40, 40))
    x, y, w, h = info["bbox_visib"]
    draw.rectangle((x, y, x + w, y + h), outline=(40, 255, 40), width=2)
    tile = image.resize((TILE_W, TILE_H))
    ImageDraw.Draw(tile).text((6, 4), label, fill=(255, 255, 0))
    return tile


def main() -> int:
    """Builds the contact sheet.

    Returns:
        the process exit code: 0 on success, 2 if the folder has no renders
    """
    parser = argparse.ArgumentParser(
        description="Tile renders with their labels drawn on."
    )
    parser.add_argument("renders", type=Path, help="output folder of render_part.py")
    parser.add_argument(
        "--count",
        type=int,
        default=24,
        help="images to show, spread over the run (default: 24)",
    )
    parser.add_argument(
        "--cols", type=int, default=6, help="tiles per row (default: 6)"
    )
    parser.add_argument(
        "--out", type=Path, help="PNG to write (default: <renders>/contact_sheet.png)"
    )
    args = parser.parse_args()

    entries = []  # (chunk folder, image id) for every image in the run
    for chunk in sorted(
        p for p in (args.renders / "train_pbr").glob("*") if p.is_dir()
    ):
        entries += [
            (chunk, im) for im in json.loads((chunk / "scene_gt.json").read_text())
        ]
    if not entries:
        print(f"No renders in {args.renders}/train_pbr.")
        return 2
    mesh = trimesh.load(next((args.renders / "models").glob("*.ply")), force="mesh")
    rng = np.random.default_rng(0)  # the same dots on every run
    points_mm = mesh.vertices[rng.permutation(len(mesh.vertices))[:MAX_DOTS]]

    # Spread the picks over the whole run, not just the first scenes.
    indices = np.linspace(0, len(entries) - 1, min(args.count, len(entries)))
    picks = [entries[i] for i in indices.astype(int)]
    rows = -(-len(picks) // args.cols)
    sheet = Image.new("RGB", (args.cols * TILE_W, rows * TILE_H))
    cache: dict[Path, dict] = {}
    for i, (chunk, im) in enumerate(picks):
        if chunk not in cache:
            cache[chunk] = {
                name: json.loads((chunk / f"{name}.json").read_text())
                for name in ("scene_gt", "scene_gt_info", "scene_camera")
            }
        labels = cache[chunk]
        info = labels["scene_gt_info"][im][0]
        tile = draw_tile(
            chunk / "rgb" / f"{int(im):06d}.jpg",
            labels["scene_gt"][im][0],
            info,
            labels["scene_camera"][im],
            points_mm,
            f"{chunk.name}/{int(im):06d}  visible {info['visib_fract']:.0%}",
        )
        sheet.paste(tile, ((i % args.cols) * TILE_W, (i // args.cols) * TILE_H))
    out = args.out or args.renders / "contact_sheet.png"
    sheet.save(out)
    print(f"{len(picks)} of {len(entries)} images -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
