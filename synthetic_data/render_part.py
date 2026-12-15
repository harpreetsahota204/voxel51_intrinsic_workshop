import blenderproc as bproc  # noqa: I001 (must be the first import: `blenderproc run` rejects code above it)

# Renders labeled training images of a checked part with BlenderProc.
#
# (This header is a comment, not a docstring: BlenderProc refuses scripts
# with anything but comments above the import on line 1.)
#
#     blenderproc run render_part.py parts/<name> --out renders/<name> --num-images 1000
#
# Reads the part's mesh and resting poses from the folder check_part.py wrote,
# then for each scene: puts the part on a table (plain dark grey like a
# workcell's, or textured) in one of its resting poses, drops random clutter
# around it with physics, randomizes the part's material, the lights and the
# camera, and renders a few views. The camera copies the OMTS wrist camera
# (1280x800, ~94 degrees wide, 50 to 70 cm away, looking down 30 to 45 degrees
# from vertical), jittered.
#
# Writes a BOP dataset (RGB, depth, masks, 6D poses, visibility, boxes) plus
# one COCO file whose boxes are the visible box, and image_settings.json: the
# random choices behind each image (lights, clutter, materials, camera), so a
# dataset tool such as Voxel51 can filter on them. Views where less than
# --min-visib of the part is visible are dropped and replaced, so the output
# always has --num-images images. The same --seed gives the same scenes.

import argparse
import json
import random
import shutil
import sys
import time
from pathlib import Path

import bpy
import numpy as np

# The OMTS wrist camera (Orbbec Gemini), from the sim's DescribeCamera.
IMAGE_W, IMAGE_H = 1280, 800
FX, FY, CX, CY = 597.0, 593.0, 640.0, 400.0
# Real lenses and mounts differ from the spec; +-10% focal length covers a
# different unit or a slightly different camera without changing the scale
# much (the part's size in pixels is what a detector learns most).
FOCAL_JITTER = 0.10

# Camera placement, from the robot's pick view in the sim (the part is 55 to
# 65 cm away; the camera's axis is 38.5 degrees off vertical). Distance is
# widened by a few cm; tilt is centred on the sim's axis, +-7.5 degrees. At
# 35 to 50 degrees, half the images were over 10% wall.
CAM_DISTANCE_M = (0.50, 0.70)
CAM_TILT_DEG = (30.0, 45.0)
# The camera aims at a point up to this far from the part, so the part isn't
# always in the image centre (in the sim it sits ~15 degrees off the axis).
AIM_OFFSET_M = 0.15

# Views of one scene share its materials and clutter: more views per scene
# render faster (fewer scene rebuilds), fewer give more variety.
VIEWS_PER_SCENE = 5
# Cycles samples per pixel: about 2 s per image on an RTX laptop GPU, with
# little noise left after denoising.
SAMPLES = 64
# Each worker opens a GPU context to compute masks; two keep GPU memory low.
BOP_WORKERS = 2

# The room: a table top with four walls, like the panels of a workcell. The
# wide lens sees above the horizon when tilted, so without walls it would
# see the table's edge and empty space.
ROOM_HALF_M = 1.5
WALL_HEIGHT_M = 2.0
# Half the non-sim tables are plain near-black to mid grey, like a workcell's
# table top (the sim's is near-black); the other half get a texture, so the
# model can't learn "dark grey means table".
TABLE_PLAIN_PROBABILITY = 0.5
# Linear base colour, log-uniform so darker tables are more common: 0.003 is
# near-black, 0.15 mid grey (about 108 of 255 on screen).
TABLE_GREY = (0.003, 0.15)
TABLE_TINT = 0.1  # at most this share of a random colour mixed into the grey
TABLE_ROUGHNESS = (0.3, 0.8)  # satin to matte
# One texture image per metre: about the scale of real planks and sheets.
TEXTURE_TILE_M = 1.0
PART_RANGE_M = 0.2  # the part lands anywhere in this square around the room centre

MAX_CLUTTER = 10
# Clutter is sized relative to the part, so a 10 mm part and a 60 mm part get
# the same mix of smaller and larger neighbours.
CLUTTER_SCALE = (0.4, 2.0)
CLUTTER_RANGE_M = 0.3  # clutter drops within this distance of the part
PRIMITIVES = ["CUBE", "CYLINDER", "CONE", "SPHERE"]

MAX_LIGHTS = 4
# Light brightness as watts at 1 m, log-uniform, so dim and bright scenes
# are equally common. The low end is close to unlit.
LIGHT_POWER_W = (3.0, 300.0)
COLOUR_TEMP_K = (2700.0, 7500.0)  # warm tungsten to cool overcast daylight
GLARE_PROBABILITY = 0.2  # a light placed to bounce off the table into the lens

# Some scenes copy the OMTS sim's look: near-black table, light grey part,
# two shadowless lights, flat grey ambient, no clutter. The model is tested
# in the sim, so it must have seen it.
SIM_LOOK_PROBABILITY = 0.15
SIM_LIGHTS = [  # (direction the light shines, strength), from the sim's world template
    (np.array([-0.5, 0.1, -0.9]), 2.0),
    (np.array([0.1, -0.5, -0.9]), 1.0),
]
# What image_settings.json says about sim-look lights. Sun strength isn't
# comparable to point light power, so the power and colour fields are null.
SIM_LIGHT_SETTINGS = {
    "num_lights": len(SIM_LIGHTS),
    "light_power_w": None,
    "total_light_power_w": None,
    "light_colour_temp_k": None,
    "hard_shadow_lights": 0,
    "glare_light": False,
}

# The part's material. The CAD file has no colour, so randomize it between
# everything we've seen (light grey sim part, dark metal IPD parts) plus a
# margin. Roughness stays above mirror-like: leave out chrome unless the real
# part is chrome.
PART_GREY = (0.03, 0.85)
PART_ROUGHNESS = (0.2, 0.8)
# Some parts get a muted colour, since a printed part's colour is unknown.
PART_COLOUR_PROBABILITY = 0.25
PART_SATURATION = (0.1, 0.4)

# Below this share visible (hidden by clutter or cut off by the image edge),
# the label says "part here" over pixels that barely show it. Such views are
# dropped. 0.1 is BOP's own cut-off for its COCO export: it keeps mostly-hidden
# hard cases in the pool, and `visib_fract` in image_settings.json lets
# whoever curates the pool decide which to throw out.
MIN_VISIB = 0.1

PART_OBJ_ID = 1  # BOP object id of the part; clutter is not labeled


def parse_args() -> argparse.Namespace:
    """Parses the arguments BlenderProc passes through after the script name.

    Returns:
        the parsed arguments
    """
    parser = argparse.ArgumentParser(
        description="Render labeled training images of a part checked by check_part.py."
    )
    parser.add_argument(
        "part",
        type=Path,
        help="part folder from check_part.py, e.g. parts/ipd_obj_000004",
    )
    parser.add_argument(
        "--out", type=Path, required=True, help="output folder; must not exist yet"
    )
    parser.add_argument(
        "--num-images", type=int, default=100, help="images to keep (default: 100)"
    )
    parser.add_argument("--seed", type=int, default=0, help="random seed (default: 0)")
    parser.add_argument(
        "--textures",
        type=Path,
        default=Path("downloads/textures"),
        help="ambientCG textures from download_textures.sh (default: downloads/textures)",
    )
    parser.add_argument(
        "--clutter",
        type=Path,
        help="optional folder of mesh files (PLY, OBJ, STL) to use as clutter next to the primitives; any units",
    )
    parser.add_argument(
        "--min-visib",
        type=float,
        default=MIN_VISIB,
        help=f"drop views where less than this share of the part is visible; mostly-hidden views above it stay in the pool to curate (default: {MIN_VISIB})",
    )
    args = parser.parse_args()
    if (
        not (args.part / "part.ply").is_file()
        or not (args.part / "report.json").is_file()
    ):
        parser.error(
            f"{args.part} has no part.ply and report.json: run check_part.py first"
        )
    if args.out.exists() and any(args.out.iterdir()):
        parser.error(
            f"{args.out} already has files: pick a new folder so runs don't mix"
        )
    if not args.textures.is_dir():
        parser.error(
            f"no textures in {args.textures}: run ./download_textures.sh first"
        )
    if args.clutter and not args.clutter.is_dir():
        parser.error(f"no such folder: {args.clutter}")
    return args


def log_uniform(low: float, high: float) -> float:
    """Samples so that each factor of 2 in [low, high] is equally likely.

    Args:
        low: smallest value, > 0
        high: largest value

    Returns:
        the sample
    """
    return float(np.exp(np.random.uniform(np.log(low), np.log(high))))


def kelvin_to_rgb(kelvin: float) -> list[float]:
    """Approximates the linear RGB colour of a black body, brightest channel 1.

    Uses Tanner Helland's fit to the blackbody curve (sRGB), then converts to
    the linear RGB Blender works in.

    Args:
        kelvin: colour temperature, 1000 to 40000

    Returns:
        [r, g, b], each in [0, 1]
    """
    t = kelvin / 100.0
    r = 255.0 if t <= 66 else 329.7 * (t - 60) ** -0.1332
    g = 99.47 * np.log(t) - 161.12 if t <= 66 else 288.12 * (t - 60) ** -0.0755
    b = 255.0 if t >= 66 else (0.0 if t <= 19 else 138.52 * np.log(t - 10) - 305.04)
    srgb = np.clip(np.array([r, g, b]) / 255.0, 0.0, 1.0)
    linear = srgb**2.2
    return (linear / linear.max()).tolist()


def load_part(part_dir: Path) -> bproc.types.MeshObject:
    """Loads the part mesh check_part.py wrote, already in metres.

    Args:
        part_dir: the part's folder

    Returns:
        the part, labeled as BOP object `PART_OBJ_ID`, with its own material
    """
    part = bproc.loader.load_obj(str(part_dir / "part.ply"))[0]
    part.set_cp("category_id", PART_OBJ_ID)
    # Smooth shading would round off the edges a machined part has.
    part.set_shading_mode("FLAT")
    part.new_material("part")
    # Passive: physics never moves the part, it only stops clutter falling through.
    part.enable_rigidbody(False, collision_shape="MESH")
    return part


def make_panel(
    width: float, height: float, location: list[float], rotation: list[float]
) -> bproc.types.MeshObject:
    """Creates a flat rectangle whose texture repeats every `TEXTURE_TILE_M`.

    Args:
        width: size along the plane's x axis, in metres
        height: size along the plane's y axis, in metres
        location: centre in world coordinates
        rotation: XYZ Euler angles in radians

    Returns:
        the rectangle, with the transform baked into its mesh
    """
    panel = bproc.object.create_primitive("PLANE")
    panel.set_scale([width / 2, height / 2, 1])  # the plane primitive is 2 m wide
    panel.set_rotation_euler(rotation)
    panel.set_location(location)
    panel.persist_transformation_into_mesh()
    # The plane's UVs span 0..1 once; scale them so the texture keeps its size.
    for loop in panel.get_mesh().uv_layers.active.data:
        loop.uv = (
            loop.uv[0] * width / TEXTURE_TILE_M,
            loop.uv[1] * height / TEXTURE_TILE_M,
        )
    return panel


def make_room() -> tuple[bproc.types.MeshObject, list[bproc.types.MeshObject]]:
    """Creates the table top at z = 0 and four walls around it.

    Returns:
        the table, and the walls
    """
    size = 2 * ROOM_HALF_M
    table = make_panel(size, size, [0, 0, 0], [0, 0, 0])
    # A thin box collider: a plane has no thickness for the physics engine.
    table.enable_rigidbody(False, collision_shape="BOX", friction=100.0)
    walls = []
    for yaw in np.arange(4) * np.pi / 2:
        # Stand the plane up (90 degrees about x), turn it, push it out to the edge.
        location = [
            -np.sin(yaw) * ROOM_HALF_M,
            np.cos(yaw) * ROOM_HALF_M,
            WALL_HEIGHT_M / 2,
        ]
        walls.append(make_panel(size, WALL_HEIGHT_M, location, [np.pi / 2, 0, yaw]))
    return table, walls


def load_clutter_meshes(
    folder: Path | None, skip_stem: str
) -> list[bproc.types.MeshObject]:
    """Loads optional clutter meshes, hidden, to be copied into scenes.

    Args:
        folder: folder of mesh files, or None for primitives only
        skip_stem: file name (without extension) of the part's own source
            mesh, skipped so the part never appears unlabeled as clutter

    Returns:
        one hidden template object per mesh file
    """
    if folder is None:
        return []
    templates = []
    for path in sorted(folder.iterdir()):
        if (
            path.suffix.lower() not in {".ply", ".obj", ".stl"}
            or path.stem == skip_stem
        ):
            continue
        template = bproc.loader.load_obj(str(path))[0]
        template.hide()
        templates.append(template)
    return templates


def random_material(name: str) -> bproc.types.Material:
    """Creates a plain material with a random colour, roughness and metalness.

    Args:
        name: material name

    Returns:
        the material
    """
    material = bproc.material.create(name)
    material.set_principled_shader_value(
        "Base Color", [*np.random.uniform(0, 1, 3), 1.0]
    )
    material.set_principled_shader_value("Roughness", np.random.uniform(0.1, 0.9))
    material.set_principled_shader_value("Metallic", np.random.uniform(0, 1))
    return material


def base_colour(material: bproc.types.Material) -> list[float]:
    """Reads a material's base colour back, for the settings file.

    Args:
        material: a material with a Principled BSDF

    Returns:
        [r, g, b] in linear terms, rounded to 3 decimals
    """
    rgba = material.get_principled_shader_value("Base Color")
    return [round(float(c), 3) for c in rgba[:3]]


def style_part(part: bproc.types.MeshObject, sim_look: bool) -> dict:
    """Gives the part a random colour, roughness and metalness.

    Args:
        part: the part
        sim_look: use the sim's light grey matte part instead

    Returns:
        the part's settings for `image_settings.json`
    """
    material = part.get_materials()[0]
    if sim_look:
        # The sim's part: RGB 204 grey (0.6 in linear terms), matte, not metal.
        colour, roughness, metallic = [0.6, 0.6, 0.6], 0.5, 0.0
    else:
        grey = np.random.uniform(*PART_GREY)
        colour = [grey] * 3
        if np.random.rand() < PART_COLOUR_PROBABILITY:
            tint = np.random.uniform(0, 1, 3)
            saturation = np.random.uniform(*PART_SATURATION)
            colour = (
                grey * ((1 - saturation) + saturation * tint / tint.max())
            ).tolist()
        roughness = np.random.uniform(*PART_ROUGHNESS)
        metallic = np.random.uniform(0, 1)
    material.set_principled_shader_value("Base Color", [*colour, 1.0])
    material.set_principled_shader_value("Roughness", roughness)
    material.set_principled_shader_value("Metallic", metallic)
    return {
        "part_colour_rgb": [round(float(c), 3) for c in colour],
        # The mean channel: 0 is black, 1 white. Filters "dark parts" with
        # one number, tinted or not.
        "part_brightness": round(float(np.mean(colour)), 3),
        "part_roughness": round(float(roughness), 3),
        "part_metallic": round(float(metallic), 3),
    }


def style_table(
    plain: bproc.types.Material,
    textures: list[bproc.types.Material],
    sim_look: bool,
) -> tuple[bproc.types.Material, dict]:
    """Picks the table's surface: a plain grey or one of the textures.

    Args:
        plain: the plain table material, recoloured here when picked
        textures: the ambientCG textures
        sim_look: use the sim's near-black table instead

    Returns:
        the table's material, and its settings for `image_settings.json`
    """
    if sim_look:
        # The sim's table: RGB 3 (0.001 in linear terms), near-black.
        colour, roughness = [0.001] * 3, 0.5
    elif np.random.rand() < TABLE_PLAIN_PROBABILITY:
        tint = np.random.uniform(0, 1, 3)
        saturation = np.random.uniform(0, TABLE_TINT)
        colour = (
            log_uniform(*TABLE_GREY)
            * ((1 - saturation) + saturation * tint / tint.max())
        ).tolist()
        roughness = np.random.uniform(*TABLE_ROUGHNESS)
    else:
        texture = random.choice(textures)
        # Texture materials carry the ambientCG asset name, e.g. Wood049.
        return texture, {"table_texture": texture.get_name(), "table_colour_rgb": None}
    plain.set_principled_shader_value("Base Color", [*colour, 1.0])
    plain.set_principled_shader_value("Roughness", roughness)
    return plain, {"table_texture": None, "table_colour_rgb": base_colour(plain)}


def place_part(
    part: bproc.types.MeshObject, resting_poses: list[dict]
) -> tuple[np.ndarray, int]:
    """Puts the part on the table in a random resting pose, spot and turn.

    Args:
        part: the part
        resting_poses: check_part.py's report entries, each with "pose" (part
            frame to a frame with the table at z = 0) and "probability"

    Returns:
        the part's centre in world coordinates, in metres, and the resting
        pose's number as check_part.py prints it (1 is the first in the report)
    """
    weights = np.array([p["probability"] for p in resting_poses])
    # The report keeps only poses at least 5% likely, so renormalize.
    chosen = np.random.choice(len(resting_poses), p=weights / weights.sum())
    rest = np.array(resting_poses[chosen]["pose"])
    yaw = np.random.uniform(0, 2 * np.pi)
    turn = np.eye(4)
    turn[:2, :2] = [[np.cos(yaw), -np.sin(yaw)], [np.sin(yaw), np.cos(yaw)]]
    turn[:2, 3] = np.random.uniform(-PART_RANGE_M / 2, PART_RANGE_M / 2, 2)
    part.set_local2world_mat(turn @ rest)
    return part.get_bound_box().mean(axis=0), int(chosen) + 1


def drop_clutter(
    part: bproc.types.MeshObject,
    part_centre: np.ndarray,
    templates: list[bproc.types.MeshObject],
    textures: list[bproc.types.Material],
    count: int,
) -> tuple[list[bproc.types.MeshObject], int]:
    """Drops random objects around the part and lets physics settle them.

    Args:
        part: the part, a passive obstacle
        part_centre: the part's centre in world coordinates
        templates: hidden clutter meshes to copy, besides primitives
        textures: table textures, sometimes reused on clutter
        count: how many objects

    Returns:
        the clutter objects, at rest, and how many of them are copies of
        `templates` (the rest are primitives)
    """
    part_size = float(np.ptp(part.get_bound_box(), axis=0).max())
    clutter = []
    meshes = 0
    for i in range(count):
        # Half the clutter comes from the given meshes, if any: primitives
        # alone would let the model learn "the part is the odd shape out".
        if templates and np.random.rand() < 0.5:
            obj = random.choice(templates).duplicate()
            obj.hide(False)
            meshes += 1
        else:
            obj = bproc.object.create_primitive(random.choice(PRIMITIVES))
            # Smooth the round sides; edges sharper than 30 degrees stay sharp.
            obj.set_shading_mode("AUTO", 30)
        # Scale to a random size relative to the part, then bake the scale
        # into the mesh so physics sees the real size.
        size = float(np.ptp(obj.get_bound_box(local_coords=True), axis=0).max())
        obj.set_scale([part_size * np.random.uniform(*CLUTTER_SCALE) / size] * 3)
        obj.persist_transformation_into_mesh(location=False, rotation=False)
        # Mostly plain colours; some clutter wears a table texture, so the
        # texture isn't a sign of "table".
        obj.replace_materials(
            random.choice(textures)
            if np.random.rand() < 0.3
            else random_material(f"clutter_{i}")
        )
        obj.enable_rigidbody(
            True,
            mass_factor=2000,
            friction=100.0,
            linear_damping=0.99,
            angular_damping=0.99,
        )
        clutter.append(obj)

    def sample_pose(obj: bproc.types.MeshObject) -> None:
        """Puts an object somewhere above the table near the part, turned at random."""
        offset = np.random.uniform(-CLUTTER_RANGE_M, CLUTTER_RANGE_M, 2)
        obj.set_location([*(part_centre[:2] + offset), np.random.uniform(0.05, 0.25)])
        obj.set_rotation_euler(np.random.uniform(0, 2 * np.pi, 3))

    if clutter:
        bproc.object.sample_poses(
            clutter,
            sample_pose_func=sample_pose,
            objects_to_check_collisions=[*clutter, part],
        )
        # Damping is high and the drop short, so 1 to 4 s of simulated time settles everything.
        bproc.object.simulate_physics_and_fix_final_poses(
            min_simulation_time=1, max_simulation_time=4, check_object_interval=1
        )
    return clutter, meshes


def set_lights(lights: list[bproc.types.Light], sim_look: bool) -> None:
    """Sets each light's per-scene properties: type and whether it casts shadows.

    Args:
        lights: the `MAX_LIGHTS` lights
        sim_look: two shadowless sun lights like the sim, the rest off
    """
    for i, light in enumerate(lights):
        light.set_type("SUN" if sim_look else "POINT")
        light.blender_obj.data.use_shadow = not sim_look
        if sim_look and i < len(SIM_LIGHTS):
            direction, strength = SIM_LIGHTS[i]
            light.set_rotation_mat(bproc.camera.rotation_from_forward_vec(direction))
            light.set_energy(strength)
            light.set_color([1.0, 1.0, 1.0])
        elif sim_look:
            light.set_energy(0.0)


def animate_lights(
    lights: list[bproc.types.Light],
    target: np.ndarray,
    cam_location: np.ndarray,
    frame: int,
) -> dict:
    """Randomizes the point lights for one view: how many, where, how bright, what colour.

    Args:
        lights: the `MAX_LIGHTS` lights, set up as point lights
        target: the point the lights face, the part's centre
        cam_location: the camera's location for this view
        frame: the view's frame number

    Returns:
        the view's light settings for `image_settings.json`
    """
    active = np.random.randint(1, MAX_LIGHTS + 1)
    glare = np.random.rand() < GLARE_PROBABILITY
    powers, temperatures, radii = [], [], []
    for i, light in enumerate(lights):
        if i >= active:
            light.set_energy(0.0, frame=frame)
            continue
        if i == 0 and glare:
            # Mirror the camera through the vertical axis over the part, at or
            # above its height: light from there reflects off flat, shiny
            # surfaces near the part straight into the lens.
            location = 2 * target - cam_location
            location[2] = cam_location[2] * np.random.uniform(1.0, 2.0)
        else:
            location = bproc.sampler.shell(
                center=target,
                radius_min=0.7,  # closer lights make small, harsh pools
                radius_max=1.2,  # inside the walls, which would block the light
                elevation_min=30,
                elevation_max=89,
            )
        light.set_location(location, frame=frame)
        distance = float(np.linalg.norm(location - target))
        # Power grows with distance squared, so brightness at the part
        # depends only on the sampled power, not on how far the light is.
        powers.append(log_uniform(*LIGHT_POWER_W))
        light.set_energy(powers[-1] * distance**2, frame=frame)
        temperatures.append(np.random.uniform(*COLOUR_TEMP_K))
        light.set_color(kelvin_to_rgb(temperatures[-1]), frame=frame)
        # Radius 0 gives hard, sharp shadows; up to 50 cm gives soft ones.
        radii.append(0.0 if np.random.rand() < 0.3 else np.random.uniform(0.1, 0.5))
        light.set_radius(radii[-1], frame=frame)
    return {
        "num_lights": int(active),
        "light_power_w": [round(p, 1) for p in powers],
        "total_light_power_w": round(sum(powers), 1),
        "light_colour_temp_k": [round(t) for t in temperatures],
        "hard_shadow_lights": int(sum(r == 0.0 for r in radii)),
        "glare_light": bool(glare),
    }


def sample_camera(target: np.ndarray) -> tuple[np.ndarray, dict]:
    """Samples a camera pose looking down at the part like the robot's wrist camera.

    Args:
        target: the part's centre in world coordinates

    Returns:
        4x4 camera-to-world transform in Blender's camera convention, and the
        view's camera settings for `image_settings.json`
    """
    # The square root spreads aim points evenly over the disc instead of
    # bunching them at its centre.
    radius = AIM_OFFSET_M * np.sqrt(np.random.rand())
    angle = np.random.uniform(0, 2 * np.pi)
    aim = target + np.array([radius * np.cos(angle), radius * np.sin(angle), 0.0])
    tilt = np.radians(np.random.uniform(*CAM_TILT_DEG))
    azimuth = np.random.uniform(0, 2 * np.pi)
    distance = np.random.uniform(*CAM_DISTANCE_M)
    location = aim + distance * np.array(
        [np.sin(tilt) * np.cos(azimuth), np.sin(tilt) * np.sin(azimuth), np.cos(tilt)]
    )
    # Any roll: the wrist camera turns with the gripper.
    roll = np.random.uniform(-np.pi, np.pi)
    rotation = bproc.camera.rotation_from_forward_vec(aim - location, inplane_rot=roll)
    settings = {
        "camera_distance_m": round(float(distance), 3),
        # The aim point is off the part, so the part's own distance differs
        # a little; this one sets the part's size in pixels.
        "part_distance_m": round(float(np.linalg.norm(location - target)), 3),
        "camera_tilt_deg": round(float(np.degrees(tilt)), 1),
        "camera_roll_deg": round(float(np.degrees(roll)), 1),
        "aim_offset_m": round(float(radius), 3),
    }
    return bproc.math.build_transformation_mat(location, rotation), settings


def frame_files(chunk: Path, im: int) -> list[Path]:
    """Lists one view's image files in a BOP chunk: RGB, depth and masks.

    Args:
        chunk: the chunk folder, e.g. `train_pbr/000000`
        im: the view's frame id

    Returns:
        the files, which all start with the zero-padded frame id
    """
    return [
        path
        for folder in ("rgb", "depth", "mask", "mask_visib")
        for path in chunk.glob(f"{folder}/{im:06d}*")
    ]


def file_new_settings(
    train_dir: Path, settings: dict[str, dict[int, dict]], views: list[dict]
) -> None:
    """Files the settings of the views just written under their BOP frame ids.

    The BOP writer appends after the last frame id on disk, and may start a
    new chunk partway, so the new ids are read back rather than predicted:
    they are the ids on disk with no settings yet, in order.

    Args:
        train_dir: the BOP `train_pbr` folder
        settings: per chunk name, the settings of each frame id; updated here
        views: the settings of the views just written, in render order
    """
    new = iter(views)
    for chunk in sorted(p for p in train_dir.iterdir() if p.is_dir()):
        filed = settings.setdefault(chunk.name, {})
        ids = sorted(map(int, json.loads((chunk / "scene_gt.json").read_text())))
        for im in ids:
            if im not in filed:
                filed[im] = next(new)


def drop_hidden_views(
    train_dir: Path, min_visib: float, settings: dict[str, dict[int, dict]]
) -> tuple[int, int]:
    """Deletes views where too little of the part is visible, from every chunk.

    The BOP writer computes `visib_fract` only after writing, so filtering
    happens here, on disk. The views left are renumbered 0, 1, 2, ... because
    the writer assumes frame ids without gaps when it appends. A chunk left
    empty is removed.

    Args:
        train_dir: the BOP `train_pbr` folder
        min_visib: smallest visible share of the part to keep
        settings: per chunk name, the settings of each frame id; renumbered
            here along with the views

    Returns:
        (views kept, views dropped), over all chunks
    """
    kept = dropped = 0
    for chunk in sorted(p for p in train_dir.iterdir() if p.is_dir()):
        names = ("scene_gt", "scene_gt_info", "scene_camera", "scene_gt_coco")
        data = {
            name: json.loads((chunk / f"{name}.json").read_text()) for name in names
        }
        visible = {
            int(im): infos[0]["visib_fract"] >= min_visib
            for im, infos in data["scene_gt_info"].items()
        }
        keep = sorted(im for im, ok in visible.items() if ok)
        dropped += len(visible) - len(keep)
        if not keep:
            shutil.rmtree(chunk)
            settings.pop(chunk.name, None)
            continue
        kept += len(keep)
        if len(keep) == len(visible):
            continue
        for im, ok in visible.items():
            if not ok:
                for path in frame_files(chunk, im):
                    path.unlink()
        # New ids are never above old ones, so each rename's target is free.
        new_id = {old: new for new, old in enumerate(keep)}
        for old, new in new_id.items():
            for path in frame_files(chunk, old):
                path.rename(
                    path.with_name(path.name.replace(f"{old:06d}", f"{new:06d}", 1))
                )
        for name in ("scene_gt", "scene_gt_info", "scene_camera"):
            data[name] = {str(new): data[name][str(old)] for old, new in new_id.items()}
        filed = settings[chunk.name]
        settings[chunk.name] = {new: filed[old] for old, new in new_id.items()}
        coco = data["scene_gt_coco"]
        coco["images"] = [
            {
                **image,
                "id": new_id[image["id"]],
                "file_name": f"rgb/{new_id[image['id']]:06d}.jpg",
            }
            for image in coco["images"]
            if image["id"] in new_id
        ]
        coco["annotations"] = [
            {**ann, "image_id": new_id[ann["image_id"]]}
            for ann in coco["annotations"]
            if ann["image_id"] in new_id
        ]
        for name in names:
            (chunk / f"{name}.json").write_text(json.dumps(data[name]))
    return kept, dropped


def write_coco(out_dir: Path, part_name: str) -> None:
    """Merges the chunks' COCO files into one, with the visible box as the box.

    BOP's per-chunk `scene_gt_coco.json` boxes the whole part, hidden bits
    included. A detector should learn what the camera sees, so this file uses
    `bbox_visib` from `scene_gt_info.json`. The masks are the visible masks.

    Args:
        out_dir: the output folder, holding `train_pbr/`
        part_name: category name for the part
    """
    images, annotations = [], []
    for chunk in sorted(p for p in (out_dir / "train_pbr").iterdir() if p.is_dir()):
        coco = json.loads((chunk / "scene_gt_coco.json").read_text())
        info = json.loads((chunk / "scene_gt_info.json").read_text())
        new_ids = {}
        for image in coco["images"]:
            new_ids[image["id"]] = len(images)
            images.append(
                {
                    **image,
                    "id": len(images),
                    "file_name": f"train_pbr/{chunk.name}/{image['file_name']}",
                }
            )
        for ann in coco["annotations"]:
            bbox = info[str(ann["image_id"])][0]["bbox_visib"]
            annotations.append(
                {
                    **ann,
                    "id": len(annotations),
                    "image_id": new_ids[ann["image_id"]],
                    "bbox": bbox,
                }
            )
    coco_all = {
        "info": {"description": f"Synthetic renders of {part_name}"},
        "categories": [{"id": PART_OBJ_ID, "name": part_name}],
        "images": images,
        "annotations": annotations,
    }
    (out_dir / "coco_annotations.json").write_text(json.dumps(coco_all))


def write_settings(out_dir: Path, settings: dict[str, dict[int, dict]]) -> None:
    """Writes `image_settings.json`: each image's render settings and visibility.

    Keyed by the image's path relative to `out_dir`, the same as `file_name`
    in `coco_annotations.json`, so each entry joins to its COCO image.

    Args:
        out_dir: the output folder, holding `train_pbr/`
        settings: per chunk name, the settings of each frame id
    """
    images = {}
    for chunk in sorted(p for p in (out_dir / "train_pbr").iterdir() if p.is_dir()):
        info = json.loads((chunk / "scene_gt_info.json").read_text())
        for im, view in sorted(settings[chunk.name].items()):
            part = info[str(im)][0]
            images[f"train_pbr/{chunk.name}/rgb/{im:06d}.jpg"] = {
                "bop_scene_id": int(chunk.name),
                "bop_image_id": im,
                **view,
                "visib_fract": round(part["visib_fract"], 3),
                "bbox_visib_w_px": part["bbox_visib"][2],
                "bbox_visib_h_px": part["bbox_visib"][3],
            }
    (out_dir / "image_settings.json").write_text(json.dumps(images, indent=1))


def main() -> int:
    """Renders the requested number of images and writes their labels.

    Returns:
        the process exit code: 0 on success
    """
    args = parse_args()
    report = json.loads((args.part / "report.json").read_text())
    start = time.time()

    bproc.init()
    # BlenderProc's samplers draw from these global generators.
    np.random.seed(args.seed)
    random.seed(args.seed)

    part = load_part(args.part)
    table, walls = make_room()
    textures = bproc.loader.load_ccmaterials(str(args.textures), use_all_materials=True)
    if not textures:
        print(
            f"No textures found in {args.textures}: run ./download_textures.sh first."
        )
        return 2
    # One plain table material, recoloured per scene by style_table().
    plain_table = bproc.material.create("plain_table")
    sim_wall = bproc.material.create("sim_wall")
    sim_wall.set_principled_shader_value("Base Color", [0.2, 0.2, 0.2, 1.0])
    templates = load_clutter_meshes(args.clutter, Path(report["source"]).stem)
    lights = [bproc.types.Light(name=f"light_{i}") for i in range(MAX_LIGHTS)]
    for light in lights:
        # A lamp the size of a ball floating in view would be an odd shortcut
        # to learn; its glare on shiny surfaces stays.
        light.blender_obj.visible_camera = False

    bproc.renderer.set_render_devices()  # OptiX or CUDA GPU if there is one, else the CPU
    bproc.renderer.set_max_amount_of_samples(SAMPLES)
    # No antialiasing on depth: blended edge depths would make visibility wrong.
    bproc.renderer.enable_depth_output(activate_antialiasing=False)

    train_dir = args.out / "train_pbr"
    kept = dropped = scenes = 0
    clutter: list[bproc.types.MeshObject] = []
    # Per BOP chunk name, the settings of each frame id, for image_settings.json.
    settings: dict[str, dict[int, dict]] = {}
    while kept < args.num_images:
        bproc.utility.reset_keyframes()
        bproc.object.delete_multiple(clutter)
        sim_look = np.random.rand() < SIM_LOOK_PROBABILITY

        part_centre, resting_pose = place_part(part, report["resting_poses"])
        part_settings = style_part(part, sim_look)
        table_material, table_settings = style_table(plain_table, textures, sim_look)
        table.replace_materials(table_material)
        wall_material = (
            sim_wall
            if sim_look
            else random.choice([random.choice(textures), random_material("wall")])
        )
        for wall in walls:
            wall.replace_materials(wall_material)
        # Identity, not name: Blender renames repeat materials ("wall.001").
        wall_textured = any(wall_material is texture for texture in textures)
        clutter, clutter_meshes = drop_clutter(
            part,
            part_centre,
            templates,
            textures,
            0 if sim_look else np.random.randint(0, MAX_CLUTTER + 1),
        )
        # Ambient light from the room: the sim's flat grey, or white from
        # almost none to moderate.
        ambient = 1.0 if sim_look else log_uniform(0.05, 1.0)
        bproc.renderer.set_world_background(
            [0.5] * 3 if sim_look else [1.0] * 3, strength=ambient
        )
        set_lights(lights, sim_look)

        scale = np.random.uniform(1 - FOCAL_JITTER, 1 + FOCAL_JITTER)
        bproc.camera.set_intrinsics_from_K_matrix(
            np.array([[FX * scale, 0, CX], [0, FY * scale, CY], [0, 0, 1]]),
            IMAGE_W,
            IMAGE_H,
        )
        scene_settings = {
            "seed": args.seed,
            "scene_index": scenes,
            "sim_look": bool(sim_look),
            "part_resting_pose": resting_pose,
            **part_settings,
            **table_settings,
            "wall_texture": wall_material.get_name() if wall_textured else None,
            "wall_colour_rgb": None if wall_textured else base_colour(wall_material),
            "clutter_simple": len(clutter) - clutter_meshes,
            "clutter_meshes": clutter_meshes,
            "ambient_strength": round(ambient, 3),
            "focal_length_px": round(FX * scale, 1),
            "horizontal_fov_deg": round(
                float(np.degrees(2 * np.arctan(IMAGE_W / (2 * FX * scale)))), 1
            ),
        }
        views = []
        # Render only as many views as still needed, so the total is exact.
        for frame in range(min(VIEWS_PER_SCENE, args.num_images - kept)):
            cam2world, camera_settings = sample_camera(part_centre)
            bproc.camera.add_camera_pose(cam2world, frame=frame)
            light_settings = (
                SIM_LIGHT_SETTINGS
                if sim_look
                else animate_lights(lights, part_centre, cam2world[:3, 3], frame)
            )
            views.append(
                {
                    **scene_settings,
                    "view_index": frame,
                    **camera_settings,
                    **light_settings,
                }
            )

        data = bproc.renderer.render()
        bproc.writer.write_bop(
            str(args.out),
            target_objects=[part],
            depths=data["depth"],
            colors=data["colors"],
            color_file_format="JPEG",
            num_worker=BOP_WORKERS,
        )
        file_new_settings(train_dir, settings, views)
        kept, newly_dropped = drop_hidden_views(train_dir, args.min_visib, settings)
        dropped += newly_dropped
        scenes += 1
        print(
            f"scene {scenes}: {kept}/{args.num_images} images kept, {dropped} dropped so far"
        )

    # BOP datasets ship their models in mm next to the images.
    models_dir = args.out / "models"
    models_dir.mkdir(exist_ok=True)
    part.mesh_as_trimesh().apply_scale(1000).export(
        models_dir / f"obj_{PART_OBJ_ID:06d}.ply"
    )
    write_coco(args.out, report["name"])
    write_settings(args.out, settings)

    elapsed = time.time() - start
    summary = {
        "part": report["name"],
        "seed": args.seed,
        "images": kept,
        "dropped_low_visibility": dropped,
        "min_visib": args.min_visib,
        "scenes": scenes,
        "seconds": round(elapsed),
        "blenderproc": bproc.__version__,
        "blender": bpy.app.version_string,
    }
    (args.out / "render_info.json").write_text(json.dumps(summary, indent=2))
    print(
        f"Done: {kept} images ({dropped} dropped, under {args.min_visib:.0%} visible) in {elapsed:.0f} s."
    )
    print(f"Results in {args.out}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
