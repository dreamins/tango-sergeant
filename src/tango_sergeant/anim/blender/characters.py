"""Build the two dancers with MPFB2 inside Blender (SPEC section 9, package P7).

Run by ``tango anim characters``; not imported by the package (it needs ``bpy``). Usage:

    blender -b --python characters.py -- <out_dir> [--still]

Writes ``<out_dir>/characters.blend`` (both dancers rigged with the game-engine skeleton,
standing on their shoe soles at the origin), ``<out_dir>/rig_metrics.json`` (the body
measurements the solver uses, measured on the built rig, in the keys of choreo/motion.yaml's
``rig`` section) and, with ``--still``, ``<out_dir>/characters.png``.

Every asset named here comes from an MPFB asset pack with a CC0 or CC-BY licence (see
``tango anim licences``).
"""

from __future__ import annotations

import importlib
import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Vector

mpfb = importlib.import_module("bl_ext.user_default.mpfb.services")
HumanService = mpfb.HumanService
AssetService = mpfb.AssetService
TargetService = mpfb.TargetService
LocationService = mpfb.LocationService

RIG = "game_engine"
EXPRESSION_UNITS = "expression/units/caucasian"  # under MPFB's targets: a face's muscles, 0..1

_find_target = TargetService.target_full_path


def _target_path(name: str):
    """MPFB finds a target by its file name, the first of several with that name (the expression
    units exist once per ethnicity); a name with a folder is taken from that folder."""
    if "/" in name:
        path = Path(LocationService.get_mpfb_data("targets")) / f"{name}.target.gz"
        return str(path) if path.exists() else None
    return _find_target(name)


TargetService.target_full_path = _target_path

# The dancers' look: MakeHuman macro sliders (0..1) and MPFB asset paths, shoes last.
DANCERS = json.loads((Path(__file__).parent / "dancers.json").read_text(encoding="utf-8"))


def human_info(role: str, spec: dict) -> dict:
    return {
        "name": role,
        "phenotype": spec["phenotype"],
        "rig": RIG,
        "skin_mhmat": spec["skin"],
        "skin_material_type": "ENHANCED_SSS",
        "skin_material_settings": {},
        "eyes": "high-poly/high-poly.mhclo",
        # Textured, not MPFB's procedural shader: the app's glTF copy keeps a texture, and a
        # procedural eye arrives there as a plain white ball (the owner's "zombie" eyes).
        "eyes_material_type": "MAKESKIN",
        "eyes_material_settings": {},
        "eyebrows": spec["eyebrows"],
        "eyelashes": spec["eyelashes"],
        "hair": spec["hair"],
        "teeth": "",
        "tongue": "",
        "proxy": "",
        "clothes": spec["clothes"],
        "clothes_material_type": "MAKESKIN",
        # A soft smile and relaxed eyes (the owner: "pretty, happy, smiling and natural").
        "targets": [
            {"target": f"{EXPRESSION_UNITS}/{unit}", "value": value}
            for unit, value in spec.get("face", {}).items()
        ],
        "expressions": [],
        "makeup": [],
        "color_adjustments": {},
    }


def build(role: str) -> bpy.types.Object:
    settings = HumanService.get_default_deserialization_settings()
    settings["subdiv_levels"] = 0
    basemesh = HumanService.deserialize_from_dict(human_info(role, DANCERS[role]), settings)
    rig = basemesh.parent
    assert rig is not None and rig.type == "ARMATURE", f"{role}: no rig"
    rig.name = f"{role}.rig"
    rig["tango_role"] = role
    missing = [
        u for u in DANCERS[role].get("face", {}) if not _target_path(f"{EXPRESSION_UNITS}/{u}")
    ]
    if missing:
        raise RuntimeError(f"{role}: no expression unit {missing}")
    eyes_colour(rig, DANCERS[role].get("eyes", "brown"))
    return rig


def eyes_colour(rig: bpy.types.Object, colour: str) -> None:
    """Put the iris texture ``<colour>_eye.png`` (MakeHuman's eye materials) on the eyes."""
    eyes = child_mesh(rig, "high-poly")
    images = [
        n.image
        for slot in eyes.material_slots
        if slot.material and slot.material.use_nodes
        for n in slot.material.node_tree.nodes
        if n.type == "TEX_IMAGE" and n.image and n.image.filepath.endswith("_eye.png")
    ]
    if not images:
        raise RuntimeError(f"{rig.name}: the eyes have no iris texture")
    for image in images:
        wanted = Path(bpy.path.abspath(image.filepath)).with_name(f"{colour}_eye.png")
        if not wanted.exists():
            raise RuntimeError(f"{rig.name}: no eye texture {wanted.name}")
        image.filepath = str(wanted)
        image.reload()


def head(rig: bpy.types.Object, name: str) -> Vector:
    return rig.matrix_world @ rig.data.bones[name].head_local


def world_verts(obj: bpy.types.Object) -> list[Vector]:
    return [obj.matrix_world @ v.co for v in obj.data.vertices]


def child_mesh(rig: bpy.types.Object, part: str) -> bpy.types.Object:
    for obj in bpy.data.objects:
        if obj.type == "MESH" and obj.name.startswith(rig["tango_role"] + ".") and part in obj.name:
            return obj
    raise LookupError(f"{rig.name}: no mesh named like {part!r}")


def stand_on_soles(rig: bpy.types.Object, shoe: bpy.types.Object) -> dict:
    """Raise the dancer so that the shoe sole under the ball touches the floor; measure the heel.

    MakeHuman fits shoes to a flat foot, so a heel reaches below the sole. ``heel_height`` is how
    far the heel tip lies below the sole under the ball: the solver's shoe tilt (SOLVER 4.6).
    """
    ball, ankle = head(rig, "ball_l"), head(rig, "foot_l")
    left = [v for v in world_verts(shoe) if v.x > 0]
    fore = [v for v in left if v.y < ball.y]  # MakeHuman faces -Y: the toes have smaller y
    rear = [v for v in left if v.y > ankle.y]
    sole = min(v.z for v in fore)
    tip = min(rear, key=lambda v: v.z)
    rig.location.z -= sole
    bpy.context.view_layer.update()
    return {"heel_height": max(0.0, sole - tip.z), "heel_y": tip.y}


def recolour_booties(shoe: bpy.types.Object) -> int:
    """Black satin booties instead of red ones with a zebra-print cuff that reads as lace socks.

    The pack's texture has four islands: the upper (dark red leather), the cuff (a zebra band
    along the top), the sole (tan) and the heel (grey). Each keeps its grain and is darkened:
    a black upper and cuff, a dark brown suede sole, a black heel. The new image is packed into
    the .blend, so the model export carries it. Returns the number of images changed.
    """
    import numpy as np

    changed = 0
    for slot in shoe.material_slots:
        if not slot.material or not slot.material.use_nodes:
            continue
        for node in slot.material.node_tree.nodes:
            image = getattr(node, "image", None)
            if node.type != "TEX_IMAGE" or image is None or "bootiesUV" not in image.name:
                continue
            w, h = image.size
            px = np.empty(w * h * 4, dtype=np.float32)
            image.pixels.foreach_get(px)
            px = px.reshape(h, w, 4)  # row 0 is the bottom of the image
            r, g, b = px[..., 0], px[..., 1], px[..., 2]
            rows = np.arange(h)[:, None] / h
            cols = np.arange(w)[None, :] / w
            cuff = (rows > 0.90) & (rows < 0.985) & (cols > 0.35) & (cols < 0.985)
            upper = (r > 0.15) & (r > 1.6 * g) & ~cuff
            sole = (r > 0.35) & (g > 0.22) & (b < 0.75 * r) & ~upper & ~cuff
            heel = (np.abs(r - g) < 0.04) & (r > 0.12) & (r < 0.45) & ~cuff & ~sole
            lum = (r + g + b) / 3
            for mask, colour in (
                (upper, (0.075, 0.068, 0.070)),
                (cuff, (0.06, 0.055, 0.058)),
                (sole, (0.24, 0.165, 0.115)),
                (heel, (0.08, 0.075, 0.075)),
            ):
                if not mask.any():
                    continue
                grain = lum[mask] / max(float(np.median(lum[mask])), 1e-3)
                grain = np.clip(grain, 0.6, 1.4) if mask is not cuff else np.clip(grain, 0.85, 1.15)
                for c in range(3):
                    px[..., c][mask] = colour[c] * grain
            new = image.copy()
            new.name = "booties_black"
            new.pixels.foreach_set(px.ravel())
            new.pack()
            node.image = new
            changed += 1
    return changed


def chest_measure(rig: bpy.types.Object, hips: Vector) -> dict:
    """SOLVER 4.5: how far the front of the chest (skin or clothes) lies ahead of the upper
    spine joint where two chests meet, that joint's height above the hip joints, and how far
    the joint lies ahead of the hip joints' middle (negative: behind it; SOLVER 20.13 item 26,
    the front of the chest is the pelvis plus both). The rest pose faces -Y; the arms hang
    clear of the chest. ``tango anim chest`` (blender/chest.py) measures the same."""
    spine = head(rig, "spine_03")
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depth = 0.0
    for obj in rig.children:
        if obj.type != "MESH" or obj.get("MhObjectType") not in ("Basemesh", "Clothes"):
            continue
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        mw = ev.matrix_world
        for v in mesh.vertices:
            p = mw @ v.co - spine
            if abs(p.x) < 0.12 and -0.12 < p.z < 0.08:
                depth = max(depth, -p.y)
        ev.to_mesh_clear()
    return {"chest_depth": depth, "torso": spine.z - hips.z, "chest_ahead": hips.y - spine.y}


def metrics(rig: bpy.types.Object, heel: dict) -> tuple[dict, dict]:
    """Body measurements in the solver's terms (choreo/motion.yaml, rig section), and extras."""
    role = rig["tango_role"]
    hip_l, hip_r = head(rig, "thigh_l"), head(rig, "thigh_r")
    knee, ankle, ball = head(rig, "calf_l"), head(rig, "foot_l"), head(rig, "ball_l")
    shoulder_l, shoulder_r = head(rig, "upperarm_l"), head(rig, "upperarm_r")
    elbow, wrist = head(rig, "lowerarm_l"), head(rig, "hand_l")
    eyes = world_verts(child_mesh(rig, "high-poly"))
    body = {
        "leg": (hip_l - knee).length + (knee - ankle).length,
        "hip_width": (hip_l - hip_r).length,
        "ball_to_heel": abs(heel["heel_y"] - ball.y),
        "ball_to_ankle": abs(ankle.y - ball.y),
        "ankle_height": ankle.z,  # the ball's sole is on the floor (z = 0)
        "heel_height": heel["heel_height"],
        "shoulder_height": (shoulder_l.z + shoulder_r.z) / 2,
        "shoulder_width": (shoulder_l - shoulder_r).length,
        "arm_length": (shoulder_l - elbow).length + (elbow - wrist).length,
        "eye_height": sum(v.z for v in eyes) / len(eyes),
        **chest_measure(rig, (hip_l + hip_r) / 2),
    }
    extra = {
        "role": role,
        "standing_hip_height": (hip_l.z + hip_r.z) / 2,
        "sole": -rig.location.z,
    }
    return {k: round(v, 4) for k, v in body.items()}, extra


def stage_still(path: Path) -> None:
    """A quick studio still of both dancers side by side, facing the camera."""
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.render.resolution_x, scene.render.resolution_y = 1280, 1280
    scene.view_settings.view_transform = "AgX"
    world = bpy.data.worlds.new("studio")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.35, 0.33, 0.31, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.6
    scene.world = world
    bpy.ops.mesh.primitive_plane_add(size=12)
    floor = bpy.context.object
    mat = bpy.data.materials.new("floor")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (0.32, 0.2, 0.12, 1)
    bsdf.inputs["Roughness"].default_value = 0.35
    floor.data.materials.append(mat)
    for name, loc, energy in (
        ("key", (3, -4, 5), 900),
        ("fill", (-4, -3, 3), 350),
        ("rim", (0, 4, 4), 500),
    ):
        bpy.ops.object.light_add(type="AREA", location=loc)
        light = bpy.context.object
        light.name = name
        light.data.energy = energy
        light.data.size = 3
        light.rotation_euler = (
            (Vector((0, 0, 1.0)) - light.location).to_track_quat("-Z", "Y").to_euler()
        )
    bpy.ops.object.camera_add(location=(0, -5.2, 1.0))
    cam = bpy.context.object
    cam.data.lens = 50
    cam.rotation_euler = (math.radians(88), 0, 0)
    scene.camera = cam
    scene.render.filepath = str(path)
    bpy.ops.render.render(write_still=True)


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    out_dir = Path(argv[0]).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    AssetService.update_all_asset_lists()
    measured, extras, rigs = {}, {}, []
    for role in ("leader", "follower"):
        rig = build(role)
        shoe = child_mesh(rig, DANCERS[role]["clothes"][-1].split("/")[0])
        heel = stand_on_soles(rig, shoe)
        if "booties" in shoe.name and not recolour_booties(shoe):
            raise RuntimeError(f"{role}: the booties' texture was not found to recolour")
        measured[role], extras[role] = metrics(rig, heel)
        rigs.append(rig)
    doc = {**measured, "measured": extras}
    (out_dir / "rig_metrics.json").write_text(json.dumps(doc, indent=2, sort_keys=True))
    bpy.ops.wm.save_as_mainfile(filepath=str(out_dir / "characters.blend"))
    if "--still" in argv:
        for rig, x in zip(rigs, (-0.45, 0.45), strict=True):
            rig.location.x = x
        stage_still(out_dir / "characters.png")
    print("CHARACTERS", json.dumps(doc, sort_keys=True))


main()
