"""Measure the built dancers' chests for the lean (SOLVER 4.5; 20.13 item 26).

Run by ``tango anim chest``; not imported by the package (it needs ``bpy``). Usage:

    blender -b <characters.blend> --python chest.py -- <rig_metrics.json>

For characters built before ``chest_ahead`` was measured: updates each dancer's
``chest_depth``, ``torso`` and ``chest_ahead`` in ``rig_metrics.json`` as
``characters.chest_measure`` measures them (the same lines, since characters.py needs MPFB).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import bpy


def head(rig, name: str):
    return rig.matrix_world @ rig.data.bones[name].head_local


def chest_measure(rig) -> dict:
    """characters.chest_measure: the front of the chest ahead of the spine_03 joint, the joint
    over the hip joints' middle, and the joint ahead of that middle (the rest pose faces -Y)."""
    spine = head(rig, "spine_03")
    hips = (head(rig, "thigh_l") + head(rig, "thigh_r")) / 2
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


def main() -> None:
    target = Path(sys.argv[sys.argv.index("--") + 1])
    doc = json.loads(target.read_text(encoding="utf-8"))
    for rig in bpy.data.objects:
        role = rig.get("tango_role") if rig.type == "ARMATURE" else None
        if role in ("leader", "follower"):
            got = {k: round(v, 4) for k, v in chest_measure(rig).items()}
            doc.setdefault(role, {}).update(got)
            print("NOTE " + role + " " + json.dumps(got, sort_keys=True))
    target.write_text(json.dumps(doc, indent=2, sort_keys=True))


main()
