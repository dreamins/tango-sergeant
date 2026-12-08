"""Bake solver poses onto the two rigs, and render or export them (SPEC section 9, package P7).

Run by ``tango anim bake``; not imported by the package (it needs ``bpy``). Usage:

    blender -b <characters.blend> --python bake.py -- <poses.json> <out_stem> [--mp4] [--glb]
        [--stills COUNTS [--view NAME]]

One frame per pose sample: at ``samples_per_count`` frames a second, one second of animation is one
count (SPEC section 9: "one unit of animation time per count"). ``--mp4`` renders a preview at the
check tempo (0.5 s per count); ``--glb`` exports the baked couple for the app.

Every bone transform is computed here in world space from the rest pose and the solver's targets:
the pelvis is placed by its hip joints, legs and arms are two-bone chains aimed at the solver's
ankles and hands with the knee toward the foot and the elbow toward its pole, the spine and neck
share the chest and head turns, and the toes stay flat on the floor while the heel is up.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import bpy
from mathutils import Matrix, Quaternion, Vector

UP = Vector((0.0, 0.0, 1.0))
SPINE = ("spine_01", "spine_02", "spine_03")
NECK = ("neck_01", "head")
LEGS = {"LF": "l", "RF": "r"}
ARMS = {"left": "l", "right": "r"}
ARMS_BY_SIDE = {s: side for side, s in ARMS.items()}
FINGERS = ("index", "middle", "ring", "pinky")
# Finger curl per joint in degrees: nearly flat on the partner's back (it curves away), and only
# a little round the joined hand, whose palm faces the partner's palm.
CURL_BACK = (8.0, 10.0, 6.0)
# The joined hands: her hand rests in his, her fingers over the web between his thumb and index
# finger, his fingers closed softly round the back of her hand. Palm to palm with both hands'
# fingers straight up was a high five, and curled it was a claw (the owner).
CURL_GRIP_HIS = (35.0, 50.0, 30.0)
CURL_GRIP_HERS = (5.0, 10.0, 5.0)
GRIP_HERS_TILT = math.radians(75)  # her fingers lean from upright toward his thumb
THUMB_CURL = (0.0, 12.0, 12.0)
# His fingers close round her hand until they touch it (each joint stops at contact, up to its
# CURL_GRIP_HIS): curled by a fixed amount they went through it, their tips standing out of the
# back of her hand like stubs (the owner). Her hand as capsules: palm and fingers, radii in m.
GRASP_STEP = 5.0  # degrees per try
FINGER_RADIUS = {"leader": 0.009, "follower": 0.008}
PALM_RADIUS = 0.012  # her palm, wrist to each knuckle
FINGER_CLOSE = 1.0  # how much of the rest spread between the fingers is closed
HAND_DEPTH = 0.02  # the wrist bone sits this far off the partner's back when the palm is on it
WRIST_BEND = math.radians(55)  # the most the hand bends away from the forearm
# SOLVER 13.8: the palm's roll from one sample to the next takes the turn nearest the last one,
# never the way round past half a turn (the forearm then flipped 179 degrees in one sample, in
# forward_ochos' pivots), and never more than this either way (the forearm takes half of it).
ROLL_MAX = math.radians(210)
# ... and a resting hand's target, on the partner's body where it rests, moves at most this far
# and turns at most this much from one sample to the next, whichever rule placed it (sliding on
# the back, the give's track, the push out of the body, the pull into reach): a rule switching
# made the hand jump up to 89 degrees in one sample. Per count, from motion.yaml embrace
# (hold_shift, hold_turn) through poses.json; these when a poses file has none.
HOLD = {"shift": 0.45, "turn": 300.0}
# Out of reach (outside partner), his right hand slides along her back toward her left side, at
# most this far, before it would leave her back (SOLVER "Embrace"; embrace.hand_slide in params).
HAND_SLIDE = 0.15
ON_BACK = 0.02  # a hand counts as on her back within this of the surface
PROTRACT = 0.06  # how far a shoulder can come forward with its shoulder blade, m
# Arms keep clear of the partner's body by these radii, bone axis to skin (m), plus SKIN_GAP.
# The forearm tapers to the wrist, whose bone sits HAND_DEPTH off the back it lies on.
ARM_RADIUS = {"upper": 0.045, "fore": (0.035, 0.031, 0.026, 0.016)}
SKIN_GAP = 0.004
ARM_BONE = re.compile(r"^(upperarm|lowerarm|hand|thumb|index|middle|ring|pinky)")
CLEAR_STEP = 0.01  # each try moves the hand or elbow this far, m
# His right hand goes round her back toward her left side, with his elbow, when she turns away
# (ochos): held on her shoulder blade his arm would have to go through her (the owner: "the hand
# kind of moves from shoulder blade to almost elbow and back"). Each try turns it this far about
# her vertical axis, at most WRAP_TRIES times.
WRAP_STEP = math.radians(5)
# The bake's moves of a resting hand (her hand up, his hand round her), held for the whole clip.
HAND_KEYS = ("lift", "wrap")
HOLD_EVERY = 3  # pass 0 weighs every third sample
HOLD_SLACK = 0.002  # m a weighed sample: a smaller move within this of the best is kept
WRAP_TRIES = 12
CLEAR_TRIES = 14
CLEAR_SLACK = 0.005  # the least correction within this of the best gap is kept
CLEAR_SMOOTH = 0.25  # counts: corrections ease in and out over this much

# The embrace, built on the bodies (SPEC section 9: arms held to contact points on the partner).
# Every point is placed in the partner's chest frame (the upper spine's position and facing), so
# the frame turns with the chest, as it must in ochos and molinetes. Metres.
# His right hand: on her back, the wrist just to her left of the spine at the shoulder-blade tips,
# the fingers across toward her right shoulder blade; the elbow rounds past her left flank.
# 0.12, not 0.08: nearer his shoulder, so his arm bends and rounds her flank instead of
# cutting through it straight (forearm 9.5 cm into her in forward_ochos at 0.08, 5.4 at 0.12).
LEAD_HAND_LEFT = 0.12  # on her left shoulder blade, fingers to the spine
LEAD_HAND_UP = (
    0.16  # above her upper spine joint: at 0.02 the hand sat on her lower back (the owner)
)
LEAD_ELBOW_OUT = 0.07  # past her flank
LEAD_ELBOW_DOWN = 0.0  # level with the hand: the arm rounds, it does not hang
# Her left arm: over his right shoulder, the elbow resting on its front, the hand on his shoulder
# blade, the fingers toward his spine.
# Her left arm when poses.json does not say (motion.yaml embrace.her_left has the same).
# The embrace gives (SOLVER 13), when poses.json does not say (motion.yaml embrace.give_*).
GIVE = {
    "on": False,
    "from": 0.03,
    "speed": 0.6,
    "far_above_elbow": 0.05,
    "elbow_out": 0.12,
    "elbow_up": 0.08,
    "rule": "reach",
    "reach": {"lo": 0.55, "hi": 0.90},
    "return_facing": 10.0,
    "leave_facing": 20.0,
}
ARM_HELD = 0.25  # counts: the deepest an arm is into the partner for at least this long (13.4)
ARM_SPIKE = 0.05  # m: a single frame deeper than this is a warning (13.4)
ON_BACK_NEAR = 0.25  # m: a palm laid on the back lands this near the expected back, or missed
LAST: dict = {}  # the last embrace() call's choices, for --trace
# The clip's worst moment for a resting hand, for --worst-still: (count, what).
WORST: dict = {}
ON_BACK_MISSES = [0]  # palms that found no back and stayed at the expected point
TOP_NEAR = 0.15  # m: the top of his shoulder is this near his shoulder joint, or missed
GIVE_TRY = 0.02  # m of track between the places the reach rule tries (13.2)
GIVE_MOVE = 0.10  # m of track a hand may move from one sample to the next (13.1)
GIVE_SHORT_OF_SHOULDER = 0.08  # the back side of a track ends this far short of the far shoulder
GIVE_BACK_POINTS = 6  # surface points on the back side of a track
GIVE_SMOOTH = 0.15  # counts: the low-pass on where each hand is along its track
SQUARE = math.radians(3.0)  # chests this near face to face: the couple stands square

HER_LEFT = {
    "right": 0.08,
    "below": 0.05,
    "elbow_up": 0.07,
    "elbow_front": 0.07,
    "elbow_out": 0.0,
    "rest": 0.0,
    "lift_max": CLEAR_TRIES * CLEAR_STEP,
}
# The joined hands, palm to palm with the fingers up: palm centres this far apart (two hands'
# half thickness each), the wrists this far under the grip; hers sits a little higher.
JOINED_GAP = 0.045
JOINED_WRIST_DROP = 0.05
JOINED_HERS_UP = -0.02
# Their elbows hang down and out, a little behind the shoulder.
JOINED_ELBOW_OUT = 0.12
JOINED_ELBOW_DOWN = 0.30
JOINED_ELBOW_BACK = 0.05
CHECK_COUNT_SECONDS = 0.5
# The heads look past each other, each over the partner's right shoulder: the partner's eyes at
# least this far to the right of the line of sight (the owner: no staring into the face).
LOOK_PAST = math.radians(35)
HEAD_LIMIT = math.radians(75)  # the most a head turns from its chest
# The layout of <name>.anim.json. Raise it with every change to the document, together with
# MOTION_FORMAT in app/motion.js: a page still running older code then reloads instead of
# drawing the new files wrongly.
# 3: the chest point and yaw per role, for the lead marks (SPEC 9).
ANIM_FORMAT = 3
ANIM_STEP = 2  # the app's motion keeps every second sample: 15 a count, interpolated between
# Camera views: offset from the couple's midpoint (m), lens (mm), height looked at (m).
VIEWS = {
    "side": ((3.9, 1.3, 0.55), 38, 0.9),  # a little ahead: both dancers' feet show
    "other": ((-3.9, -1.3, 0.55), 38, 0.9),  # the same from the other side
    "embrace": ((1.2, 1.0, 0.1), 45, 1.3),  # arms and hands, close
    "embrace_other": ((-1.2, -1.0, 0.1), 45, 1.3),
    "top": ((0.0, -0.3, 3.6), 35, 0.0),  # straight down: arms, frame and feet at once
    "behind_leader": ((0.5, -3.4, 0.9), 40, 1.0),  # world axes: for a couple facing +Y
    "behind_follower": ((-0.5, 3.8, 0.9), 40, 1.0),
    "feet": ((1.7, 0.6, 0.25), 38, 0.15),  # low and close: steps, heels, crossings
    "feet_other": ((-1.7, -0.6, 0.25), 38, 0.15),
    "faces": ((1.1, 0.5, 0.0), 85, 1.55),  # head height, close: faces, eyes and where they look
    "faces_other": ((-1.1, -0.5, 0.0), 85, 1.55),
    # His right hand on her back, close, from behind her; her hair is hidden for it.
    "hand": ((0.35, 1.2, 0.05), 60, 1.2),
    # The joined hands, close, from outside them: the grip in front, the faces behind it.
    "grip": ((0.05, 0.75, 0.05), 50, None),
}
# Views that follow a point in the leader's chest frame (offset x forward, y left) instead of
# the midpoint in world axes: the joined hands, wherever the couple faces.
FOLLOW = {"grip": ("leader", "left")}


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


def tilt(m: Matrix, axis: Vector, angle: float) -> Matrix:
    """Turn ``m`` about ``axis`` through its head."""
    head = m.translation.copy()
    return (
        Matrix.Translation(head) @ Matrix.Rotation(angle, 4, axis) @ Matrix.Translation(-head) @ m
    )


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


def rotate_about(m: Matrix, axis: Vector, angle: float) -> Matrix:
    """Turn ``m`` about ``axis`` through its head."""
    head = m.translation.copy()
    turn = Matrix.Rotation(angle, 4, axis.normalized())
    return Matrix.Translation(head) @ turn @ Matrix.Translation(-head) @ m


def segment_gap(a0: Vector, a1: Vector, b0: Vector, b1: Vector) -> float:
    """The least distance between two segments."""
    d1, d2, r = a1 - a0, b1 - b0, a0 - b0
    a, e, f = d1.dot(d1), d2.dot(d2), d2.dot(r)
    if a < 1e-12 and e < 1e-12:
        return r.length
    if a < 1e-12:
        s, u = 0.0, min(max(f / e, 0.0), 1.0)
    else:
        c = d1.dot(r)
        if e < 1e-12:
            s, u = min(max(-c / a, 0.0), 1.0), 0.0
        else:
            b = d1.dot(d2)
            den = a * e - b * b
            s = min(max((b * f - c * e) / den, 0.0), 1.0) if den > 1e-12 else 0.0
            u = (b * s + f) / e
            if u < 0.0:
                s, u = min(max(-c / a, 0.0), 1.0), 0.0
            elif u > 1.0:
                s, u = min(max((b - c) / a, 0.0), 1.0), 1.0
    return ((a0 + d1 * s) - (b0 + d2 * u)).length


def nearest_roll(roll: float, prev: float | None, limit: float = ROLL_MAX) -> float:
    """``roll`` (radians, in -pi..pi) as the turn nearest ``prev``, the last sample's, held
    within ``limit`` either way."""
    if prev is None:
        return roll
    roll = prev + (roll - prev + math.pi) % (2 * math.pi) - math.pi
    return max(-limit, min(limit, roll))


def limit_shift(prev, new, most: float):
    """``new`` (a point) moved from ``prev`` by at most ``most``."""
    d = [n - p for n, p in zip(new, prev, strict=True)]
    length = math.sqrt(sum(c * c for c in d))
    if length <= most:
        return tuple(new)
    return tuple(p + c * most / length for p, c in zip(prev, d, strict=True))


def limit_turn(prev, new, most: float):
    """The unit direction ``new`` turned from ``prev`` by at most ``most`` radians (in the plane
    of the two; for opposite ones, in any plane holding ``prev``)."""

    def unit(v):
        n = math.sqrt(sum(c * c for c in v)) or 1.0
        return [c / n for c in v]

    a, b = unit(prev), unit(new)
    cos = max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b, strict=True))))
    angle = math.acos(cos)
    if angle <= most:
        return tuple(b)
    ortho = [y - cos * x for x, y in zip(a, b, strict=True)]
    if math.sqrt(sum(c * c for c in ortho)) < 1e-9:  # opposite: any direction across prev
        across = [0.0, 0.0, 1.0] if abs(a[2]) < 0.9 else [1.0, 0.0, 0.0]
        d = sum(x * y for x, y in zip(a, across, strict=True))
        ortho = [y - d * x for x, y in zip(a, across, strict=True)]
    ortho = unit(ortho)
    return tuple(math.cos(most) * x + math.sin(most) * o for x, o in zip(a, ortho, strict=True))


def steady_hold(prev, wrist, palm, fingers, body: Matrix, shift: float, turn: float):
    """A resting hand's (wrist, palm, fingers) held to ``shift`` and ``turn`` from ``prev``, the
    last sample's in the frame of ``body`` (the partner's bone the hand rests on). Returns the
    held target in the world and its value to pass as ``prev`` next time."""
    inv = body.inverted()
    rot = body.to_quaternion()
    local = (
        tuple(inv @ wrist),
        tuple(rot.inverted() @ palm),
        tuple(rot.inverted() @ fingers),
    )
    if prev is not None:
        local = (
            limit_shift(prev[0], local[0], shift),
            limit_turn(prev[1], local[1], turn),
            limit_turn(prev[2], local[2], turn),
        )
    return (body @ Vector(local[0]), rot @ Vector(local[1]), rot @ Vector(local[2])), local


def signed_angle(a: Vector, b: Vector, axis: Vector) -> float:
    """Angle from ``a`` to ``b`` about ``axis``, both projected onto the plane across it."""
    axis = axis.normalized()
    a = a - axis * a.dot(axis)
    b = b - axis * b.dot(axis)
    if a.length < 1e-6 or b.length < 1e-6:
        return 0.0
    return math.atan2(axis.dot(a.cross(b)), a.dot(b))


def wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


class Probe:
    """A dancer's outer surface (body and clothes, no hair), for placing hands on it and
    keeping the partner's arms out of it.

    The surface is the rest mesh. A query point is taken back to rest through the posed bone
    nearest to it, which follows the skinning closely enough on the torso and shoulders.
    """

    BONES = (
        "pelvis",
        "spine_01",
        "spine_02",
        "spine_03",
        "neck_01",
        "head",
        "clavicle_l",
        "clavicle_r",
    )

    def __init__(self, dancer: Dancer):
        from mathutils.bvhtree import BVHTree

        self.dancer = dancer
        depsgraph = bpy.context.evaluated_depsgraph_get()
        verts: list[Vector] = []
        faces: list[tuple[int, ...]] = []
        for obj in dancer.rig.children:
            if obj.type != "MESH" or obj.get("MhObjectType") not in ("Basemesh", "Clothes"):
                continue
            ev = obj.evaluated_get(depsgraph)
            mesh = ev.to_mesh()
            mw = ev.matrix_world
            names = {g.index: g.name for g in obj.vertex_groups}
            # The arms hang in the rest pose where the posed partner's arms and flanks go: leave
            # out every vertex that mostly follows an arm bone.
            arm = [
                bool(v.groups)
                and ARM_BONE.match(names.get(max(v.groups, key=lambda g: g.weight).group, ""))
                is not None
                for v in mesh.vertices
            ]
            base = len(verts)
            verts.extend(mw @ v.co for v in mesh.vertices)
            faces.extend(
                tuple(base + i for i in poly.vertices)
                for poly in mesh.polygons
                if not any(arm[i] for i in poly.vertices)
            )
            ev.to_mesh_clear()
        self.tree = BVHTree.FromPolygons(verts, faces)

    def _frame(self, posed: dict[str, Matrix], point: Vector) -> Matrix:
        """Rest-to-posed transform of the bone nearest to ``point``."""
        d = self.dancer
        best, best_m = math.inf, Matrix.Identity(4)
        for name in self.BONES:
            m = posed[name] if name in posed else d.carried(name, posed)
            delta = m @ d.rest[name].inverted()
            head = m.translation
            tail = delta @ d.tail[name]
            seg = tail - head
            k = 0.0 if seg.length_squared < 1e-12 else (point - head).dot(seg) / seg.length_squared
            dist = (point - (head + seg * min(max(k, 0.0), 1.0))).length
            if dist < best:
                best, best_m = dist, delta
        return best_m

    def signed(self, posed: dict[str, Matrix], point: Vector) -> float:
        """Distance from the surface, negative inside."""
        m = self._frame(posed, point)
        q = m.inverted() @ point
        loc, normal, _, dist = self.tree.find_nearest(q)
        if loc is None:
            return math.inf
        return dist if (q - loc).dot(normal) >= 0 else -dist

    def inside(self, posed: dict[str, Matrix], point: Vector) -> bool:
        """Whether ``point`` is inside the surface by the parity of ray crossings, in three
        directions, the majority deciding. The surface has holes where the arms are left out,
        so the sign of ``signed`` alone is not to be trusted far from it."""
        q = self._frame(posed, point).inverted() @ point
        votes = 0
        for direction in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))):
            crossings, origin = 0, q.copy()
            for _ in range(64):
                loc, *_ = self.tree.ray_cast(origin, direction, 4.0)
                if loc is None:
                    break
                crossings += 1
                origin = loc + direction * 1e-4
            votes += crossings % 2
        return votes >= 2

    def hit(
        self, posed: dict[str, Matrix], origin: Vector, direction: Vector, near: Vector
    ) -> tuple[Vector, Vector] | None:
        """Where a ray from ``origin`` first meets the surface, and the surface's outward
        normal there, posed as the bone near ``near``."""
        m = self._frame(posed, near)
        inv = m.inverted()
        d = (inv.to_3x3() @ direction).normalized()
        loc, normal, *_ = self.tree.ray_cast(inv @ origin, d, 2.0)
        if loc is None:
            return None
        if normal.dot(d) > 0:  # a face wound the other way: outward is against the ray
            normal = -normal
        return m @ loc, (m.to_3x3() @ normal).normalized()


class Dancer:
    def __init__(self, rig: bpy.types.Object, data: dict):
        self.rig = rig
        self.data = data
        self.role = rig["tango_role"]
        self.rolls: dict[str, float] = {}  # each hand's last palm roll (pose_hand, in order)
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
        self.tail = {b.name: rig.matrix_world @ b.tail_local for b in rig.data.bones}
        # The hand at rest: toward the knuckles, and out of the palm (index to pinky across the
        # knuckles, crossed with the fingers; a mirror image for the right hand).
        self.hand_rest = {}
        for s, sign in (("l", 1.0), ("r", -1.0)):
            wrist = h(f"hand_{s}")
            knuckles = h(f"middle_01_{s}") - wrist
            across = h(f"pinky_01_{s}") - h(f"index_01_{s}")
            self.hand_rest[s] = (
                knuckles.normalized(),
                (across.cross(knuckles) * sign).normalized(),
            )
        self.back_depth = self._back_depth()
        eyes = [o for o in rig.children if o.type == "MESH" and "high-poly" in o.name]
        pts = [o.matrix_world @ v.co for o in eyes for v in o.data.vertices]
        self.eyes_rest = sum(pts, Vector()) / len(pts) if pts else self.head_rest("head")
        self.probe = Probe(self)
        for pb in rig.pose.bones:
            pb.rotation_mode = "QUATERNION"
        self.last_q: dict[str, Quaternion] = {}

    def _back_depth(self) -> float:
        """How far the back of the torso (skin or clothes, not hair) lies behind the upper spine
        at rest, measured near the middle of the back, where the partner's hand goes."""
        spine = self.head_rest("spine_03")
        back = -self.forward
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depth = 0.0
        for obj in self.rig.children:
            if obj.type != "MESH" or obj.get("MhObjectType") not in ("Basemesh", "Clothes"):
                continue
            ev = obj.evaluated_get(depsgraph)
            mesh = ev.to_mesh()
            mw = ev.matrix_world
            for v in mesh.vertices:
                p = mw @ v.co - spine
                if abs(p.x) < 0.08 and -0.15 < p.z < 0.08:
                    depth = max(depth, p.dot(back))
            ev.to_mesh_clear()
        return depth

    def chest(self, posed: dict[str, Matrix]) -> tuple[Vector, Vector, Vector]:
        """The upper spine's position, facing and right, level with the floor."""
        name = "spine_03"
        turn = posed[name].to_3x3() @ self.rest[name].to_3x3().inverted()
        fwd = turn @ self.forward
        fwd.z = 0.0
        fwd.normalize()
        return posed[name].translation.copy(), fwd, fwd.cross(UP)

    @property
    def half_width(self) -> float:
        """Half the width of the ribcage, from the shoulder joints."""
        return 0.4 * (self.head_rest("upperarm_l") - self.head_rest("upperarm_r")).length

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
        # The lean (SOLVER 4.5): the torso inclines toward its chest yaw above the hip joints,
        # spread over the spine; the neck takes it back so the head stays level. The lead's
        # intention (SOLVER 4.8) is added to it as a vector: before a travelling step both
        # torsos incline a little toward where it goes.
        lean0 = d["lean"][k] if "lean" in d else 0.0
        cy = d["chest_yaw"][k]
        ix, iy = d["intent"][k] if "intent" in d else (0.0, 0.0)
        incline = Vector((lean0 * math.cos(cy) + ix, lean0 * math.sin(cy) + iy, 0.0))
        lean = incline.length
        toward = incline / lean if lean > 1e-9 else Vector((math.cos(cy), math.sin(cy), 0.0))
        axis = UP.cross(toward)
        for name in SPINE:
            m = twist(self.carried(name, posed), chest / len(SPINE))
            posed[name] = tilt(m, axis, lean / len(SPINE))
        head = wrap(d["head_yaw"][k] - d["chest_yaw"][k])
        for name in NECK:
            m = twist(self.carried(name, posed), head / len(NECK))
            posed[name] = tilt(m, axis, -lean / len(NECK))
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

    def gaze(self, posed: dict[str, Matrix]) -> tuple[Vector, Vector]:
        """Between the eyes, and the line of sight (the face looks along -Y at rest)."""
        delta = posed["head"] @ self.rest["head"].inverted()
        return delta @ self.eyes_rest, (delta.to_3x3() @ self.forward).normalized()

    def turn_head(self, posed: dict[str, Matrix], angle: float) -> None:
        """Turn the head further about the vertical, shared by the neck and the head."""
        neck, head = NECK
        old = posed[neck]
        posed[neck] = twist(old, angle / 2)
        posed[head] = twist(posed[neck] @ old.inverted() @ posed[head], angle / 2)

    def shoulder(self, side: str, posed: dict[str, Matrix]) -> Vector:
        return self.carried(f"upperarm_{ARMS[side]}", posed).translation.copy()

    def on_body(self, posed: dict[str, Matrix], point: Vector, bone: str = "spine_03") -> Vector:
        """A rest-pose point carried with the posed ``bone``: a fixed place on the body."""
        return posed[bone] @ (self.rest[bone].inverted() @ point)

    def shoulder_top(self, posed: dict[str, Matrix]) -> Vector:
        """Where a palm lies on top of the right shoulder: found once in the rest pose, a ray
        down a little inside the joint (outside it the surface leaves out the arm), and carried
        with the collarbone. Found again each frame, a miss now and then moved the point and her
        hand jumped 7 cm."""
        if getattr(self, "_top", None) is None:
            shoulder = self.head_rest("upperarm_r")
            right = self.forward.cross(UP)
            hit = self.probe.hit(self.rest, shoulder + UP * 0.4 - right * 0.03, -UP, shoulder)
            if hit is not None and (hit[0] - shoulder).length < TOP_NEAR:
                self._top = hit[0] + hit[1] * HAND_DEPTH
            else:
                self._top = shoulder + UP * (ARM_RADIUS["upper"] + HAND_DEPTH)
        return self.on_body(posed, self._top, "clavicle_r")

    def turned(self, posed: dict[str, Matrix], v: Vector, bone: str = "spine_03") -> Vector:
        """A rest-pose direction turned with the posed ``bone``."""
        return posed[bone].to_3x3() @ (self.rest[bone].to_3x3().inverted() @ v)

    def reach(self, side: str) -> float:
        return 0.97 * sum(self.lengths[f"arm_{ARMS[side]}"])

    def palm(self, side: str, posed: dict[str, Matrix]) -> Vector:
        """The posed hand's palm normal (out of the palm)."""
        s = ARMS[side]
        name = f"hand_{s}"
        turn = posed[name].to_3x3() @ self.rest[name].to_3x3().inverted()
        return turn @ self.hand_rest[s][1]

    def pose_hand(
        self,
        side: str,
        posed: dict[str, Matrix],
        palm: Vector,
        fingers: Vector,
        curl: tuple[float, float, float],
        against: list[tuple[Vector, Vector, float]] | None = None,
    ) -> None:
        """Turn the hand so its palm faces ``palm``, sharing the turn with the forearm, point the
        fingers along ``fingers`` as far as the wrist bends, and curl them (round the capsules
        ``against``, if given, stopping where they touch)."""
        s = ARMS[side]
        lower, hand = f"lowerarm_{s}", f"hand_{s}"
        knuckles0, palm0 = self.hand_rest[s]
        elbow = posed[lower].translation
        carried = self.carried(hand, posed)
        axis = (carried.translation - elbow).normalized()
        turn = carried.to_3x3() @ self.rest[hand].to_3x3().inverted()
        raw = signed_angle(turn @ palm0, palm, axis)
        roll = nearest_roll(raw, self.rolls.get(side))
        self.rolls[side] = roll
        # Half the turn in the forearm, so the wrist does not wring.
        posed[lower] = rotate_about(posed[lower], axis, roll / 2)
        carried = self.carried(hand, posed)
        turn = carried.to_3x3() @ self.rest[hand].to_3x3().inverted()
        point = fingers.normalized()
        bend = axis.angle(point, 0.0)
        if bend > WRIST_BEND:
            point = axis.slerp(point, WRIST_BEND / bend)
        posed[hand] = aim(carried, turn @ knuckles0, turn @ palm0, point, palm)
        palm = self.palm(side, posed)  # as placed, made square to the fingers
        self._close_fingers(s, posed)
        for finger in FINGERS:
            for j, angle in enumerate(curl, start=1):
                self._curl(f"{finger}_0{j}_{s}", posed, palm, angle, against)
        for j, angle in enumerate(THUMB_CURL, start=1):
            self._curl(f"thumb_0{j}_{s}", posed, palm, angle)

    def _close_fingers(self, s: str, posed: dict[str, Matrix]) -> None:
        """Draw the fingers toward the middle one: the rest pose spreads them like a fan."""

        def along(name: str, m: Matrix) -> Vector:
            turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
            return turn @ (self.tail[name] - self.rest[name].translation)

        middle = along(f"middle_01_{s}", self.carried(f"middle_01_{s}", posed))
        for finger in ("index", "ring", "pinky"):
            name = f"{finger}_01_{s}"
            m = self.carried(name, posed)
            d = along(name, m)
            axis = d.cross(middle)
            if axis.length > 1e-9:
                posed[name] = rotate_about(m, axis, FINGER_CLOSE * d.angle(middle, 0.0))

    def _curl(
        self,
        name: str,
        posed: dict[str, Matrix],
        palm: Vector,
        degrees: float,
        against: list[tuple[Vector, Vector, float]] | None = None,
    ) -> None:
        """Curl a finger bone toward the palm by ``degrees``; with capsules to close
        ``against``, only as far as it goes without entering one of them."""
        m = self.carried(name, posed)
        turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
        along = turn @ (self.tail[name] - self.rest[name].translation)
        bend = along.cross(palm)  # turning about it moves the tip toward the palm
        if bend.length < 1e-9:
            posed[name] = m
            return
        if not against:
            posed[name] = rotate_about(m, bend, math.radians(degrees))
            return
        mine = FINGER_RADIUS[self.role]
        head = m.translation

        def clear(angle: float) -> bool:
            tip = head + Matrix.Rotation(angle, 3, bend.normalized()) @ along
            return all(segment_gap(head, tip, a, b) >= mine + r for a, b, r in against)

        best = 0.0
        steps = max(1, round(degrees / GRASP_STEP))
        for i in range(1, steps + 1):
            angle = math.radians(degrees * i / steps)
            if not clear(angle):
                break
            best = angle
        posed[name] = rotate_about(m, bend, best)

    def capsules(self, side: str, posed: dict[str, Matrix]) -> list[tuple[Vector, Vector, float]]:
        """A posed hand as capsules (from, to, radius): the palm from the wrist to each
        knuckle, and every finger and thumb bone."""
        s = ARMS[side]
        wrist = posed[f"hand_{s}"].translation
        out = []
        for finger in FINGERS:
            out.append((wrist, posed[f"{finger}_01_{s}"].translation, PALM_RADIUS))
        for finger in (*FINGERS, "thumb"):
            for j in (1, 2, 3):
                name = f"{finger}_0{j}_{s}"
                m = posed[name]
                turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
                tip = m.translation + turn @ (self.tail[name] - self.rest[name].translation)
                out.append((m.translation.copy(), tip, FINGER_RADIUS[self.role]))
        return out

    def protract(self, s: str, posed: dict[str, Matrix], target: Vector) -> None:
        """Bring the shoulder toward a wrist target out of the arm's reach, turning the clavicle
        (the shoulder blade comes forward in an embrace), by at most PROTRACT."""
        name = f"clavicle_{s}"
        reach = self.reach(ARMS_BY_SIDE[s])
        clav = posed[name] if name in posed else self.carried(name, posed)
        head = clav.translation.copy()
        shoulder = self.carried(f"upperarm_{s}", {**posed, name: clav}).translation
        if (target - shoulder).length <= reach:
            return
        arm = shoulder - head
        axis = arm.cross(target - head)
        if axis.length < 1e-9 or arm.length < 1e-6:
            return
        best = clav
        for i in range(1, 9):
            angle = 2 * math.asin(min(1.0, PROTRACT * i / 8 / (2 * arm.length)))
            turned = rotate_about(clav, axis, angle)
            best = turned
            moved = self.carried(f"upperarm_{s}", {**posed, name: turned}).translation
            if (target - moved).length <= reach:
                break
        posed[name] = best

    def pose_arms(
        self,
        posed: dict[str, Matrix],
        fwd: Vector,
        targets: dict[str, Vector],
        elbows: dict[str, Vector],
    ) -> None:
        """Both arms as two-bone chains: the wrist on its target, the elbow toward its point."""
        for side, s in ARMS.items():
            target = targets[side]
            pole_point = elbows[side]
            self.protract(s, posed, target)
            upper = self.carried(f"upperarm_{s}", posed)
            shoulder = upper.translation.copy()
            l1, l2 = self.lengths[f"arm_{s}"]
            pole = pole_point - shoulder
            elbow = knee_point(shoulder, target, l1, l2, pole)
            back = -fwd  # an elbow at rest points back
            rest_dir = self.head_rest(f"lowerarm_{s}") - self.head_rest(f"upperarm_{s}")
            carried_dir = upper.to_3x3() @ self.rest[f"upperarm_{s}"].to_3x3().inverted() @ rest_dir
            # The point of the elbow faces away from the forearm. The pole only says where the
            # elbow goes: it lies along the upper arm, so it cannot set the arm's roll (it rolled
            # the upper arm up to 178 degrees and the elbow bent against its own skin).
            up_dir = (elbow - shoulder).normalized()
            fore = target - elbow
            point = -(fore - up_dir * fore.dot(up_dir))
            if point.length < 0.05 * fore.length:
                point = pole  # the arm is straight: no bend to read the roll from
            posed[f"upperarm_{s}"] = aim(upper, carried_dir, back, elbow - shoulder, point)
            lower = self.carried(f"lowerarm_{s}", posed)
            rest_dir = self.head_rest(f"hand_{s}") - self.head_rest(f"lowerarm_{s}")
            carried_dir = lower.to_3x3() @ self.rest[f"lowerarm_{s}"].to_3x3().inverted() @ rest_dir
            # The elbow is a hinge: the forearm turns only about it, the least turn that points
            # it at the wrist. Aiming it with the pole for its roll, as the upper arm is, rolled
            # it by anything up to half a turn: the pole lies along the arm there, and a forearm
            # twisted 175 degrees against the upper arm pinched the elbow (the owner).
            turn = carried_dir.rotation_difference(target - elbow).to_matrix().to_4x4()
            moved = turn @ Matrix.Translation(-lower.translation) @ lower
            moved.translation = lower.translation
            posed[f"lowerarm_{s}"] = moved

    def arm_points(self, s: str, posed: dict[str, Matrix]) -> list[tuple[Vector, float]]:
        """Points along a posed arm with their radii: four on the upper arm, four on the forearm."""
        shoulder = posed[f"upperarm_{s}"].translation
        elbow = posed[f"lowerarm_{s}"].translation
        wrist = self.carried(f"hand_{s}", posed).translation
        pts = [(shoulder.lerp(elbow, k), ARM_RADIUS["upper"]) for k in (0.4, 0.6, 0.8, 1.0)]
        fore = zip((0.25, 0.5, 0.75, 1.0), ARM_RADIUS["fore"], strict=True)
        return pts + [(elbow.lerp(wrist, k), r) for k, r in fore]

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


class Recorder:
    """The baked motion for the app (``<name>.anim.json``): every ANIM_STEP-th sample, each posed
    bone's world rotation relative to its rest (a quaternion in Blender's Z-up world) and the
    pelvis position. The app turns these into local rotations on its own copy of the rigs, so it
    does not depend on how the exporter orients bones."""

    def __init__(self) -> None:
        self.bones: dict[str, list[str]] = {}
        self.rot: dict[str, list[int]] = {}
        self.pelvis: dict[str, list[float]] = {}
        self.last: dict[tuple[str, str], Quaternion] = {}

    def add(self, role: str, dancer: Dancer, posed: dict[str, Matrix]) -> None:
        names = self.bones.setdefault(role, list(posed))
        if list(posed) != names:
            raise RuntimeError(f"{role}: the posed bones changed between samples")
        rot = self.rot.setdefault(role, [])
        for name in names:
            now = posed[name].to_3x3().normalized()
            rest = dancer.rest[name].to_3x3().normalized()
            q = (now @ rest.inverted()).to_quaternion()
            last = self.last.get((role, name))
            if last is not None and q.dot(last) < 0:
                q.negate()  # the same hemisphere as the sample before: interpolation stays short
            self.last[(role, name)] = q
            rot += [round(max(-1.0, min(1.0, c)) * 32767) for c in (q.w, q.x, q.y, q.z)]
        self.pelvis.setdefault(role, []).extend(posed["pelvis"].translation)

    def document(self, poses: dict) -> dict:
        import array

        def b64(kind: str, values: list) -> str:
            return base64.b64encode(array.array(kind, values).tobytes()).decode("ascii")

        frames = len(self.pelvis["leader"]) // 3
        feet, chest = {}, {}
        for role in ("leader", "follower"):
            # The upper-spine point on the floor and the chest's facing (SPEC 9, "Showing the
            # lead": the chest bars and the lead arrow are drawn from it).
            d = poses[role]
            rows = range(0, poses["samples"], ANIM_STEP)
            spine = d["spine"] if "spine" in d else [p[:2] for p in d["pelvis"]]
            chest[role] = b64("f", [v for k in rows for v in (*spine[k][:2], d["chest_yaw"][k])])
            feet[role] = {}
            for foot, f in poses[role]["feet"].items():
                rows = range(0, poses["samples"], ANIM_STEP)
                flat = []
                for k in rows:
                    flat += [f["ball"][k][0], f["ball"][k][1], f["yaw"][k], float(f["contact"][k])]
                feet[role][foot] = b64("f", flat)
        return {
            "format": ANIM_FORMAT,
            "units": "Blender world: metres, Z up, line of dance +Y; rotations w,x,y,z int16/32767",
            "samples_per_count": poses["samples_per_count"] / ANIM_STEP,
            "u0": poses["u0"],
            "frames": frames,
            "loop": poses["loop"],
            "roles": {
                role: {
                    "bones": self.bones[role],
                    "rot": b64("h", self.rot[role]),
                    "pelvis": b64("f", self.pelvis[role]),
                    "feet": feet[role],
                    "yaw": b64("f", poses[role]["heading"][::ANIM_STEP]),
                    "chest": chest[role],
                }
                for role in ("leader", "follower")
            },
        }


def bake(
    poses: dict, metrics: dict, recorder: Recorder | None = None, trace: bool = False
) -> tuple[int, dict]:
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
    her_left = poses.get("her_left")  # not `her`: that is her arm's clearance below
    her_cfg = {**HER_LEFT, **(her_left or {})}
    her_rest = her_cfg["rest"]
    lift_tries = min(CLEAR_TRIES, round(her_cfg["lift_max"] / CLEAR_STEP))
    print(f"NOTE back depth leader {lead.back_depth:.3f} m, follower {foll.back_depth:.3f} m")
    short = {"leader": 0.0, "follower": 0.0}
    worst: dict = {"her arm": 0.0, "his arm": 0.0, "her part": "-", "his part": "-"}
    keys = ("lift", "front", "out", "wrap")
    give_cfg = {**GIVE, **(poses.get("give") or {})}
    if give_cfg["on"]:
        gives, give_peak = embrace_gives(lead, foll, n, spc, her_left, give_cfg)
    else:
        gives = [{"his": 0.0, "her": 0.0}] * n
        give_peak = {"his": (0.0, 0, 0.0, 0), "her": (0.0, 0, 0.0, 0)}

    def gap_of(k: int, trial: dict, arm: str) -> float:
        lp, lf = lead.pose_body(k)
        fp, ff = foll.pose_body(k)
        joined = Vector(lead.data["hands"]["left"][k])
        lt, le, ft, fe = embrace(
            lead, lp, foll, fp, short, joined, trial, her_left, gives[k], None, give_cfg
        )
        lead.pose_arms(lp, lf, lt, le)
        foll.pose_arms(fp, ff, ft, fe)
        if arm == "her":  # resting on him up to `rest` deep counts as clear
            return clearance(foll.arm_points("l", fp), lead.probe, lp)[0] + her_rest
        return clearance(lead.arm_points("r", lp), foll.probe, fp)[0]

    # Pass 0: the one place each resting hand keeps for the clip (her hand up, his hand round
    # her): the amount that keeps that arm least deep in the partner over the clip, the least
    # of those within HOLD_SLACK. Not the most any frame needs: further round her is not always
    # clearer, and it put his forearm into her flank in other frames.
    held = dict.fromkeys(keys, 0.0)
    sampled = range(0, n, HOLD_EVERY)
    for key_, arm, tries, step in (
        ("lift", "her", lift_tries, CLEAR_STEP),
        ("wrap", "his", WRAP_TRIES, WRAP_STEP),
    ):
        cost = [
            sum(max(-gap_of(k, {**held, key_: i * step}, arm), 0.0) for k in sampled)
            for i in range(tries + 1)
        ]
        best = min(cost)
        held[key_] = (
            next(i for i, c in enumerate(cost) if c <= best + HOLD_SLACK * len(sampled)) * step
        )
    # Pass 1: how far each frame must move her elbow and his elbow so that her forearm over his
    # shoulder and his arm round her flank stay out of the partner, the hands where pass 0 put
    # them.
    need = {key_: [0.0] * n for key_ in keys}
    for k in range(n):
        lp0, lf = lead.pose_body(k)
        fp0, ff = foll.pose_body(k)
        joined = Vector(lead.data["hands"]["left"][k])
        adjust = dict(held)
        # Every amount is tried, and the least that comes within CLEAR_SLACK of the best is
        # kept: the probe's last centimetres need not clear, and moving a hand or an elbow further
        # than that buys nothing but a strange hold. Her hand rises, then her elbow comes forward
        # over his shoulder; his hand goes round her back, then his elbow goes out.
        for key_, arm, tries, step in (
            ("front", "her", CLEAR_TRIES, CLEAR_STEP),
            ("out", "his", CLEAR_TRIES, CLEAR_STEP),
        ):
            tried = []
            for i in range(tries + 1):
                trial = {**adjust, key_: i * step}
                lp, fp = dict(lp0), dict(fp0)
                lt, le, ft, fe = embrace(
                    lead, lp, foll, fp, short, joined, trial, her_left, gives[k], None, give_cfg
                )
                lead.pose_arms(lp, lf, lt, le)
                foll.pose_arms(fp, ff, ft, fe)
                if arm == "her":  # resting on him up to `rest` deep counts as clear
                    gap = clearance(foll.arm_points("l", fp), lead.probe, lp)[0] + her_rest
                else:
                    gap = clearance(lead.arm_points("r", lp), foll.probe, fp)[0]
                tried.append(gap)
                if gap >= 0:
                    break
            best = max(tried)
            adjust[key_] = next(i for i, g in enumerate(tried) if g >= best - CLEAR_SLACK) * step
        for key_ in keys:
            need[key_][k] = adjust[key_]
    # In time: never less than a frame needs, without steps (a 1 cm step a frame is a jump).
    # The elbows follow what each frame needs; a resting hand does not: it takes the one place
    # the whole clip needs and stays there. Moved frame by frame it strokes the partner's back
    # (the owner).
    smooth = {key_: settle(need[key_], int(CLEAR_SMOOTH * spc)) for key_ in keys}
    for key_ in HAND_KEYS:
        smooth[key_] = [held[key_]] * n
    moved = {key_: max(smooth[key_], default=0.0) for key_ in keys}
    # Pass 2: the pose.
    depth: dict[str, list[float]] = {"her": [], "his": []}
    steady: dict[str, tuple] = {}
    hold = {**HOLD, **(poses.get("hold") or {})}
    for k in range(n):
        lp, lf = lead.pose_body(k)
        fp, ff = foll.pose_body(k)
        joined = Vector(lead.data["hands"]["left"][k])
        adjust = {key_: smooth[key_][k] for key_ in keys}
        look_past(lead, lp, foll, fp)
        lt, le, ft, fe = embrace(
            lead, lp, foll, fp, short, joined, adjust, her_left, gives[k], None, give_cfg
        )
        # SOLVER 13.8: each resting hand's target, steady on the body it rests on.
        for key_, t_, side_, body_ in (("his", lt, "right", fp), ("her", ft, "left", lp)):
            palm_, fingers_, curl_ = t_["hold"][side_]
            (t_[side_], palm_, fingers_), steady[key_] = steady_hold(
                steady.get(key_),
                t_[side_],
                palm_,
                fingers_,
                body_["spine_03"],
                hold["shift"] / spc,
                math.radians(hold["turn"]) / spc,
            )
            t_["hold"][side_] = (palm_, fingers_, curl_)
        lead.pose_arms(lp, lf, lt, le)
        foll.pose_arms(fp, ff, ft, fe)
        her = clearance(foll.arm_points("l", fp), lead.probe, lp)
        his = clearance(lead.arm_points("r", lp), foll.probe, fp)
        depth["her"].append(max(-her[0], 0.0))
        depth["his"].append(max(-his[0], 0.0))
        count = poses["u0"] + k / spc
        if her[0] < worst["her arm"]:
            worst["her arm"], worst["her part"] = her[0], f"{her[1]}, count {count:.2f}"
        if his[0] < worst["his arm"]:
            worst["his arm"], worst["his part"] = his[0], f"{his[1]}, count {count:.2f}"
        if trace and k % max(1, round(spc / 4)) == 0:
            moves = " ".join(f"{key_} {adjust[key_]:.2f}" for key_ in keys)
            # Each resting hand's target and where the arm put it, on the partner's upper back
            # (cm across, along the spine): a resting hand should stay put.
            spots = []
            for who, tgt, mine, theirs, posed_mine, s_ in (
                ("his", lt["right"], lead, fp, lp, "r"),
                ("her", ft["left"], foll, lp, fp, "l"),
            ):
                frame = theirs["spine_03"].inverted()
                a, b = frame @ tgt, frame @ mine.carried(f"hand_{s_}", posed_mine).translation
                spots.append(
                    f"{who} target {a.x * 100:+.1f},{a.y * 100:+.1f} hand "
                    f"{b.x * 100:+.1f},{b.y * 100:+.1f}"
                )
            moves += "; " + "; ".join(spots)
            moves += f"; her push {LAST['her push'] * 100:.1f} cm"
            facing = math.degrees(
                math.acos(min(1.0, max(-1.0, lead.chest(lp)[1].dot(-foll.chest(fp)[1]))))
            )
            print(
                f"NOTE trace count {count:6.2f}: facing {facing:4.1f} deg; give his "
                f"{gives[k]['his']:+.2f} her "
                f"{gives[k]['her']:+.2f}; gap her {her[0] * 100:5.1f} cm ({her[1]}), his "
                f"{his[0] * 100:5.1f} cm ({his[1]}); {moves}"
            )
            if k in REACH:
                print(
                    "NOTE trace   reach (share of the arm) at home / back end / arm end: "
                    + "; ".join(
                        f"{who} " + " / ".join(f"{v:.2f}" for v in REACH[k][who])
                        for who in ("his", "her")
                    )
                )
        # Her right hand before his left: his fingers close round it.
        for side, dancer, posed, hand in (
            ("right", lead, lp, lt),
            ("left", foll, fp, ft),
            ("right", foll, fp, ft),
            ("left", lead, lp, lt),
        ):
            palm, fingers, curl = hand["hold"][side]
            against = foll.capsules("right", fp) if dancer is lead and side == "left" else None
            dancer.pose_hand(side, posed, palm, fingers, curl, against)
        lead.key(lp, k)
        foll.key(fp, k)
        if recorder is not None and k % ANIM_STEP == 0:
            recorder.add("leader", lead, lp)
            recorder.add("follower", foll, fp)
    print(
        f"NOTE embrace hands moved to stay in reach by up to {short['leader']:.3f} m (his right), "
        f"{short['follower']:.3f} m (her left)"
    )
    u0 = poses["u0"]
    if give_cfg["on"] and give_cfg["rule"] == "reach":
        for who, name in (("his", "his right hand"), ("her", "her left hand")):
            found, side = HOMES[who]
            legs = ", ".join(f"{d * 100:.0f}" for d in TRACK_LEGS[who])
            print(
                f"NOTE {name} home: {found * 100:.0f} cm from the wished point along the arm "
                f"side (t {found / max(side, 1e-6):+.2f}; the track's legs, back end to arm end: "
                f"{legs} cm)"
            )
            if found > GIVE_HOME_WARN:
                print(
                    f"NOTE warn: {name} home is {found * 100:.0f} cm from the wished point "
                    "(embrace values to look at, SOLVER 13.3)"
                )
    print(
        "NOTE the embrace gives (SOLVER 13), furthest along the track each way: his hand "
        + give_range(give_peak["his"], u0, spc)
        + ", hers "
        + give_range(give_peak["her"], u0, spc)
    )
    if ON_BACK_MISSES[0]:
        print(
            f"NOTE warn: {ON_BACK_MISSES[0]} times a hand found no back where it was put and "
            "stayed at the expected point (a hand point off the partner's back?)"
        )
    for who, name in (("her", "her left"), ("his", "his right")):
        long_, held = arm_into(depth[who], spc)
        print(
            f"NOTE arm in time, {name}: {long_:.2f} counts more than {ARM_INTO * 100:.0f} cm into "
            f"the partner; deepest held {ARM_HELD:g} counts {held * 100:.1f} cm"
        )
        worst_frame = max(depth[who], default=0.0)
        if worst_frame > ARM_SPIKE:
            print(
                f"NOTE warn: {name} arm {worst_frame * 100:.1f} cm into the partner for a moment "
                "(SOLVER 13.4: the time and the held depth decide, not this frame)"
            )
    print(
        f"NOTE arms into the partner, worst left: her left {-worst['her arm'] * 100:.1f} cm "
        f"({worst['her part']}), his right {-worst['his arm'] * 100:.1f} cm ({worst['his part']}); "
        f"moved up to: her hand up "
        f"{moved['lift']:.2f} m, her elbow forward {moved['front']:.2f} m, "
        f"his elbow out {moved['out']:.2f} m, his hand round her back "
        f"{math.degrees(moved['wrap']):.0f} deg"
    )
    print(
        f"NOTE his right hand slides along her back up to {short.get('slide', 0):.3f} m "
        f"(limit {HAND_SLIDE:.2f}); off her back up to {max(short.get('off_back', 0), 0):.3f} m"
    )
    for who, key_ in (("her left", "her"), ("his right", "his")):
        if -worst[f"{key_} arm"] > ARM_INTO:
            print(
                f"NOTE warn: {who} arm {-worst[f'{key_} arm'] * 100:.1f} cm into the partner "
                f"({worst[f'{key_} part']}; over {ARM_INTO * 100:.0f} cm)"
            )
    if short.get("off_back", 0) > ON_BACK:
        print(
            f"NOTE warn: his right hand leaves her back by up to {short['off_back']:.3f} m "
            f"(more than {ON_BACK:.2f}; the slide stops at {HAND_SLIDE:.2f} m)"
        )
    print(
        f"NOTE his right arm reaches {lead.reach('right'):.3f} m; her back needs up to "
        f"{short.get('need_leader', 0):.3f} m; upper spines up to "
        f"{short.get('chest_gap', 0):.3f} m apart"
    )
    return n, dancers


# What a person sees at once, measured on the baked frames (the owner's review, 2026-12-06: a
# pinched elbow, the hand on her lower back, fingers off it, eyes staring into the partner's).
# A pinched joint: its ring of skin (vertices weighted to both bones) drawn in toward the joint,
# on average, below this share of its rest distance. A fold inside a bent joint does not do that.
# Measured: the squashed elbow of the owner's review 45 %; good bends 80 % and up, her left arm
# folded over his shoulder 53 %. The shoulder ring does not tell them apart (the squashed arm
# 67 %, her raised one 50 %, both looking as they should at the shoulder): printed, not judged.
PINCH = {"elbow": 0.5, "wrist": 0.6, "knee": 0.6, "ankle": 0.6}
JOINTS = {  # the ring of a joint: weighted to both bones; the joint is the second bone's head
    "elbow": ("upperarm", "lowerarm"),
    "wrist": ("lowerarm", "hand"),
    "knee": ("thigh", "calf"),
    "ankle": ("calf", "foot"),
    "shoulder": ("clavicle", "upperarm"),
}
RING_WEIGHT = 0.25  # a vertex belongs to a ring with at least this weight on each bone
FINGER_OFF = 0.03  # a fingertip of a hand on the partner's back further off it than this, m
FINGER_IN = 0.015  # ... or further into the partner than this, m
# A resting hand on the partner's back, measured in the partner's upper-back (spine_03) frame: it
# should stay put, not stroke. A swing is a change of direction along the spine of more than
# HAND_SWING; more than HAND_SWINGS of them, or a range along the spine over HAND_RANGE, warn.
HAND_SWING = 0.015  # a hand rocking less than this on the skin moves with the body
HAND_SWINGS = 2
HAND_RANGE = 0.04
GAZE_PITCH = (-12.0, 6.0)  # the line of sight, degrees from level
GAZE_CHEST = 30.0  # the least angle between the line of sight and the partner's chest, degrees
GAZE_HEAD = 30.0  # ...and the partner's eyes: looking past them (LOOK_PAST, less slack)
QUALITY_EVERY = 3  # every third sample is measured
ARM_INTO = 0.02  # an embracing arm deeper than this in the partner, m (warning)
HEAD_INTO = 0.01  # a head (or her hair) inside the partner's head or body deeper than this, m
HEAD_EVERY = 6  # every sixth vertex of a head or hair is measured


def _coords(obj, depsgraph):
    import numpy as np

    ev = obj.evaluated_get(depsgraph)
    mesh = ev.to_mesh()
    co = np.empty(len(mesh.vertices) * 3)
    mesh.vertices.foreach_get("co", co)
    ev.to_mesh_clear()
    mw = np.array(obj.matrix_world)
    co = co.reshape(-1, 3)
    return co @ mw[:3, :3].T + mw[:3, 3]


def quality(dancers: dict, poses: dict) -> list[str]:
    """Measure the baked motion as it looks: pinched skin at the joints, the fingertips of the
    hand on the partner's back, and where each dancer looks. Prints a NOTE per measure; returns
    the warnings (also printed, as "NOTE warn: ...")."""
    frames = list(range(0, poses["samples"], QUALITY_EVERY))
    body, rings = {}, {}
    for d in dancers.values():
        d.rig.data.pose_position = "REST"
    depsgraph = bpy.context.evaluated_depsgraph_get()
    depsgraph.update()
    for role, d in dancers.items():
        # Skin and clothes: the body is masked under the clothes, so a sleeve carries the elbow.
        body[role] = [
            o
            for o in d.rig.children
            if o.type == "MESH" and o.get("MhObjectType") in ("Basemesh", "Clothes")
        ]
        rings[role] = []
        for obj in body[role]:
            rings[role] += _rings(d, obj, depsgraph)
    heads = {role: _heads(d, depsgraph) for role, d in dancers.items()}
    for d in dancers.values():
        d.rig.data.pose_position = "POSE"
    return _quality_frames(dancers, poses, frames, body, rings, heads)


def _heads(d, depsgraph) -> list:
    """The vertices of the head (skin mostly on the head bone) and of the hair, every
    HEAD_EVERY-th: (mesh, indices)."""
    import numpy as np

    out = []
    for obj in d.rig.children:
        kind = obj.get("MhObjectType")
        if obj.type != "MESH" or kind not in ("Basemesh", "Hair"):
            continue
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        if kind == "Hair":
            idx = list(range(len(mesh.vertices)))
        else:
            head = obj.vertex_groups.get("head")
            idx = [
                v.index
                for v in mesh.vertices
                if head is not None
                and v.groups
                and max(v.groups, key=lambda g: g.weight).group == head.index
            ]
        ev.to_mesh_clear()
        if idx:
            out.append((obj, np.array(idx[::HEAD_EVERY], dtype=np.int64)))
    return out


def _rings(d, obj, depsgraph) -> list:
    """Each joint's ring of vertices on one mesh: (name, joint bone, mesh, indices, rest
    distance)."""
    import numpy as np

    co = _coords(obj, depsgraph)
    groups = {g.name: g.index for g in obj.vertex_groups}
    ev = obj.evaluated_get(depsgraph)  # the helpers are masked out: index as drawn
    mesh = ev.to_mesh()
    weights = [{g.group: g.weight for g in v.groups} for v in mesh.vertices]
    ev.to_mesh_clear()
    out = []
    for joint, (a, b) in JOINTS.items():
        for s, side in (("l", "left"), ("r", "right")):
            ga, gb = groups.get(f"{a}_{s}"), groups.get(f"{b}_{s}")
            if ga is None or gb is None:
                continue
            idx = np.array(
                [
                    i
                    for i, w in enumerate(weights)
                    if w.get(ga, 0.0) >= RING_WEIGHT and w.get(gb, 0.0) >= RING_WEIGHT
                ],
                dtype=np.int64,
            )
            if len(idx) < 6:
                continue
            centre = np.array(d.rest[f"{b}_{s}"].translation)
            rest_r = float(np.linalg.norm(co[idx] - centre, axis=1).mean())
            out.append((f"{side} {joint}", f"{b}_{s}", obj, idx, rest_r))
    return out


def _bend_twist(d, posed: dict[str, Matrix], bone: str) -> tuple[float, float]:
    """A joint's bend (degrees between the two bones) and twist (degrees the second bone turns
    about its own axis against the first, from rest): what pinches a ring of skin."""
    parent = d.rig.pose.bones[bone].parent.name
    pa, pb = posed[parent].to_3x3(), posed[bone].to_3x3()
    ra, rb = d.rest[parent].to_3x3(), d.rest[bone].to_3x3()
    delta = (ra.inverted() @ rb).inverted() @ (pa.inverted() @ pb)
    q = delta.to_quaternion()
    twist = math.degrees(2.0 * math.atan2(q.y, q.w))
    twist = (twist + 180.0) % 360.0 - 180.0
    bend = math.degrees((pa @ Vector((0, 1, 0))).angle(pb @ Vector((0, 1, 0)), 0.0))
    return bend, twist


def hand_moves(path: list[tuple[float, Vector]]) -> tuple[float, float, list[float]]:
    """A hand's range along the partner's spine (the bone's y) and across it (x), and the
    counts where it turns back along the spine after going more than HAND_SWING one way."""
    if not path:
        return 0.0, 0.0, []
    ys = [p.y for _, p in path]
    xs = [p.x for _, p in path]
    swings: list[float] = []
    low = high = extreme = ys[0]
    direction = 0  # +1 going up the spine, -1 down, 0 not yet moved HAND_SWING
    for (count, _), y in zip(path, ys, strict=True):
        if direction == 0:
            low, high = min(low, y), max(high, y)
            if y > low + HAND_SWING:
                direction, extreme = 1, y
            elif y < high - HAND_SWING:
                direction, extreme = -1, y
        elif (y - extreme) * direction > 0:
            extreme = y
        elif (extreme - y) * direction > HAND_SWING:
            swings.append(count)
            direction, extreme = -direction, y
    return max(ys) - min(ys), max(xs) - min(xs), swings


def _quality_frames(dancers, poses, frames, body, rings, heads) -> list[str]:
    import numpy as np

    scene = bpy.context.scene
    spc = poses["samples_per_count"]
    pinch = {role: {} for role in dancers}  # ring -> (share of rest, count)
    finger = {role: (-math.inf, "-", 0.0) for role in dancers}
    finger_in = {role: (0.0, "-", 0.0) for role in dancers}  # deepest inside the partner
    hand_path = {role: [] for role in dancers}  # (count, hand in the partner's spine_03 frame)
    pitch = {role: [math.inf, -math.inf] for role in dancers}
    chest = {role: (180.0, 0.0) for role in dancers}
    face = {role: (180.0, 0.0) for role in dancers}
    back_hand = {"leader": "r", "follower": "l"}
    partner = {"leader": "follower", "follower": "leader"}
    head_into = {role: (-math.inf, 0.0) for role in dancers}  # deepest in the partner, count
    for k in frames:
        scene.frame_set(k)
        count = poses["u0"] + k / spc
        depsgraph = bpy.context.evaluated_depsgraph_get()
        posed = {
            role: {pb.name: d.rig.matrix_world @ pb.matrix for pb in d.rig.pose.bones}
            for role, d in dancers.items()
        }
        for role, d in dancers.items():
            coords = {o.name: _coords(o, depsgraph) for o in body[role]}
            for name, bone, obj, idx, rest_r in rings[role]:
                co = coords[obj.name]
                centre = np.array(posed[role][bone].translation)
                share = float(np.linalg.norm(co[idx] - centre, axis=1).mean()) / rest_r
                if share < pinch[role].get(name, (math.inf,))[0]:
                    bend, twist = _bend_twist(d, posed[role], bone)
                    pinch[role][name] = (share, count, bend, twist)
            other = dancers[partner[role]]
            s = back_hand[role]
            for f in FINGERS:
                tip = d.rig.matrix_world @ d.rig.pose.bones[f"{f}_03_{s}"].tail
                off = other.probe.signed(posed[partner[role]], tip)
                if off > finger[role][0]:
                    finger[role] = (off, f, count)
                if -off > finger_in[role][0] and other.probe.inside(posed[partner[role]], tip):
                    finger_in[role] = (-off, f, count)
            back = posed[partner[role]]["spine_03"]
            hand = d.rig.matrix_world @ d.rig.pose.bones[f"hand_{s}"].head
            hand_path[role].append((count, back.inverted() @ hand))
            theirs = posed[partner[role]]
            for obj, idx in heads[role]:
                co = coords[obj.name] if obj.name in coords else _coords(obj, depsgraph)
                for q in co[idx]:
                    point = Vector(q)
                    depth = -other.probe.signed(theirs, point)
                    if depth > 0 and not other.probe.inside(theirs, point):
                        continue  # near a hole of the surface (the arms are left out)
                    if depth > head_into[role][0]:
                        head_into[role] = (depth, count)
            eye, look = d.gaze(posed[role])
            deg = math.degrees(math.asin(max(-1.0, min(1.0, look.z))))
            pitch[role] = [min(pitch[role][0], deg), max(pitch[role][1], deg)]
            o_chest = posed[partner[role]]["spine_03"].translation
            o_eyes = other.gaze(posed[partner[role]])[0]
            a_chest = math.degrees(look.angle(o_chest - eye, 0.0))
            a_face = math.degrees(look.angle(o_eyes - eye, 0.0))
            if a_chest < chest[role][0]:
                chest[role] = (a_chest, count)
            if a_face < face[role][0]:
                face[role] = (a_face, count)

    warnings = []
    for role in dancers:
        worst = pinch[role]
        print(
            f"NOTE {role} joints, skin ring at its closest (share of rest): "
            + ", ".join(
                f"{name} {v[0] * 100:.0f} %"
                + (f" (bent {v[2]:.0f}, twisted {v[3]:.0f} deg)" if "knee" not in name else "")
                for name, v in sorted(worst.items())
                if "ankle" not in name
            )
        )
        for name, (share, c, bend, twist) in sorted(worst.items()):
            limit = PINCH.get(name.split()[-1])
            if limit is not None and share < limit:
                warnings.append(
                    f"{role}: pinched {name} at count {c:.2f}: its skin {share * 100:.0f} % of "
                    f"its rest distance from the joint (under {limit * 100:.0f} %); bent "
                    f"{bend:.0f} deg, twisted {twist:.0f} deg"
                )
        off, f, c = finger[role]
        print(
            f"NOTE {role} hand on the back: fingertip furthest off it {off * 100:.1f} cm "
            f"({f}, count {c:.2f})"
        )
        if off > FINGER_OFF:
            warnings.append(
                f"{role}: {f} fingertip {off * 100:.1f} cm off the partner's back at count "
                f"{c:.2f} (over {FINGER_OFF * 100:.0f} cm)"
            )
        depth, f, c = finger_in[role]
        print(
            f"NOTE {role} hand on the back: fingertip deepest into it {depth * 100:.1f} cm "
            f"({f}, count {c:.2f})"
        )
        if depth > FINGER_IN:
            warnings.append(
                f"{role}: {f} fingertip {depth * 100:.1f} cm into the partner at count {c:.2f} "
                f"(over {FINGER_IN * 100:.1f} cm)"
            )
        if depth > WORST.get("depth", -math.inf):
            WORST.update(depth=depth, count=c, what=f"{role} {f} fingertip {depth * 100:.1f} cm in")
        along, across, swings = hand_moves(hand_path[role])
        print(
            f"NOTE {role} hand on the back moves: {along * 100:.1f} cm along the spine, "
            f"{across * 100:.1f} cm across; {len(swings)} swings over {HAND_SWING * 100:.0f} cm"
            + (f" (counts {', '.join(f'{x:.2f}' for x in swings[:8])})" if swings else "")
        )
        if along > HAND_RANGE or len(swings) > HAND_SWINGS:
            warnings.append(
                f"{role}: the hand on the partner's back moves {along * 100:.1f} cm along the "
                f"spine with {len(swings)} swings (limits {HAND_RANGE * 100:.0f} cm, "
                f"{HAND_SWINGS} swings of {HAND_SWING * 100:.1f} cm)"
            )
        depth, c = head_into[role]
        points = sum(len(idx) for _, idx in heads[role])
        print(
            f"NOTE {role} head: {abs(depth) * 100:.1f} cm {'into' if depth > 0 else 'from'} the "
            f"partner at its nearest (count {c:.2f}; {points} points)"
        )
        if depth > HEAD_INTO:
            warnings.append(
                f"{role}: head or hair {depth * 100:.1f} cm inside the partner at count {c:.2f} "
                f"(over {HEAD_INTO * 100:.0f} cm)"
            )
        lo, hi = pitch[role]
        (a_chest, c_chest), (a_eyes, c_eyes) = chest[role], face[role]
        print(
            f"NOTE {role} gaze: {lo:.0f} to {hi:.0f} degrees from level; nearest the partner's "
            f"chest {a_chest:.0f} degrees (count {c_chest:.2f}), eyes {a_eyes:.0f} degrees "
            f"(count {c_eyes:.2f})"
        )
        if lo < GAZE_PITCH[0] or hi > GAZE_PITCH[1]:
            warnings.append(
                f"{role}: looks {lo:.0f} to {hi:.0f} degrees from level (allowed "
                f"{GAZE_PITCH[0]:.0f} to {GAZE_PITCH[1]:.0f})"
            )
        if a_chest < GAZE_CHEST:
            warnings.append(
                f"{role}: looks within {a_chest:.0f} degrees of the partner's chest at count "
                f"{c_chest:.2f} (at least {GAZE_CHEST:.0f})"
            )
        if a_eyes < GAZE_HEAD:
            warnings.append(
                f"{role}: looks into the partner's eyes ({a_eyes:.0f} degrees) at count "
                f"{c_eyes:.2f} (at least {GAZE_HEAD:.0f})"
            )
    for w in warnings:
        print(f"NOTE warn: {w}")
    return warnings


def look_past(a: Dancer, ap: dict, b: Dancer, bp: dict) -> None:
    """Each head turned, if it must, so the partner's eyes lie at least LOOK_PAST to the right of
    its line of sight: both look over the partner's right shoulder, never into the face."""
    turns = []
    for me, mine, other, theirs in ((a, ap, b, bp), (b, bp, a, ap)):
        eye, look = me.gaze(mine)
        them = other.gaze(theirs)[0]
        need = signed_angle(look, them - eye, UP) + LOOK_PAST  # positive: turn left
        if need > 0:
            chest = mine["spine_03"].to_3x3() @ me.rest["spine_03"].to_3x3().inverted() @ me.forward
            now = signed_angle(chest, look, UP)
            need = min(need, max(0.0, HEAD_LIMIT - now))
        turns.append(max(0.0, need))
    a.turn_head(ap, turns[0])
    b.turn_head(bp, turns[1])


def arm_into(depth: list[float], spc: float) -> tuple[float, float]:
    """How many counts an arm spends more than ARM_INTO into the partner, and the deepest it
    stays for at least ARM_HELD counts (the least depth over the worst such window)."""
    long_ = sum(1 for d in depth if d > ARM_INTO) / spc
    w = max(1, round(ARM_HELD * spc))
    held = max((min(depth[i : i + w]) for i in range(len(depth) - w + 1)), default=0.0)
    return long_, held


def give_range(peak: tuple[float, int, float, int], u0: float, spc: float) -> str:
    low, k_low, high, k_high = peak
    return (
        f"{low:+.2f} (count {u0 + k_low / spc:.2f}) to {high:+.2f} (count {u0 + k_high / spc:.2f})"
    )


TRACK_LEGS: dict[str, list[float]] = {}  # each track's legs at the clip's start, m
HOMES: dict[str, tuple[float, float]] = {}  # found home (m from the wished point), side
GIVE_HOME_WARN = 0.10  # a home found further than this from the wished point: a warning
REACH: dict[int, dict] = {}  # sample -> REACH_SEEN, for the trace
REACH_SEEN: dict[str, tuple[float, float, float]] = {}  # for the trace: reach at home, ends


def reach_place(
    who: str,
    leader: tuple,
    follower: tuple,
    joined: Vector,
    her_left: dict | None,
    cfg: dict,
    tracks: dict,
    now: dict[str, float],
    home: float | None,
    facing: float = 0.0,
) -> tuple[float, float]:
    """Where a resting hand goes along its track by the reach rule (SOLVER 13.2), as signed
    metres from home, and the length of that side of the track. A place fits when the straight
    shoulder-to-wrist distance is within ``reach`` lo..hi of the arm's length and the forearm is
    clear of the partner (``rest`` deep allowed). Home when it fits and the hand is within
    ``from`` of it; else, of the fitting places within GIVE_MOVE of the last, the one nearest
    home (13.3); if none fits, the least violation (1 cm into the partner as much as 0.03 of
    reach out of band). With ``home`` None, home is found (13.3): from the wished point (0)
    along the arm side to the first place that fits, or the least violation on that side.
    Places are metres along the track from the wished point."""
    lead, lp0, lf = leader
    foll, fp0, ff = follower
    owner, side, arm = (lead, "right", "r") if who == "his" else (foll, "left", "l")
    posed0 = lp0 if who == "his" else fp0
    back, ahead = tracks[who]
    behind, forth = track_length(back), track_length(ahead)
    shoulder = owner.shoulder(side, posed0)
    arm_length = sum(owner.lengths[f"arm_{arm}"])
    rest = {**HER_LEFT, **(her_left or {})}["rest"]
    lo, hi = cfg["reach"]["lo"], cfg["reach"]["hi"]
    last = now[who]

    def signed(at: float) -> float:  # the track position t of a place
        return at / max(forth, 1e-6) if at >= 0 else at / max(behind, 1e-6)

    def band(at: float) -> float:  # how far the reach is out of its band, share of the arm
        wrist = track_point(ahead, at) if at >= 0 else track_point(back, -at)
        r = (wrist - shoulder).length / arm_length
        return max(lo - r, r - hi, 0.0)

    def gap(at: float) -> float:
        give = {**{w: signed(v) for w, v in now.items()}, who: signed(at)}
        lp, fp = dict(lp0), dict(fp0)
        short = {"leader": 0.0, "follower": 0.0}
        lt, le, ft, fe = embrace(lead, lp, foll, fp, short, joined, None, her_left, give, None, cfg)
        lead.pose_arms(lp, lf, lt, le)
        foll.pose_arms(fp, ff, ft, fe)
        if who == "his":
            return clearance(lead.arm_points("r", lp), foll.probe, fp)[0] + rest
        return clearance(foll.arm_points("l", fp), lead.probe, lp)[0] + rest

    def violation(at: float) -> float:
        return band(at) / 0.03 + max(-gap(at), 0.0) / 0.01

    def reach_of(at: float) -> float:
        wrist = track_point(ahead, at) if at >= 0 else track_point(back, -at)
        return (wrist - shoulder).length / arm_length

    def fits(at: float) -> bool:
        return band(at) == 0.0 and gap(at) >= 0.0

    if home is None:
        steps = [i * GIVE_TRY for i in range(int(forth / GIVE_TRY) + 1)]
        found = next((at for at in steps if fits(at)), None)
        return (found if found is not None else min(steps, key=violation)), forth
    REACH_SEEN[who] = (reach_of(home), reach_of(-behind), reach_of(forth))
    # At home, the hand stays there until the chests are this far apart, whatever home's fit:
    # out above leave_facing, back below return_facing (13.5).
    if abs(last - home) <= cfg["from"] and facing < cfg["leave_facing"]:
        return home, forth
    # Away from home, the hand stays while its place fits and the chests are still turned
    # apart: the return waits for the couple to square up (13.4). Going out is not delayed.
    if abs(last - home) > cfg["from"] and facing >= cfg["return_facing"] and fits(last):
        return last, (forth if last >= 0 else behind)
    if abs(last - home) <= cfg["from"] and fits(home):
        return home, forth
    places = {last} | {
        min(max(last + i * GIVE_TRY, -behind), forth)
        for i in range(-round(GIVE_MOVE / GIVE_TRY), round(GIVE_MOVE / GIVE_TRY) + 1)
    }
    order = sorted(places, key=lambda at: (abs(at - home), abs(at - last)))
    # Home fits: the hand goes back toward it, also across places that do not fit, or it would
    # stay wherever it last fitted.
    if fits(home):
        return order[0], (forth if order[0] >= 0 else behind)
    for at in order:
        if band(at) == 0.0 and gap(at) >= 0.0:
            return at, (forth if at >= 0 else behind)
    best = min(order, key=violation)
    return best, (forth if best >= 0 else behind)


def slew_envelope(values: list[float], steps: list[float]) -> list[float]:
    """The least curve never below ``values`` whose change from a sample to the next is at most
    ``steps``: a running maximum that falls (and rises, looking ahead) at that rate."""
    out = list(values)
    for k in range(1, len(out)):
        out[k] = max(out[k], out[k - 1] - steps[k])
    for k in range(len(out) - 2, -1, -1):
        out[k] = max(out[k], out[k + 1] - steps[k])
    return out


def embrace_gives(
    lead: Dancer, foll: Dancer, n: int, spc: float, her_left: dict | None, cfg: dict
) -> tuple[list[dict[str, float]], dict[str, tuple[float, int, float, int]]]:
    """Per sample, where each resting hand is along its track (SOLVER 13, 13.1), -1 at the
    back end, 0 home, 1 at the arm end, and the furthest each goes either way (least, its
    sample, most, its sample). Each arm stays fixed in its own chest frame since the couple
    last stood square; the hand goes to the point of its track nearest to where that rigid arm
    would put it, past a dead zone of ``from`` metres each side of home, at most ``speed``
    metres a count along the track, low-passed over GIVE_SMOOTH counts."""
    raw: dict[str, list[float]] = {"his": [0.0] * n, "her": [0.0] * n}
    length: dict[str, list[float]] = {"his": [1.0] * n, "her": [1.0] * n}
    local: dict[str, Vector | None] = {"his": None, "her": None}
    last: dict[str, float] = {"his": 0.0, "her": 0.0}
    dummy = {"leader": 0.0, "follower": 0.0}
    for k in range(n):
        lp, lf = lead.pose_body(k)
        fp, ff = foll.pose_body(k)
        joined = Vector(lead.data["hands"]["left"][k])
        tracks: dict = {}
        embrace(lead, lp, foll, fp, dict(dummy), joined, None, her_left, None, tracks, cfg)
        if cfg["rule"] == "reach":
            leader, follower = (lead, lp, lf), (foll, fp, ff)
            if k == 0:  # home, found at the square pose that starts the clip (13.3)
                for who in ("his", "her"):
                    line = list(reversed(tracks[who][0])) + tracks[who][1][1:]
                    TRACK_LEGS[who] = [(b - a).length for a, b in zip(line, line[1:], strict=False)]
                    HOMES[who] = reach_place(
                        who, leader, follower, joined, her_left, cfg, tracks, last, None
                    )
                    last[who] = HOMES[who][0]
            now = {who: last[who] for who in ("his", "her")}
            facing = math.degrees(
                math.acos(min(1.0, max(-1.0, lead.chest(lp)[1].dot(-foll.chest(fp)[1]))))
            )
            for who in ("his", "her"):
                at, side = reach_place(
                    who, leader, follower, joined, her_left, cfg, tracks, now, HOMES[who][0], facing
                )
                now[who] = last[who] = at
                length[who][k] = max(side, 1e-6)
                raw[who][k] = at / length[who][k]
            if REACH_SEEN:
                REACH[k] = dict(REACH_SEEN)
            continue
        lo, lfwd, lright = lead.chest(lp)
        fo, ffwd, fright = foll.chest(fp)
        square = lfwd.dot(-ffwd) >= math.cos(SQUARE)
        for who, (o, f, r) in (("his", (lo, lfwd, lright)), ("her", (fo, ffwd, fright))):
            back, arm = tracks[who]  # both start at home
            chest = Matrix((f, r, UP)).transposed().to_4x4()  # the owner's chest frame
            chest.translation = o
            if square or local[who] is None:
                local[who] = chest.inverted() @ arm[0]
            rigid = chest @ local[who]
            behind = track_length(back)
            # Signed metres from home: the whole track runs from the back end through home.
            at = nearest_on(list(reversed(back)) + arm[1:], rigid) - behind
            # Never a jump between the ends of a track that bends round a shoulder: the search
            # stays within 10 cm of track of the last sample.
            if abs(at - last[who]) > GIVE_MOVE:
                at = last[who] + math.copysign(GIVE_MOVE, at - last[who])
            last[who] = at
            side = track_length(arm) if at >= 0 else behind
            span = max(side - cfg["from"], 1e-6)
            raw[who][k] = math.copysign(min(max((abs(at) - cfg["from"]) / span, 0.0), 1.0), at)
            length[who][k] = max(side, 1e-6)
    gives: list[dict[str, float]] = [{} for _ in range(n)]
    peak: dict[str, tuple[float, int, float, int]] = {}
    w = max(int(round(GIVE_SMOOTH * spc / 2)), 0)
    for who in ("his", "her"):
        # At most `speed` m a count along the track, never short of where the hand must be: an
        # envelope of each side of home, so the hand sets off before it is needed.
        steps = [cfg["speed"] / spc / length[who][k] for k in range(n)]
        out = slew_envelope([max(v, 0.0) for v in raw[who]], steps)
        back = slew_envelope([max(-v, 0.0) for v in raw[who]], steps)
        limited = [o - b for o, b in zip(out, back, strict=True)]
        smooth = [
            sum(limited[max(0, i - w) : i + w + 1]) / len(limited[max(0, i - w) : i + w + 1])
            for i in range(n)
        ]
        for k in range(n):
            gives[k][who] = smooth[k]
        low = min(range(n), key=lambda i: smooth[i]) if n else 0
        high = max(range(n), key=lambda i: smooth[i]) if n else 0
        peak[who] = (smooth[low] if n else 0.0, low, smooth[high] if n else 0.0, high)
    return gives, peak


def settle(values: list[float], w: int) -> list[float]:
    """A running maximum over +-w samples, then a running mean over the same window: never
    below the input, and without steps."""
    n = len(values)
    if n == 0 or w <= 0:
        return list(values)
    top = [max(values[max(0, i - w) : i + w + 1]) for i in range(n)]
    return [
        sum(top[max(0, i - w) : i + w + 1]) / len(top[max(0, i - w) : i + w + 1]) for i in range(n)
    ]


def clearance(points: list[tuple[Vector, float]], probe: Probe, posed: dict) -> tuple[float, str]:
    """The least gap between an arm and the partner's surface (negative: into it), and which
    part of the arm it is: how far along the upper arm or the forearm."""
    parts = [f"upper arm {k}%" for k in (40, 60, 80, 100)]
    parts += [f"forearm {k}%" for k in (25, 50, 75, 100)]
    best, part = math.inf, "fore"
    for (pt, radius), name in zip(points, parts, strict=True):
        d = probe.signed(posed, pt)
        if d < 0 and not probe.inside(posed, pt):
            d = -d  # near a hole of the surface (the arms are left out): outside after all
        gap = d - radius - SKIN_GAP
        if gap < best:
            best, part = gap, name
    return best, part


def on_back(
    probe: Probe, posed: dict, point: Vector, inward: Vector, fallback: Vector, fingers: Vector
) -> tuple[Vector, Vector, Vector]:
    """A palm laid on the surface at ``point``: the wrist, the palm's direction (into the
    surface) and the fingers along it. A ray along ``inward`` from behind finds the surface; above
    the shoulders, where that misses, a ray from above."""
    hit = probe.hit(posed, point - inward * 0.4, inward, point)
    # A hit far from where the back should be went past the body (off the side of the back,
    # or down where the surface leaves out the arms): a miss.
    if hit is not None and (hit[0] - fallback).length > ON_BACK_NEAR:
        hit = None
    if hit is None:
        hit = probe.hit(posed, point + UP * 0.4, -UP, point)
        if hit is not None and (hit[0] - fallback).length > ON_BACK_NEAR:
            hit = None
    if hit is None:
        ON_BACK_MISSES[0] += 1
        return fallback, inward.copy(), fingers.normalized()
    at, normal = hit
    along = fingers - normal * fingers.dot(normal)
    along = along.normalized() if along.length > 1e-6 else fingers.normalized()
    return at + normal * HAND_DEPTH, -normal, along


def slide_on_back(
    probe: Probe,
    posed: dict,
    spot: Vector,
    inward: Vector,
    guess: Vector,
    fingers: Vector,
    shoulder: Vector,
    reach: float,
    along: Vector,
) -> tuple[Vector, Vector, Vector, float]:
    """The palm laid on the back at ``spot``, slid along ``along`` (on the surface) until the
    arm reaches it, at most HAND_SLIDE: (wrist, palm, fingers, slide). Out of reach even then,
    the hand stays at the full slide and the caller pulls it toward the arm."""

    def at(s: float) -> tuple[Vector, Vector, Vector]:
        return on_back(probe, posed, spot + along * s, inward, guess + along * s, fingers)

    first = at(0.0)
    if (first[0] - shoulder).length <= reach:
        return (*first, 0.0)
    best, lo, hi = at(HAND_SLIDE), 0.0, HAND_SLIDE
    if (best[0] - shoulder).length > reach:
        return (*best, HAND_SLIDE)
    for _ in range(12):
        mid = (lo + hi) / 2
        hand = at(mid)
        if (hand[0] - shoulder).length <= reach:
            best, hi = hand, mid
        else:
            lo = mid
    return (*best, hi)


def within(target: Vector, shoulder: Vector, reach: float, toward: Vector) -> Vector:
    """``target`` moved along the way to ``toward`` until the arm reaches it."""
    if (target - shoulder).length <= reach:
        return target
    lo, hi = 0.0, 1.0
    for _ in range(20):
        mid = (lo + hi) / 2
        if (target.lerp(toward, mid) - shoulder).length <= reach:
            hi = mid
        else:
            lo = mid
    return target.lerp(toward, hi)


def track_length(track: list[Vector]) -> float:
    return sum((b - a).length for a, b in zip(track, track[1:], strict=False))


def track_point(track: list[Vector], s: float) -> Vector:
    """The point ``s`` metres along a polyline (clamped to its ends)."""
    for a, b in zip(track, track[1:], strict=False):
        seg = (b - a).length
        if s <= seg or b is track[-1]:
            return a.lerp(b, min(max(s / seg, 0.0), 1.0)) if seg > 1e-9 else b.copy()
        s -= seg
    return track[-1].copy()


def nearest_on(track: list[Vector], p: Vector) -> float:
    """How far along a polyline its point nearest to ``p`` is, metres."""
    best, at, run = math.inf, 0.0, 0.0
    for a, b in zip(track, track[1:], strict=False):
        seg = b - a
        n = seg.length_squared
        k = 0.0 if n < 1e-12 else min(max((p - a).dot(seg) / n, 0.0), 1.0)
        d = (p - (a + seg * k)).length
        if d < best:
            best, at = d, run + k * math.sqrt(n)
        run += math.sqrt(n)
    return at


def across_back(
    probe: Probe,
    posed: dict,
    origin: Vector,
    inward: Vector,
    lateral: Vector,
    depth: float,
    home: Vector,
    end: float,
    fingers: Vector,
) -> tuple[list[Vector], Vector, Vector]:
    """The back side of a track (SOLVER 13.1): from ``home`` across the back at its height, to
    ``end`` metres along ``lateral`` from ``origin``. Returns the points (home first) and the
    palm and fingers at the end."""
    start = (home - origin).dot(lateral)
    height = UP * (home.z - origin.z)
    points, palm, along = [home], -inward, fingers
    for i in range(1, GIVE_BACK_POINTS + 1):
        spot = origin + lateral * (start + (end - start) * i / GIVE_BACK_POINTS) + height
        point, palm, along = on_back(probe, posed, spot, inward, spot - inward * depth, fingers)
        points.append(point)
    return points, palm, along


def on_arm(
    shoulder: Vector, elbow: Vector, upper: float, above: float, body: Vector, fingers: Vector
) -> tuple[Vector, Vector, Vector]:
    """A palm on the outside of an upper arm ``above`` short of the elbow: the wrist, the palm
    (into the arm) and the fingers across it, turned the way ``fingers`` points."""
    axis = elbow - shoulder
    axis = axis.normalized() if axis.length > 1e-9 else -UP
    point = shoulder + axis * max(upper - above, 0.0)
    out = point - body  # away from the arm's owner
    out = out - axis * out.dot(axis)
    out = out.normalized() if out.length > 1e-9 else UP.copy()
    across = axis.cross(out)
    if across.dot(fingers) < 0:
        across = -across
    return point + out * (ARM_RADIUS["upper"] + HAND_DEPTH), -out, across


def onto_surface(
    probe: Probe, posed: dict, wrist: Vector, palm: Vector, fingers: Vector
) -> tuple[Vector, Vector, Vector]:
    """A wrist inside the partner (a track's straight leg cuts through a rounded shoulder) put
    back HAND_DEPTH out of the surface, the palm laid on it. Where the sign is not to be
    trusted (near the holes the arms leave) it is left as it is."""
    h = 0.005
    for _ in range(3):
        d = probe.signed(posed, wrist)
        if d >= HAND_DEPTH - 1e-3 or (d < 0.0 and not probe.inside(posed, wrist)):
            break
        grad = Vector(
            [
                probe.signed(posed, wrist + axis * h) - probe.signed(posed, wrist - axis * h)
                for axis in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
            ]
        )
        if grad.length < 1e-6 or not all(math.isfinite(x) for x in grad):
            break
        grad.normalize()
        wrist = wrist + grad * (HAND_DEPTH - d)
        palm = -grad
        along = fingers - grad * fingers.dot(grad)
        fingers = along.normalized() if along.length > 1e-6 else fingers
    return wrist, palm, fingers


def along_track(
    tracks: tuple[list[Vector], list[Vector]],
    t: float,
    home: tuple[Vector, Vector],
    ends: tuple[tuple[Vector, Vector], tuple[Vector, Vector]],
) -> tuple[Vector, Vector, Vector]:
    """The wrist ``|t|`` of the way along a track, the back side for negative ``t`` and the arm
    side for positive, its palm and fingers turned from home's to that end's (SOLVER 13)."""
    if t == 0.0:
        return tracks[1][0], home[0], home[1]
    track, far = (tracks[1], ends[1]) if t > 0 else (tracks[0], ends[0])
    t = abs(t)
    wrist = track_point(track, t * track_length(track))
    palm = home[0].lerp(far[0], t)
    fingers = home[1].lerp(far[1], t)
    palm = palm.normalized() if palm.length > 1e-6 else far[0]
    fingers = fingers.normalized() if fingers.length > 1e-6 else far[1]
    return wrist, palm, fingers


def embrace(
    lead: Dancer,
    lp: dict[str, Matrix],
    foll: Dancer,
    fp: dict[str, Matrix],
    short: dict[str, float],
    joined_target: Vector,
    adjust: dict[str, float] | None = None,
    her_left: dict[str, float] | None = None,
    give: dict[str, float] | None = None,
    tracks: dict | None = None,
    give_cfg: dict | None = None,
) -> tuple[dict, dict, dict, dict]:
    """Wrist targets, elbow points and hand holds for both dancers at one sample.

    Returns (leader wrists, leader elbows, follower wrists, follower elbows); each wrists dict
    also carries "hold": side -> (palm normal, finger direction, curl).

    The embrace gives (SOLVER 13): ``give`` says how far along its track each resting hand has
    gone, "his" (his right hand on her) and "her" (her left hand on him): -1 at the back end,
    0 home, 1 at the arm end. ``tracks`` is filled with each track as (back side, arm side),
    both home first, for the caller to measure against.
    """
    give = give or {"his": 0.0, "her": 0.0}
    cfg = {**GIVE, **(give_cfg or {})}
    adjust = adjust or {"lift": 0.0, "front": 0.0, "out": 0.0, "wrap": 0.0}
    lo, lfwd, lright = lead.chest(lp)
    fo, ffwd, fright = foll.chest(fp)
    # His hand and elbow turned round her toward her left side by adjust["wrap"].
    wrap = Matrix.Rotation(-adjust.get("wrap", 0.0), 3, UP)

    def round_her(v: Vector) -> Vector:
        return fo + wrap @ (v - fo)

    lt: dict = {"hold": {}}
    ft: dict = {"hold": {}}
    le: dict = {}
    fe: dict = {}
    her = {**HER_LEFT, **(her_left or {})}
    his_shoulder = lead.shoulder("right", lp)
    # Her elbow: on his upper arm her forearm lies along it, so its rise fades as her hand
    # goes down his arm (SOLVER 13); across his back it rises, past lift_max (13.1).
    rise = her["elbow_up"] * (1.0 - max(give["her"], 0.0)) + cfg["elbow_up"] * max(
        -give["her"], 0.0
    )
    fe["left"] = (
        his_shoulder
        + UP * (rise + adjust["front"] / 2)
        + lfwd * (her["elbow_front"] + adjust["front"])
        + lright * her["elbow_out"]
    )

    # His right hand on her back: a fixed place on her, set in her rest pose and carried with her
    # upper spine, so that it stays on the same spot of her back however she leans or turns. A
    # hand that rests does not travel over the partner's back (the owner).
    ro, rfwd = foll.head_rest("spine_03"), foll.forward
    rright = rfwd.cross(UP)
    guess = round_her(
        foll.on_body(
            fp,
            ro
            - rfwd * (foll.back_depth + HAND_DEPTH)
            - rright * LEAD_HAND_LEFT
            + UP * LEAD_HAND_UP,
        )
    )
    spot = round_her(foll.on_body(fp, ro - rright * LEAD_HAND_LEFT + UP * LEAD_HAND_UP))
    inward = wrap @ foll.turned(fp, rfwd)
    sideways = wrap @ foll.turned(fp, rright)
    wrist, palm, fingers = on_back(foll.probe, fp, spot, inward, guess, sideways - UP * 0.25)
    le["right"] = round_her(
        fo - fright * (foll.half_width + LEAD_ELBOW_OUT + adjust["out"]) - UP * LEAD_ELBOW_DOWN
    )
    shoulder = lead.shoulder("right", lp)
    short["need_leader"] = max(short.get("need_leader", 0.0), (wrist - shoulder).length)
    short["chest_gap"] = max(short.get("chest_gap", 0.0), (fo - lo).length)
    # Out of reach: slide along her back toward her left side, then (only past HAND_SLIDE)
    # toward his elbow, off her back.
    reach = lead.reach("right") + PROTRACT
    wrist, palm, fingers, slide = slide_on_back(
        foll.probe, fp, spot, inward, guess, sideways - UP * 0.25, shoulder, reach, -sideways
    )
    short["slide"] = max(short.get("slide", 0.0), slide)
    # His track on her: round her left side to the outside of her left upper arm.
    side_hit = foll.probe.hit(
        fp,
        fo - fright * 0.5 + UP * (wrist.z - fo.z),
        fright,
        fo - fright * foll.half_width + UP * (wrist.z - fo.z),
    )
    side = (
        side_hit[0] + side_hit[1] * HAND_DEPTH
        if side_hit is not None
        else fo - fright * (foll.half_width + 0.06) + UP * (wrist.z - fo.z)
    )
    far, far_palm, far_fingers = on_arm(
        foll.shoulder("left", fp),
        fe["left"],
        foll.lengths["arm_l"][0],
        cfg["far_above_elbow"],
        fo,
        fingers,
    )
    # ... and the other way, on across her back to short of her right shoulder (13.1).
    back, back_palm, back_fingers = across_back(
        foll.probe,
        fp,
        fo,
        inward,
        sideways,
        foll.back_depth + HAND_DEPTH,
        wrist,
        (foll.shoulder("right", fp) - fo).dot(sideways) - GIVE_SHORT_OF_SHOULDER,
        fingers,
    )
    track = (back, [wrist, side, far])
    if tracks is not None:
        tracks["his"] = track
    wrist, palm, fingers = along_track(
        track, give["his"], (palm, fingers), ((back_palm, back_fingers), (far_palm, far_fingers))
    )
    wrist, palm, fingers = onto_surface(foll.probe, fp, wrist, palm, fingers)
    # His elbow goes out with his hand toward her arm, so that his forearm comes to it from
    # outside her (13.1); her track keeps his elbow where it was.
    elbow = le["right"].copy()
    le["right"] = le["right"] + lright * cfg["elbow_out"] * max(give["his"], 0.0)
    lt["right"] = within(wrist, shoulder, reach, le["right"])
    short["leader"] = max(short["leader"], (lt["right"] - wrist).length)
    off = foll.probe.signed(fp, lt["right"]) - HAND_DEPTH
    short["off_back"] = max(short.get("off_back", 0.0), off)
    lt["hold"]["right"] = (palm, fingers, CURL_BACK)

    # Her left arm over his right shoulder, the hand on his shoulder blade; where, from
    # motion.yaml embrace.her_left through poses.json (AUDIT finding 3).
    # A fixed place on his back as for his hand on hers: his shoulder's height at rest, not as
    # his arm lifts it. Only the bake's lift (an arm in the way) moves it.
    ro, rfwd = lead.head_rest("spine_03"), lead.forward
    rright = rfwd.cross(UP)
    rest_height = UP * (lead.head_rest("upperarm_r").z - ro.z - her["below"])
    lift = UP * adjust["lift"]
    guess = (
        lead.on_body(lp, ro - rfwd * (lead.back_depth + HAND_DEPTH) + rright * her["right"])
        + lead.turned(lp, rest_height)
        + lift
    )
    spot = lead.on_body(lp, ro + rright * her["right"] + rest_height) + lift
    wrist, palm, fingers = on_back(
        lead.probe, lp, spot, lead.turned(lp, rfwd), guess, -lright - UP * 0.6
    )
    # Her track on him: over his right shoulder and down the outside of his upper arm.
    top = lead.shoulder_top(lp)
    far, far_palm, far_fingers = on_arm(
        his_shoulder, elbow, lead.lengths["arm_r"][0], cfg["far_above_elbow"], lo, fingers
    )
    # ... and the other way, across his upper back past his spine to short of his left
    # shoulder (13.1).
    back, back_palm, back_fingers = across_back(
        lead.probe,
        lp,
        lo,
        lfwd,
        lright,
        lead.back_depth + HAND_DEPTH,
        wrist,
        (lead.shoulder("left", lp) - lo).dot(lright) + GIVE_SHORT_OF_SHOULDER,
        fingers,
    )
    track = (back, [wrist, top, far])
    if tracks is not None:
        tracks["her"] = track
    wrist, palm, fingers = along_track(
        track, give["her"], (palm, fingers), ((back_palm, back_fingers), (far_palm, far_fingers))
    )
    before = wrist
    wrist, palm, fingers = onto_surface(lead.probe, lp, wrist, palm, fingers)
    LAST["her push"] = (wrist - before).length
    shoulder = foll.shoulder("left", fp)
    ft["left"] = within(wrist, shoulder, foll.reach("left") + PROTRACT, fe["left"])
    short["follower"] = max(short["follower"], (ft["left"] - wrist).length)
    ft["hold"]["left"] = (palm, fingers, CURL_BACK)

    # The joined hands: the solver's grip, kept within both arms' reach.
    lead_shoulder, foll_shoulder = lead.shoulder("left", lp), foll.shoulder("right", fp)
    grip = joined_point(
        joined_target, (lead_shoulder, lead.reach("left")), (foll_shoulder, foll.reach("right"))
    )
    across = foll_shoulder - lead_shoulder  # from his hand toward hers
    across.z = 0.0
    across = across.normalized() if across.length > 1e-6 else lfwd.copy()
    drop = UP * JOINED_WRIST_DROP
    lt["left"] = grip - across * (JOINED_GAP / 2) - drop
    # Her fingers lean toward his thumb (below), her palm staying on his: she turns her hand
    # about the palm, not the wrist.
    hers = UP * math.cos(GRIP_HERS_TILT) + lright * math.sin(GRIP_HERS_TILT)
    hers = (hers - across * hers.dot(across)).normalized()
    ft["right"] = grip + across * (JOINED_GAP / 2) + UP * JOINED_HERS_UP - hers * JOINED_WRIST_DROP
    lt["hold"]["left"] = (across.copy(), UP.copy(), CURL_GRIP_HIS)
    # His thumb is on the inside (his right) of his upturned left hand.
    ft["hold"]["right"] = (-across, hers, CURL_GRIP_HERS)
    le["left"] = (
        lead_shoulder
        - lright * JOINED_ELBOW_OUT
        - UP * JOINED_ELBOW_DOWN
        - lfwd * JOINED_ELBOW_BACK
    )
    fe["right"] = (
        foll_shoulder
        + fright * JOINED_ELBOW_OUT
        - UP * JOINED_ELBOW_DOWN
        - ffwd * JOINED_ELBOW_BACK
    )
    return lt, le, ft, fe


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


def stage(poses: dict, view: str = "side") -> None:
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

    bpy.ops.mesh.primitive_plane_add(size=2000)  # the boards are procedural: as far as it goes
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

    # Camera: following the midpoint between the pelvises, from the chosen view, or a hand in
    # the leader's chest frame.
    offset, lens, height = VIEWS[view]
    target = bpy.data.objects.new("couple", None)
    scene.collection.objects.link(target)
    lead, foll = poses["leader"]["pelvis"], poses["follower"]["pelvis"]
    for k in range(poses["samples"]):
        if view in FOLLOW:
            role, side = FOLLOW[view]
            target.location = poses[role]["hands"][side][k]
            # Offsets are (forward, left): x of the target frame along the chest, minus 90 deg.
            target.rotation_euler = (0.0, 0.0, poses[role]["chest_yaw"][k] - math.pi / 2)
            target.keyframe_insert("rotation_euler", frame=k)
        else:
            mid = ((lead[k][0] + foll[k][0]) / 2, (lead[k][1] + foll[k][1]) / 2, height)
            target.location = mid
        target.keyframe_insert("location", frame=k)
    bpy.ops.object.camera_add()
    cam = bpy.context.object
    cam.data.lens = lens
    cam.parent = target
    cam.location = offset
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


def still_path(stem: Path, count: float, view: str) -> Path:
    tag = "" if view == "side" else f".{view}"
    return stem.with_name(f"{stem.name}{tag}.c{count:g}.png")


def render_stills(stem: Path, counts: list[float], poses: dict, view: str) -> list[Path]:
    """One PNG per count: ``<stem>[.<view>].c<count>.png``."""
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = 1920, 1080  # crisp enough to crop
    scene.render.image_settings.file_format = "PNG"
    paths = []
    for count in counts:
        # Counts as everywhere else (the clip starts at u0, before count 0), not frames.
        frame = round((count - poses["u0"]) * poses["samples_per_count"])
        scene.frame_set(min(scene.frame_end, max(0, frame)))
        path = still_path(stem, count, view)
        scene.render.filepath = str(path)
        bpy.ops.render.render(write_still=True)
        paths.append(path)
    return paths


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
    recorder = Recorder()
    n, dancers = bake(poses, metrics, recorder, trace="--trace" in argv)
    print("BAKED", n, "frames")
    quality(dancers, poses)
    anim = stem.with_suffix(".anim.json")
    doc = recorder.document(poses)
    # What this motion was baked from: the poses file's hash (output.fingerprint), so that a
    # steps.json from another solve is never shown or published with it.
    doc["source"] = hashlib.sha256(Path(argv[0]).read_bytes()).hexdigest()[:16]
    anim.write_text(json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    print("ANIM", anim)
    if "--glb" in argv:
        export_glb(stem.with_suffix(".glb"))
        print("GLB", stem.with_suffix(".glb"))
    worst = "--worst-still" in argv
    if "--stills" in argv or worst:
        counts = (
            [float(c) for c in argv[argv.index("--stills") + 1].split(",")]
            if "--stills" in argv
            else []
        )
        view = argv[argv.index("--view") + 1] if "--view" in argv else "side"
        stage(poses, view)
        if view == "hand":  # her hair covers his hand
            for obj in bpy.data.objects:
                if obj.name.startswith("follower.") and obj.get("MhObjectType") == "Hair":
                    obj.hide_render = True
        for path in render_stills(stem, counts, poses, view):
            print("PNG", path)
        if worst:
            # Where a resting hand's fingertip is deepest in the partner, else mid-clip.
            count = WORST.get(
                "count", poses["u0"] + poses["samples"] / poses["samples_per_count"] / 2
            )
            print(f"NOTE worst still at count {count:.2f}: {WORST.get('what', 'mid-clip')}")
            (path,) = render_stills(stem, [count], poses, view)
            target = path.with_name(f"{stem.name}{'' if view == 'side' else '.' + view}.worst.png")
            path.replace(target)
            print("PNG", target)
    if "--mp4" in argv:
        stage(poses)
        render_mp4(stem.with_suffix(".mp4"), poses)
        print("MP4", stem.with_suffix(".mp4"))


main()
