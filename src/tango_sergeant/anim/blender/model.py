"""Export the two dancers, in their rest pose, as one glTF file for the app (package P8).

Run by ``tango anim model``; not imported by the package (it needs ``bpy``). Usage:

    blender -b <characters.blend> --python model.py -- <out.glb> [--triangles N] [--texture PX]

The app loads this model once and drives its bones from each figure's ``<name>.anim.json``, so the
meshes and textures are not repeated per figure. To fit a phone (SPEC section 9: about 50k triangles
a character, small textures), every mesh over its share is decimated and every image is scaled down
and written as WebP. Nothing is saved back to the .blend.
"""

from __future__ import annotations

import sys
from pathlib import Path

import bpy

# Each mesh's share of a character's triangle budget, by MPFB object type; the rest is left alone.
SHARE = {"Basemesh": 0.55, "Clothes": 0.35, "Hair": 0.10}


def triangles(obj: bpy.types.Object) -> int:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    mesh.calc_loop_triangles()
    n = len(mesh.loop_triangles)
    ev.to_mesh_clear()
    return n


def fit(rig: bpy.types.Object, budget: int) -> dict[str, tuple[int, int]]:
    """Decimate the rig's meshes into ``budget`` triangles; returns name -> (before, after)."""
    meshes = [o for o in rig.children if o.type == "MESH"]
    clothes = [o for o in meshes if o.get("MhObjectType") == "Clothes"]
    report = {}
    for obj in meshes:
        kind = obj.get("MhObjectType")
        if kind not in SHARE:
            continue
        share = SHARE[kind] / (len(clothes) if kind == "Clothes" else 1)
        before = triangles(obj)
        limit = int(budget * share)
        if before > limit:
            # Before the armature, so the skin weights carry over onto the fewer vertices.
            mod = obj.modifiers.new("fit", "DECIMATE")
            mod.ratio = limit / before
            bpy.context.view_layer.objects.active = obj
            while obj.modifiers[0] != mod:
                bpy.ops.object.modifier_move_up(modifier=mod.name)
        report[obj.name] = (before, triangles(obj))
    return report


def shrink_images(px: int) -> None:
    for image in bpy.data.images:
        if image.size[0] > px or image.size[1] > px:
            scale = px / max(image.size)
            image.scale(max(1, round(image.size[0] * scale)), max(1, round(image.size[1] * scale)))


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    out = Path(argv[0]).resolve()
    budget = int(argv[argv.index("--triangles") + 1]) if "--triangles" in argv else 50_000
    px = int(argv[argv.index("--texture") + 1]) if "--texture" in argv else 1024
    total = 0
    for rig in [o for o in bpy.data.objects if o.type == "ARMATURE" and "tango_role" in o]:
        for name, (before, after) in fit(rig, budget).items():
            print(f"NOTE {name}: {before} -> {after} triangles")
            total += after
    shrink_images(px)
    bpy.ops.object.select_all(action="DESELECT")
    for obj in bpy.data.objects:
        if obj.type in ("ARMATURE", "MESH") and obj.name.split(".")[0] in ("leader", "follower"):
            obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(out),
        export_format="GLB",
        use_selection=True,
        export_apply=True,  # bakes the decimation; the armature modifier stays as skinning
        export_skins=True,
        export_animations=False,
        export_image_format="WEBP",
        export_yup=True,
    )
    print(f"NOTE couple: {total} triangles, textures at most {px} px")
    print("GLB", out)


main()
