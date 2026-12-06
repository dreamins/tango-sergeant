"""Bake solver poses onto the two rigs, and render or export them (SPEC section 9, package P7).

Run by ``tango anim bake``; not imported by the package (it needs ``bpy``). Usage:

    blender -b <characters.blend> --python bake.py -- <poses.json> <out_stem> [--mp4] [--glb]

One frame per pose sample: at ``samples_per_count`` frames a second, one second of animation is one
count (SPEC section 9: "one unit of animation time per count"). ``--mp4`` renders a preview at the
check tempo (0.5 s per count); ``--glb`` exports the baked couple for the app.

Every bone transform is computed here in world space from the rest pose and the solver's targets:
the pelvis is placed by its hip joints, legs and arms are two-bone chains aimed at the solver's
ankles and hands with the knee toward the foot and the elbow toward its pole, the spine and neck
share the chest and head turns, and the toes stay flat on the floor while the heel is up.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

UP = Vector((0.0, 0.0, 1.0))
SPINE = ("spine_01", "spine_02", "spine_03")
NECK = ("neck_01", "head")
LEGS = {"LF": "l", "RF": "r"}
ARMS = {"left": "l", "right": "r"}
CHECK_COUNT_SECONDS = 0.5


def rot_z(angle: float) -> Matrix:
    return Matrix.Rotation(angle, 4, "Z")


def frame(y: Vector, n: Vector) -> Matrix:
    """Orthonormal 3x3 frame with Y along ``y`` and Z toward ``n`` (made perpendicular)."""
    y = y.normalized()
    z = (n - y * n.dot(y)).normalized()
    x = y.cross(z)
    return Matrix((x, y, z)).transposed()


def aim(posed: Matrix, rest_dir: Vector, rest_n: Vector, new_dir: Vector, new_n: Vector) -> Matrix:
    """Rotate ``posed`` about its head: ``rest_dir``/``rest_n`` become ``new_dir``/``new_n``."""
    q = frame(new_dir, new_n) @ frame(rest_dir, rest_n).inverted()
    out = q.to_4x4() @ Matrix.Translation(-posed.translation) @ posed
    out.translation = posed.translation
    return out


def twist(m: Matrix, angle: float) -> Matrix:
    """Turn ``m`` about the vertical through its head."""
    head = m.translation.copy()
    return Matrix.Translation(head) @ rot_z(angle) @ Matrix.Translation(-head) @ m


def knee_point(hip: Vector, target: Vector, l1: float, l2: float, pole: Vector) -> Vector:
    """Middle joint of a two-bone chain from ``hip`` to ``target``, bending toward ``pole``."""
    d = target - hip
    dist = min(d.length, (l1 + l2) * 0.9999)
    d = d.normalized()
    a = (l1 * l1 - l2 * l2 + dist * dist) / (2 * dist)
    h = math.sqrt(max(l1 * l1 - a * a, 0.0))
    side = pole - d * pole.dot(d)
    if side.length < 1e-6:
        side = Vector((0.0, 0.0, 1.0)).cross(d)
    return hip + d * a + side.normalized() * h


def wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


class Dancer:
    def __init__(self, rig: bpy.types.Object, data: dict):
        self.rig = rig
        self.data = data
        self.inv = rig.matrix_world.inverted()
        # rest matrices in world space
        self.rest = {b.name: rig.matrix_world @ b.matrix_local for b in rig.data.bones}
        self.parent = {b.name: (b.parent.name if b.parent else None) for b in rig.data.bones}
        h = self.head_rest
        self.hip_center = (h("thigh_l") + h("thigh_r")) / 2
        self.forward = Vector((0.0, -1.0, 0.0))  # MakeHuman characters face -Y
        self.lengths = {}
        for s in "lr":
            self.lengths[f"leg_{s}"] = (
                (h(f"calf_{s}") - h(f"thigh_{s}")).length,
                (h(f"foot_{s}") - h(f"calf_{s}")).length,
            )
            self.lengths[f"arm_{s}"] = (
                (h(f"lowerarm_{s}") - h(f"upperarm_{s}")).length,
                (h(f"hand_{s}") - h(f"lowerarm_{s}")).length,
            )
        for pb in rig.pose.bones:
            pb.rotation_mode = "QUATERNION"
        self.last_q: dict[str, Quaternion] = {}

    def head_rest(self, name: str) -> Vector:
        return self.rest[name].translation.copy()

    def carried(self, name: str, posed: dict[str, Matrix]) -> Matrix:
        """The bone's rest transform carried along by its posed parent."""
        p = self.parent[name]
        if p is None or p not in posed:
            return self.rest[name].copy()
        return posed[p] @ self.rest[p].inverted() @ self.rest[name]

    def pose_body(self, k: int) -> tuple[dict[str, Matrix], Vector]:
        """Pelvis, spine, neck, clavicles and legs at sample ``k``; returns the facing too."""
        d = self.data
        posed: dict[str, Matrix] = {}
        yaw = d["pelvis_yaw"][k]
        body = rot_z(yaw + math.pi / 2)  # rest faces -Y, i.e. heading -pi/2
        x, y, z = d["pelvis"][k]
        hips = Vector((x, y, z))
        posed["pelvis"] = (
            Matrix.Translation(hips)
            @ body
            @ Matrix.Translation(-self.hip_center)
            @ self.rest["pelvis"]
        )
        fwd = (body @ self.forward.to_4d()).to_3d()

        chest = wrap(d["chest_yaw"][k] - yaw)
        for name in SPINE:
            posed[name] = twist(self.carried(name, posed), chest / len(SPINE))
        head = wrap(d["head_yaw"][k] - d["chest_yaw"][k])
        for name in NECK:
            posed[name] = twist(self.carried(name, posed), head / len(NECK))
        for side in "lr":
            posed[f"clavicle_{side}"] = self.carried(f"clavicle_{side}", posed)

        for foot, s in LEGS.items():
            f = d["feet"][foot]
            ankle = Vector(f["ankle"][k])
            foot_yaw = f["yaw"][k]
            foot_fwd = Vector((math.cos(foot_yaw), math.sin(foot_yaw), 0.0))
            pole = (foot_fwd + fwd).normalized()
            thigh = self.carried(f"thigh_{s}", posed)
            hip = thigh.translation.copy()
            l1, l2 = self.lengths[f"leg_{s}"]
            knee = knee_point(hip, ankle, l1, l2, pole)
            rest_dir = self.head_rest(f"calf_{s}") - self.head_rest(f"thigh_{s}")
            carried_dir = thigh.to_3x3() @ self.rest[f"thigh_{s}"].to_3x3().inverted() @ rest_dir
            posed[f"thigh_{s}"] = aim(thigh, carried_dir, fwd, knee - hip, pole)
            calf = self.carried(f"calf_{s}", posed)
            rest_dir = self.head_rest(f"foot_{s}") - self.head_rest(f"calf_{s}")
            carried_dir = calf.to_3x3() @ self.rest[f"calf_{s}"].to_3x3().inverted() @ rest_dir
            posed[f"calf_{s}"] = aim(calf, carried_dir, pole, ankle - knee, pole)
            # The foot: the rest foot (flat, facing -Y) tilted heel-up by alpha, then turned.
            alpha = self.data["rest_angle"] - f["pitch"][k]
            turn = rot_z(foot_yaw + math.pi / 2) @ Matrix.Rotation(alpha, 4, "X")
            rest_foot = self.rest[f"foot_{s}"]
            m = turn @ Matrix.Translation(-rest_foot.translation) @ rest_foot
            m.translation = posed[f"calf_{s}"] @ (
                self.rest[f"calf_{s}"].inverted() @ rest_foot.translation
            )
            posed[f"foot_{s}"] = m
            # Toes: flat on the floor while the ball is down, rigid with the foot in the air.
            toes = self.carried(f"ball_{s}", posed)
            ball_z = f["ball"][k][2]
            flat_w = max(0.0, min(1.0, 1.0 - ball_z / 0.01))
            if flat_w > 0:
                rest_ball = self.rest[f"ball_{s}"]
                flat = (
                    rot_z(foot_yaw + math.pi / 2)
                    @ Matrix.Translation(-rest_ball.translation)
                    @ rest_ball
                )
                q = toes.to_quaternion().slerp(flat.to_quaternion(), flat_w)
                t = toes.translation.copy()
                toes = q.to_matrix().to_4x4()
                toes.translation = t
            posed[f"ball_{s}"] = toes
        return posed, fwd

    def shoulder(self, side: str, posed: dict[str, Matrix]) -> Vector:
        return self.carried(f"upperarm_{ARMS[side]}", posed).translation.copy()

    def reach(self, side: str) -> float:
        return 0.97 * sum(self.lengths[f"arm_{ARMS[side]}"])

    def pose_arms(
        self, k: int, posed: dict[str, Matrix], fwd: Vector, targets: dict[str, Vector]
    ) -> None:
        d = self.data
        for side, s in ARMS.items():
            target = targets[side]
            pole_point = Vector(d["elbows"][side][k])
            upper = self.carried(f"upperarm_{s}", posed)
            shoulder = upper.translation.copy()
            l1, l2 = self.lengths[f"arm_{s}"]
            pole = pole_point - shoulder
            elbow = knee_point(shoulder, target, l1, l2, pole)
            back = -fwd  # an elbow at rest points back
            rest_dir = self.head_rest(f"lowerarm_{s}") - self.head_rest(f"upperarm_{s}")
            carried_dir = upper.to_3x3() @ self.rest[f"upperarm_{s}"].to_3x3().inverted() @ rest_dir
            posed[f"upperarm_{s}"] = aim(upper, carried_dir, back, elbow - shoulder, pole)
            lower = self.carried(f"lowerarm_{s}", posed)
            rest_dir = self.head_rest(f"hand_{s}") - self.head_rest(f"lowerarm_{s}")
            carried_dir = lower.to_3x3() @ self.rest[f"lowerarm_{s}"].to_3x3().inverted() @ rest_dir
            posed[f"lowerarm_{s}"] = aim(lower, carried_dir, pole, target - elbow, pole)

    def key(self, posed: dict[str, Matrix], frame_no: int) -> None:
        rest_local = {b.name: b.matrix_local for b in self.rig.data.bones}
        arm_posed = {name: self.inv @ m for name, m in posed.items()}
        for name, m in arm_posed.items():
            pb = self.rig.pose.bones[name]
            p = self.parent[name]
            if p is None:
                basis = rest_local[name].inverted() @ m
            else:
                parent_m = arm_posed.get(p)
                if parent_m is None:  # an unposed parent (Root): its rest
                    parent_m = rest_local[p]
                basis = (parent_m @ rest_local[p].inverted() @ rest_local[name]).inverted() @ m
            loc, q, _ = basis.decompose()
            if name in self.last_q:
                q.make_compatible(self.last_q[name])
            self.last_q[name] = q
            pb.location = loc if name == "pelvis" else Vector()
            pb.rotation_quaternion = q
            if name == "pelvis":
                pb.keyframe_insert("location", frame=frame_no)
            pb.keyframe_insert("rotation_quaternion", frame=frame_no)


def rest_angle(body: dict) -> float:
    return math.asin(min(1.0, body["heel_height"] / body["ball_to_heel"]))


def bake(poses: dict, metrics: dict) -> int:
    scene = bpy.context.scene
    spc = poses["samples_per_count"]
    scene.render.fps = spc
    n = poses["samples"]
    scene.frame_start, scene.frame_end = 0, n - 1
    dancers = {}
    for obj in bpy.data.objects:
        if obj.type == "ARMATURE" and "tango_role" in obj:
            role = obj["tango_role"]
            data = dict(poses[role])
            data["rest_angle"] = rest_angle(metrics[role])
            dancers[role] = Dancer(obj, data)
    lead, foll = dancers["leader"], dancers["follower"]
    for k in range(n):
        lp, lf = lead.pose_body(k)
        fp, ff = foll.pose_body(k)
        lt = {side: Vector(lead.data["hands"][side][k]) for side in ARMS}
        ft = {side: Vector(foll.data["hands"][side][k]) for side in ARMS}
        joined = joined_point(
            lt["left"],
            (lead.shoulder("left", lp), lead.reach("left")),
            (foll.shoulder("right", fp), foll.reach("right")),
        )
        lt["left"] = ft["right"] = joined
        lead.pose_arms(k, lp, lf, lt)
        foll.pose_arms(k, fp, ff, ft)
        lead.key(lp, k)
        foll.key(fp, k)
    return n


def joined_point(target: Vector, a: tuple[Vector, float], b: tuple[Vector, float]) -> Vector:
    """The joined hands: the solver's point, moved toward the two shoulders until both reach.

    The solver places it from its own shoulder model; the rig's shoulders differ a little, and a
    hand that falls short leaves the hands apart.
    """
    middle = (a[0] + b[0]) / 2

    def ok(p: Vector) -> bool:
        return (p - a[0]).length <= a[1] and (p - b[0]).length <= b[1]

    if ok(target):
        return target
    lo, hi = 0.0, 1.0
    for _ in range(20):
        mid = (lo + hi) / 2
        if ok(target.lerp(middle, mid)):
            hi = mid
        else:
            lo = mid
    return target.lerp(middle, hi)


def stage(poses: dict) -> None:
    """Studio: warm wooden floor, soft key/fill/rim light, a three-quarter camera on the couple."""
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE_NEXT"
    scene.eevee.use_shadows = True
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    world = bpy.data.worlds.new("studio")
    world.use_nodes = True
    world.node_tree.nodes["Background"].inputs[0].default_value = (0.30, 0.28, 0.27, 1)
    world.node_tree.nodes["Background"].inputs[1].default_value = 0.5
    scene.world = world

    bpy.ops.mesh.primitive_plane_add(size=40)
    floor = bpy.context.object
    floor.name = "floor"
    mat = bpy.data.materials.new("wood")
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes["Principled BSDF"]
    bsdf.inputs["Roughness"].default_value = 0.3
    # Planks 12 cm wide along the line of dance (+Y), joints staggered, with a fine grain.
    coord = nodes.new("ShaderNodeTexCoord")
    mapping = nodes.new("ShaderNodeMapping")
    mapping.inputs["Rotation"].default_value = (0.0, 0.0, math.pi / 2)
    brick = nodes.new("ShaderNodeTexBrick")
    brick.offset = 0.37
    brick.inputs["Scale"].default_value = 1.0
    brick.inputs["Brick Width"].default_value = 1.4
    brick.inputs["Row Height"].default_value = 0.12
    brick.inputs["Mortar Size"].default_value = 0.0015
    brick.inputs["Color1"].default_value = (0.36, 0.20, 0.09, 1)
    brick.inputs["Color2"].default_value = (0.25, 0.13, 0.06, 1)
    brick.inputs["Mortar"].default_value = (0.08, 0.04, 0.02, 1)
    grain = nodes.new("ShaderNodeTexNoise")
    grain.inputs["Scale"].default_value = 40.0
    grain.inputs["Detail"].default_value = 6.0
    stretch = nodes.new("ShaderNodeMapping")
    stretch.inputs["Scale"].default_value = (1.0, 0.06, 1.0)  # grain along the planks
    mix = nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.inputs["Factor"].default_value = 0.35
    links.new(coord.outputs["Object"], mapping.inputs["Vector"])
    links.new(mapping.outputs["Vector"], brick.inputs["Vector"])
    links.new(coord.outputs["Object"], stretch.inputs["Vector"])
    links.new(stretch.outputs["Vector"], grain.inputs["Vector"])
    links.new(brick.outputs["Color"], mix.inputs["A"])
    links.new(grain.outputs["Color"], mix.inputs["B"])
    links.new(mix.outputs["Result"], bsdf.inputs["Base Color"])
    floor.data.materials.append(mat)

    for name, loc, energy, size in (
        ("key", (3.5, -3.0, 4.5), 700, 4),
        ("fill", (-4.0, -2.0, 3.0), 250, 5),
        ("rim", (0.0, 4.5, 4.0), 450, 3),
    ):
        bpy.ops.object.light_add(type="AREA", location=loc)
        light = bpy.context.object
        light.name = name
        light.data.energy = energy
        light.data.size = size
        light.rotation_euler = (
            (Vector((0, 0, 1.0)) - light.location).to_track_quat("-Z", "Y").to_euler()
        )

    # Camera: three-quarter view of the couple, following the midpoint between the pelvises.
    target = bpy.data.objects.new("couple", None)
    scene.collection.objects.link(target)
    lead, foll = poses["leader"]["pelvis"], poses["follower"]["pelvis"]
    for k in range(poses["samples"]):
        target.location = ((lead[k][0] + foll[k][0]) / 2, (lead[k][1] + foll[k][1]) / 2, 0.9)
        target.keyframe_insert("location", frame=k)
    bpy.ops.object.camera_add()
    cam = bpy.context.object
    cam.data.lens = 38
    cam.parent = target
    cam.location = (3.9, 1.3, 0.55)  # from the side, a little ahead: both dancers' feet show
    track = cam.constraints.new("TRACK_TO")
    track.target = target
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"
    scene.camera = cam


def render_mp4(path: Path, poses: dict) -> None:
    scene = bpy.context.scene
    spc = poses["samples_per_count"]
    fps = 30
    step = max(1, round(spc / (fps * CHECK_COUNT_SECONDS)))  # frames per output frame
    scene.frame_step = step
    scene.render.fps = fps
    scene.render.resolution_x, scene.render.resolution_y = 1280, 720
    scene.render.image_settings.file_format = "FFMPEG"
    scene.render.ffmpeg.format = "MPEG4"
    scene.render.ffmpeg.codec = "H264"
    scene.render.ffmpeg.constant_rate_factor = "HIGH"
    scene.render.filepath = str(path)
    bpy.ops.render.render(animation=True)


def export_glb(path: Path) -> None:
    bpy.ops.object.select_all(action="DESELECT")
    for obj in bpy.data.objects:
        if obj.type in ("ARMATURE", "MESH") and obj.name.split(".")[0] in ("leader", "follower"):
            obj.select_set(True)
    bpy.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        use_selection=True,
        export_animations=True,
        export_frame_range=True,
        export_force_sampling=True,
    )


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    poses = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    stem = Path(argv[1]).resolve()
    metrics = json.loads((Path(bpy.data.filepath).parent / "rig_metrics.json").read_text())
    n = bake(poses, metrics)
    print("BAKED", n, "frames")
    if "--glb" in argv:
        export_glb(stem.with_suffix(".glb"))
        print("GLB", stem.with_suffix(".glb"))
    if "--mp4" in argv:
        stage(poses)
        render_mp4(stem.with_suffix(".mp4"), poses)
        print("MP4", stem.with_suffix(".mp4"))


main()
