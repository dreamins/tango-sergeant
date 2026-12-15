"""Measure the dancers' heads for the solver's head check (SOLVER 20.12, item 5).

Run by ``tango anim heads`` (and after ``tango anim characters``); not imported by the
package (it needs ``bpy``). Usage:

    blender -b <characters.blend> --python heads.py -- <out.json>

Writes, per dancer, in the rest pose and in world space (the characters face -Y): the rest
matrix, parent and tail of each bone the bake poses from the hips to the head; the point
between the eyes; the points of the head the bake's head check measures (every HEAD_EVERY-th
vertex of the skin that follows the head bone, and of the hair), each with the bone it
follows; and the outer surface the bake's probe measures against (body and clothes, no arm,
above the hips), one vertex per VOXEL cube with its normal. The solver's check
(``anim/heads.py``) poses these as the bake does, without Blender.
"""

from __future__ import annotations

import json
import re
import sys

import bpy

HEAD_EVERY = 6  # bake.HEAD_EVERY
VOXEL = 0.005  # m: the surface kept one vertex per cube of this side
BONES = (
    "pelvis",
    "spine_01",
    "spine_02",
    "spine_03",
    "neck_01",
    "head",
    "clavicle_l",
    "clavicle_r",
    "thigh_l",
    "thigh_r",
)
ARM_BONE = re.compile(r"^(upperarm|lowerarm|hand|thumb|index|middle|ring|pinky)")  # bake's


def main_bone(v, names: dict[int, str], bones) -> str:
    """The bone a vertex follows most (bake.main_bone)."""
    best, name = 0.0, ""
    for g in v.groups:
        n = names.get(g.group, "")
        if g.weight > best and n in bones:
            best, name = g.weight, n
    return name


def measure(rig) -> dict:
    bones = rig.data.bones
    mw = rig.matrix_world
    rest = {b: mw @ bones[b].matrix_local for b in BONES}
    eyes = [o for o in rig.children if o.type == "MESH" and "high-poly" in o.name]
    pts = [o.matrix_world @ v.co for o in eyes for v in o.data.vertices]
    if pts:
        eye = [sum(p[i] for p in pts) / len(pts) for i in range(3)]
    else:
        eye = list(rest["head"].translation)
    hips = rest["pelvis"].translation.z
    depsgraph = bpy.context.evaluated_depsgraph_get()
    head, head_bone, surface, seen = [], [], [], set()
    for obj in rig.children:
        kind = obj.get("MhObjectType")
        if obj.type != "MESH" or kind not in ("Basemesh", "Clothes", "Hair"):
            continue
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        m = ev.matrix_world
        names = {g.index: g.name for g in obj.vertex_groups}
        follows = [main_bone(v, names, bones) for v in mesh.vertices]
        if kind in ("Basemesh", "Hair"):
            idx = [v.index for v in mesh.vertices if kind == "Hair" or follows[v.index] == "head"]
            for i in idx[::HEAD_EVERY]:
                p = m @ mesh.vertices[i].co
                head.append([p.x, p.y, p.z])
                head_bone.append(follows[i] if follows[i] in BONES else "head")
        if kind in ("Basemesh", "Clothes"):
            arm = [ARM_BONE.match(b) is not None for b in follows]
            kept: set[int] = set()
            for poly in mesh.polygons:
                if not any(arm[i] for i in poly.vertices):
                    kept.update(poly.vertices)
            for i in sorted(kept):
                p = m @ mesh.vertices[i].co
                if p.z < hips:
                    continue
                key = (int(p.x // VOXEL), int(p.y // VOXEL), int(p.z // VOXEL))
                if key not in seen:
                    seen.add(key)
                    n = (m.to_3x3() @ mesh.vertices[i].normal).normalized()
                    surface.append([p.x, p.y, p.z, n.x, n.y, n.z])
        ev.to_mesh_clear()
    return {
        "rest": {b: [list(row) for row in rest[b]] for b in BONES},
        "parent": {b: (bones[b].parent.name if bones[b].parent else None) for b in BONES},
        "tail": {b: list(mw @ bones[b].tail_local) for b in BONES},
        "eyes": eye,
        "head": head,
        "head_bone": head_bone,
        "surface": surface,
    }


def main() -> None:
    out = sys.argv[sys.argv.index("--") + 1]
    rigs = [o for o in bpy.data.objects if o.type == "ARMATURE" and "tango_role" in o]
    for rig in rigs:
        rig.data.pose_position = "REST"
    bpy.context.evaluated_depsgraph_get().update()
    doc = {"head_every": HEAD_EVERY, "voxel": VOXEL}
    for rig in rigs:
        doc[rig["tango_role"]] = measure(rig)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    print(f"NOTE heads measured: {out}")


main()
