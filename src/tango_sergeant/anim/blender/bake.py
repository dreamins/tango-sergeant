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
import collections
import hashlib
import io
import json
import math
import os
import re
import sys
import time
from collections.abc import Callable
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
CURL_GRIP_HIS = (50.0, 90.0, 45.0)  # 20.13 item 25: round her hand's edge
CURL_GRIP_HERS = (5.0, 10.0, 5.0)
GRIP_HERS_TILT = math.radians(75)  # her fingers lean from upright toward his thumb
THUMB_CURL = (0.0, 12.0, 12.0)
# His fingers close round her hand until they touch it (each joint stops at contact, up to its
# CURL_GRIP_HIS): curled by a fixed amount they went through it, their tips standing out of the
# back of her hand like stubs (the owner). Her hand as capsules: palm and fingers, radii in m.
GRASP_STEP = 5.0  # degrees per try
FINGER_OPEN_MOST = 15.0  # degrees a joint, at most (SOLVER 17.11): past it the palm is laid wrong
# SOLVER 17.18: a hand finds its curl over the clip and keeps it. The search above is a
# measurement (found); keyed is the least curl over the hold's window (held_curls), changed at
# most CURL_SPEED; the window is the clip for the grip and for a resting hand whose wrist stays
# within CURL_HOME of where it is at the first sample, else CURL_WINDOW either side.
CURL_SPEED = 45.0  # degrees a count
CURL_WINDOW = 2.0  # counts either side
CURL_HOME = 0.02  # m
CURL_OPEN_STEP = 1.0  # degrees: a given finger not clear opens by this, first joint first
# SOLVER 17.19 B: a finger presses before it opens. 17.11's opening starts only where some
# bone of the finger is deeper than FINGER_PRESS in what it rests on or holds, in steps of
# FINGER_OPEN_STEP; a given finger is tested at CLEAR_FAIL_DEPTH / 2 (where a wrist is lifted).
FINGER_PRESS = 0.0015  # m: skin and cloth under a finger
FINGER_OPEN_STEP = 1.0  # degrees
# SOLVER 17.19, 4d: a resting hand's laid target (wrist, palm, fingers in the partner's frame)
# is its mean over this many counts either side in the layings after the first (17.15's width
# for the lift's direction): lay_hand remakes the palm from single faces at every sample.
HOLD_AROUND = 0.25
THUMB_LAY = "thumb_lay"  # a draped thumb's turn toward the index, in a hand's curls
FINGERS_OPEN_SHORT: collections.Counter = collections.Counter()  # joints 15 degrees did not free
# 20.11, item 12: the same as keyed, (hand, sample) -> joints, the last laying's last try only;
# FINGERS_OPEN_SHORT also counts the tries the wrist was lifted from.
FINGERS_SHORT_KEPT: dict = {}
FINGER_RADIUS = {"leader": 0.009, "follower": 0.008}
PALM_RADIUS = 0.012  # her palm, wrist to each knuckle
FINGER_CLOSE = 1.0  # how much of the rest spread between the fingers is closed
HAND_DEPTH = 0.02  # the wrist bone sits this far off the partner's back when the palm is on it
# SOLVER 17.22: his right hand is laid on its fingers. Corrected at most this often (posed
# straight, measured, shifted and pitched); its heel may stand this far off her.
LAY_FINGERS_TRIES = 2
# SOLVER 17.23: only in a clip where his hand stays in one cell of his map (the walks, the
# figures in place); where it travels along her back it is laid by its wrist as before.
ON_FINGERS = [False]
HEEL_OFF_MOST = 0.03  # m
WRIST_BEND = math.radians(55)  # the most the hand bends away from the forearm
# SOLVER 17.22 to 17.24: his resting right hand's wrist bends back this far in every clip (a
# palm on her back with the forearm coming at it at 60 to 74 degrees); WRIST_BEND for the grip's
# hands and hers on his shoulder. ON_FINGERS still chooses how his hand is laid.
WRIST_REST = math.radians(70)
RESTING_HIS = ("leader", "right")  # his resting hand (RESTING's), for wrist_most
# SOLVER 17.16 (ruling after item 0): a resting hand's laid fingers are turned on the surface
# toward its forearm's projection only by as much as they are more than WRIST_SIDE round from it
# (none at all when opposite it); a wish with less than WISH_FULL of it in the surface is followed
# the less; past WRIST_POLE of elevation the forearm stands on the surface and the hand keeps its
# turn. pose_hand's clamp to WRIST_BEND stays the last word.
WRIST_SIDE = math.radians(75)
WRIST_POLE = math.radians(80)
WISH_FULL = 0.5
HAND_FROM_ARM = {"his": True, "her": False}  # the resting hands the rule governs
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
# The solver's allowance for his right hand's miss (SOLVER "Embrace"; embrace.hand_slide in
# params). Until SOLVER 20.11 the bake slid his hand this far toward her left side and then
# lifted it toward his elbow; now it goes on round her back to her flank (embrace(), below).
HAND_SLIDE = 0.15
ON_BACK = 0.02  # a hand counts as on her back within this of the surface
PROTRACT = 0.06  # how far a shoulder can come forward with its shoulder blade, m
# Arms keep clear of the partner's body by these radii, bone axis to skin (m), plus SKIN_GAP.
# The forearm tapers to the wrist, whose bone sits HAND_DEPTH off the back it lies on.
ARM_RADIUS = {"upper": 0.045, "fore": (0.035, 0.031, 0.026, 0.016)}
SKIN_GAP = 0.004
ARM_PARTS = tuple(f"upper arm {k}%" for k in (40, 60, 80, 100)) + tuple(
    f"forearm {k}%" for k in (25, 50, 75, 100)
)
# SOLVER 17.2, one measure of "inside the partner": the probe's surface for the torso, neck and
# head, capsules for both arms and hands. Where the probe's sign is in doubt (near a hole the
# left-out arms leave) a capsule this near decides; with none near, the point is outside.
CAPSULE_NEAR = 0.03
# SOLVER 17.7, the contact pairs: an embracing arm's points that may lie on the partner (limit
# the surface, no SKIN_GAP), and on what: her forearm and elbow on his right upper arm, his
# forearm on her back and left side.
ARM_CONTACT = {
    "follower": (
        frozenset(("upper arm 100%", "forearm 25%", "forearm 50%", "forearm 75%", "forearm 100%")),
        frozenset(("right upper arm",)),
    ),
    "leader": (
        frozenset(("forearm 25%", "forearm 50%", "forearm 75%", "forearm 100%")),
        frozenset(("body",)),
    ),
}
RING_HALF = 0.04  # share of a bone: the half width of the ring that measures an arm's radius
PALM_ON = 0.02  # a resting palm further off the partner than this is off it (HAND_OFF)
GRIP_IN = 0.003  # the joined hands into each other deeper than this, m (warning)
HAND_ON_SHARE = 0.9  # a resting palm on the partner for at least this share of the counts
HAND_OFF_LONGEST = 1.0  # ... never off for longer than this, counts
HAND_OFF_MOST = 0.08  # ... and never further off than this, m
ARM_BONE = re.compile(r"^(upperarm|lowerarm|hand|thumb|index|middle|ring|pinky)")
# The passes before SOLVER 17 (the bake's default until 17.3 passes its acceptance).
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
# 17.21 B1: his fingers across her back and a little up (11 degrees above level in her frame,
# toward her far shoulder blade), in the wish and the track's back side alike; was -0.25 (down).
LEAD_FINGERS_UP = 0.20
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
ON_BACK_NEAR = 0.25  # m: a palm laid on the back lands this near the expected back, or missed
LAST: dict = {}  # the last embrace() call's choices, for --trace
# The clip's worst moment for a resting hand, for --worst-still: (count, what).
WORST: dict = {}
CLEAR_FAIL: dict = {}  # the clip's samples with a limb inside the partner, for the anim file
CONTACT_TABLE: dict = {}  # the clip's SOLVER 17.2 measures, for the anim file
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
    # SOLVER 17.8: her wrist this share of her arm's length from her shoulder, on her track; her
    # elbow toward his right, this many degrees under level.
    "reach": 0.75,
    "elbow_drop": 35.0,
}
# The joined hands, palm to palm with the fingers up: palm centres this far apart (two hands'
# half thickness each), the wrists this far under the grip; hers sits a little higher.
JOINED_GAP = 0.045  # where the solver's grip puts the wrists; join_hands closes it (17.12)
GRIP_APART_TRIES = 8  # the wrists moved apart by the depth found, until it is gone
GRIP_APART_DONE = 0.0005  # 0.05 mm: the palms touch
GRIP_APART_SHORT = [0.0]  # deepest the palms stayed in after parting (printed)
GRIP_PLANE_OFF = math.radians(5)  # 17.14: her palm further off his plane: both to the middle
GRIP_PLANE_LEFT = [0.0]  # the most her palm was left off the shared plane (printed)
# 17.15: the grip's plane and her tilt, chosen by what both wrists can do (degrees).
GRIP_TILT_LEAST, GRIP_TILT_MOST, GRIP_TILT_STEP = 60, 90, 5  # her tilt tried
GRIP_YAW_MOST, GRIP_YAW_STEP = 30, 10  # the grip's normal turned from across about the vertical
GRIP_TILT_WISH = 90  # her tilt wished: her fingers across his palm to the web (20.13 item 25)
# 17.21 A1: his hand a shelf, not a wall. His palm's normal lifted from level (wished 30) and
# his fingers turned about that normal (wished 0); both weigh half of the plane and the tilt.
GRIP_SHELF_MOST, GRIP_SHELF_STEP, GRIP_SHELF_WISH = 45, 15, 30
GRIP_ROLL_MOST, GRIP_ROLL_STEP = 60, 15
GRIP_HALF = 0.5
GRIP_BEND_SPARE = math.radians(5)  # fingers within WRIST_BEND less this of their forearm
GRIP_EXCESS = [0.0]  # the most a chosen grip still bends past that (printed)
GRIP_KEPT: dict = {}  # 17.21 A2: the clip's one candidate, and what the samples said of it
# Her knuckles this far short of his palm's edge between index and thumb; 20.13 item 25: past it,
# so that her fingers fold over it (was 0.01 short).
GRIP_WEB = -0.02
GRIP_THUMB_OPEN = math.radians(42)  # both thumbs opened this far before her hand is placed
# Her fingers over the web, at most; 20.13 item 25: folded at the middle joint most.
GRIP_HERS_OVER = (38.0, 90.0, 50.0)
GRIP_HER_THUMB_OPEN = math.radians(15)  # 20.13 item 25: her thumb lifted off his palm this far
THUMB_GRIP = (math.degrees(GRIP_HER_THUMB_OPEN) + 20.0, 60.0, 50.0)  # from opened
# SOLVER 17.23: his thumb's opening is taken back until it touches her hand (the degrees
# kept in his hand's curls as THUMB_BACK + the side letter), then it closes on her at most
# this.
THUMB_BACK = "thumb_back"
THUMB_HOLD = (70.0, 90.0, 80.0)  # 20.13 item 25: onto her hand (was 20, 45, 45)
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
    # Her left hand on his shoulder, from above and behind it: the thumb between them shows.
    "shoulder": ((-0.15, 0.15, 0.45), 40, None),
    # His right hand on her, wherever the couple faces (SOLVER 17.16): from behind her, and
    # from his right; her hair is hidden for the first.
    "back_hand": ((0.3, 1.0, 0.15), 50, None),
    "right_hand": ((1.0, 0.1, 0.15), 50, None),
}
# Views that follow a point in the role's chest frame instead of the midpoint in world axes: the
# joined hands and his resting hand, wherever the couple faces. The offset is x to the role's
# right, y forward, as the world views' for a couple facing +Y (seen in the stills: (0.1, -1.0)
# from his right hand looks at his back).
FOLLOW = {
    "grip": ("leader", "left"),
    "shoulder": ("follower", "left"),
    "back_hand": ("leader", "right"),
    "right_hand": ("leader", "right"),
}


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


NECK_BACK_MOST = math.radians(40)  # SOLVER 20.11, item 10: the neck tilts back no further


def neck_back(full, closed, toward, lean: float, out: float, neck: float) -> float:
    """SOLVER 20.11, item 10: how far the neck tilts back (radians, the head turned forward as
    much, so that it stays upright) for the head to move as the upper spine does. ``full`` and
    ``closed``: the upper spine to the neck's base with the whole lean and with the closed lean
    only; ``toward``: the lean's direction along the floor; ``lean``: the whole lean, ``out``
    its share over the closed lean; ``neck``: the neck's length. The neck leans half the lean
    forward before it: with the closed lean it would lean half of ``lean - out``."""
    if out <= 0.0 or neck <= 1e-6:
        return 0.0
    d = max((full - closed).dot(toward), 0.0)
    s = math.sin((lean - out) / 2) - d / neck
    return min(max(lean / 2 - math.asin(max(-1.0, min(1.0, s))), 0.0), NECK_BACK_MOST)


def stood_up(m: Matrix, rest: Matrix, share: float) -> Matrix:
    """SOLVER 20.11, item 10: bone ``m`` turned about its head by ``share`` of the turn that
    brings its rest's up back to the world's (no turn about the vertical)."""
    up = (m @ rest.inverted()).to_3x3() @ UP
    axis = up.cross(UP)
    if axis.length < 1e-9:
        return m
    return tilt(m, axis.normalized(), up.angle(UP, 0.0) * share)


def head_tilt(dancer, posed: dict[str, Matrix]) -> float:
    """SOLVER 20.11, item 10: degrees the head bone is turned off upright, its rest's up against
    the world's (the turns about the vertical left out)."""
    delta = posed["head"] @ dancer.rest["head"].inverted()
    return math.degrees((delta.to_3x3() @ UP).angle(UP, 0.0))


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


def finger_hinge(along, palm):
    """SOLVER 17.18: a finger is a hinge. The one axis all three of its joints turn about,
    positive toward the palm: ``along`` (its first bone, straight as the hand carries it; a
    thumb's after it is opened or laid) across ``palm`` (the palm's normal). The joints' own
    turning does not move it, so 70, 60 and 40 degrees close a finger by 170, in a plane; taken
    joint by joint from the bone as carried, the axis wandered and a third joint bent back.
    A unit tuple, or None where the bone lies along the normal. Plain tuples and math."""
    a = (
        along[1] * palm[2] - along[2] * palm[1],
        along[2] * palm[0] - along[0] * palm[2],
        along[0] * palm[1] - along[1] * palm[0],
    )
    n = math.sqrt(sum(c * c for c in a))
    return tuple(c / n for c in a) if n > 1e-9 else None


def curl_chain(points, axis, curls):
    """A finger's straight chain (each joint's head, then the tip) curled about its hinge
    ``axis`` (``finger_hinge``): joint ``j`` turns every point after its head by ``curls[j]``
    degrees, positive toward the palm. The curled points. Plain tuples and math."""

    def turn(v, deg):  # Rodrigues, about the unit axis
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        k = axis
        kv = (k[1] * v[2] - k[2] * v[1], k[2] * v[0] - k[0] * v[2], k[0] * v[1] - k[1] * v[0])
        d = sum(x * y for x, y in zip(k, v, strict=True))
        return tuple(v[i] * c + kv[i] * s + k[i] * d * (1 - c) for i in range(3))

    out = [tuple(p) for p in points]
    for j, deg in enumerate(curls):
        head = out[j]
        for i in range(j + 1, len(out)):
            rel = turn(tuple(p - h for p, h in zip(out[i], head, strict=True)), deg)
            out[i] = tuple(h + r for h, r in zip(head, rel, strict=True))
    return out


def wrist_most(role: str, side: str) -> float:
    """SOLVER 17.24 item 2: how far a wrist may bend from its forearm: WRIST_REST for his
    resting right hand in every clip (17.23: only where it was laid on its fingers),
    WRIST_BEND for every other hand."""
    return WRIST_REST if (role, side) == RESTING_HIS else WRIST_BEND


def fingers_from_arm(axis, out, wish, share=1.0, side=WRIST_SIDE, most=WRIST_BEND):
    """SOLVER 17.16, ruling after item 0: a resting hand's fingers on the partner from its
    forearm. ``axis``: the forearm, elbow to wrist; ``out``: the surface's outward direction
    under the palm (the palm's reverse); ``wish``: the fingers as laid (``lay_hand``'s, held);
    ``share``: how much of the raw wish lay in the surface. D is the laid fingers' angle from the
    forearm's projection about ``out``; they are turned about ``out`` to ``psi`` = g(|D|) *
    min(1, share / WISH_FULL) with D's sign, g(x) = x up to ``side`` and down to nothing at 180;
    over ``most`` of elevation they are brought toward the forearm to at most 90 * (90 - e) /
    (90 - most) degrees from it. Returns (fingers, palm, elevation, bend asked): ``wish`` itself
    where the wrist reaches it (|D| at most ``side``, share at least WISH_FULL, elevation at most
    ``most``), the palm as given (``-out``, never squared here); fingers and bend None above
    WRIST_POLE, where the forearm's projection says nothing. Plain tuples and math, no state."""

    def unit(v):
        n = math.sqrt(sum(c * c for c in v))
        return tuple(c / n for c in v) if n > 1e-12 else (0.0, 0.0, 0.0)

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    palm = tuple(-c for c in out)
    a, o = unit(axis), unit(out)
    s = dot(a, o)
    e = math.asin(min(1.0, abs(s)))
    if e > WRIST_POLE:
        return None, palm, e, None
    u = unit(tuple(x - c * s for x, c in zip(a, o, strict=True)))  # a straight wrist laid flat
    across = cross(o, u)  # u turned a quarter about out
    k = dot(wish, o)
    v = tuple(w - c * k for w, c in zip(wish, o, strict=True))  # the laid fingers on the surface
    d = math.atan2(dot(across, v), dot(u, v)) if dot(v, v) > 1e-18 else 0.0
    g = abs(d) if abs(d) <= side else side * (math.pi - abs(d)) / (math.pi - side)
    psi = math.copysign(g * min(1.0, share / WISH_FULL), d)
    fingers = wish
    if psi != d:  # out of reach: about out by psi - D (Rodrigues)
        c, sn = math.cos(psi - d), math.sin(psi - d)
        ow = cross(o, wish)
        fingers = tuple(
            w * c + x * sn + oc * k * (1 - c) for w, x, oc in zip(wish, ow, o, strict=True)
        )
    f = unit(fingers)
    bend = math.acos(max(-1.0, min(1.0, dot(a, f))))
    if e > most:
        cap = (math.pi / 2) * (math.pi / 2 - e) / (math.pi / 2 - most)
        if bend > cap:  # toward the forearm, in the plane of the two
            ortho = unit(tuple(x - y * dot(a, f) for x, y in zip(f, a, strict=True)))
            fingers = tuple(
                math.cos(cap) * x + math.sin(cap) * y for x, y in zip(a, ortho, strict=True)
            )
            bend = cap
    return fingers, palm, e, bend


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
        from mathutils.kdtree import KDTree

        self.dancer = dancer
        depsgraph = bpy.context.evaluated_depsgraph_get()
        verts: list[Vector] = []
        faces: list[tuple[int, ...]] = []
        rim: set[int] = set()  # where the left-out arm was cut away: kept and left-out faces meet
        for obj in dancer.rig.children:
            if obj.type != "MESH" or obj.get("MhObjectType") not in ("Basemesh", "Clothes"):
                continue
            ev = obj.evaluated_get(depsgraph)
            mesh = ev.to_mesh()
            mw = ev.matrix_world
            names = {g.index: g.name for g in obj.vertex_groups}
            # The arms hang in the rest pose where the posed partner's arms and flanks go: leave
            # out every vertex that mostly follows an arm bone.
            bones = dancer.rig.data.bones
            arm = [ARM_BONE.match(main_bone(v, names, bones)) is not None for v in mesh.vertices]
            base = len(verts)
            verts.extend(mw @ v.co for v in mesh.vertices)
            kept: set[int] = set()
            cut: set[int] = set()
            for poly in mesh.polygons:
                if any(arm[i] for i in poly.vertices):
                    cut.update(poly.vertices)
                else:
                    faces.append(tuple(base + i for i in poly.vertices))
                    kept.update(poly.vertices)
            rim.update(base + i for i in kept & cut)
            ev.to_mesh_clear()
        self.tree = BVHTree.FromPolygons(verts, faces)
        self.rim = KDTree(max(len(rim), 1))
        for n, i in enumerate(sorted(rim)):
            self.rim.insert(verts[i], n)
        if not rim:
            self.rim.insert(Vector((1e6, 1e6, 1e6)), 0)
        self.rim.balance()

    def frames(self, posed: dict[str, Matrix]) -> list[tuple[Vector, Vector, Matrix]]:
        """Each probe bone posed: (head, head to tail, rest-to-posed inverse), for many
        queries against one pose (``signed_in``)."""
        d = self.dancer
        out = []
        for name in self.BONES:
            m = posed[name] if name in posed else d.carried(name, posed)
            delta = m @ d.rest[name].inverted()
            tail = delta @ d.tail[name]
            out.append((m.translation.copy(), tail - m.translation, delta.inverted()))
        return out

    def signed_in(
        self, frames: list[tuple[Vector, Vector, Matrix]], point: Vector
    ) -> tuple[float, bool]:
        """``signed`` against a pose's ``frames``, with the hole rule of ``inside``: a point
        under the surface is in doubt where its nearest surface is within CAPSULE_NEAR of the
        rim the left-out arms leave, or where the rays find it outside. Returns (distance,
        negative inside; in doubt)."""
        best, inv = math.inf, None
        for head, seg, m_inv in frames:
            ll = seg.length_squared
            k = 0.0 if ll < 1e-12 else min(max((point - head).dot(seg) / ll, 0.0), 1.0)
            dist = (point - head - seg * k).length
            if dist < best:
                best, inv = dist, m_inv
        q = inv @ point
        loc, normal, _, dist = self.tree.find_nearest(q)
        if loc is None:
            return math.inf, False
        if (q - loc).dot(normal) >= 0:
            return dist, False
        if self.rim.find(loc)[2] < CAPSULE_NEAR:
            return dist, True
        votes = 0
        for direction in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1))):
            crossings, origin = 0, q.copy()
            for _ in range(64):
                hit, *_ = self.tree.ray_cast(origin, direction, 4.0)
                if hit is None:
                    break
                crossings += 1
                origin = hit + direction * 1e-4
            votes += crossings % 2
        return (-dist, False) if votes >= 2 else (dist, True)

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

    def nearest_bone(self, posed: dict[str, Matrix], point: Vector) -> str:
        """The probe bone nearest to ``point``, for the reports."""
        d = self.dancer
        best, best_name = math.inf, ""
        for name in self.BONES:
            m = posed[name] if name in posed else d.carried(name, posed)
            head = m.translation
            seg = (m @ d.rest[name].inverted()) @ d.tail[name] - head
            k = 0.0 if seg.length_squared < 1e-12 else (point - head).dot(seg) / seg.length_squared
            dist = (point - (head + seg * min(max(k, 0.0), 1.0))).length
            if dist < best:
                best, best_name = dist, name
        return best_name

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


def main_bone(v, names: dict[int, str], bones) -> str:
    """The bone a vertex follows most. Not its heaviest group: MakeHuman's meshes also carry
    groups that are no bone ("Left", "Right", "Mid", helpers), at full weight, and those hid
    every arm vertex of the body from the probe (found for SOLVER 17.2)."""
    best, name = 0.0, ""
    for g in v.groups:
        n = names.get(g.group, "")
        if g.weight > best and n in bones:
            best, name = g.weight, n
    return name


def point_segment(p: Vector, a: Vector, b: Vector) -> tuple[float, Vector]:
    """The distance from ``p`` to the segment ``a``-``b``, and the nearest point on it."""
    ab = b - a
    ll = ab.length_squared
    k = 0.0 if ll < 1e-12 else min(max((p - a).dot(ab) / ll, 0.0), 1.0)
    near = a + ab * k
    return (p - near).length, near


def arm_radii(dancer: Dancer) -> dict[str, dict[str, list[float]]]:
    """Each arm's thickness at each quarter of the upper arm and of the forearm, clothes
    included (SOLVER 17.2): the mean distance from the bone of the rest mesh's vertices that
    follow it most. A quarter with no vertex keeps ARM_RADIUS."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    h = dancer.head_rest
    bones = {}
    for s in "lr":
        bones[s, "upper"] = (h(f"upperarm_{s}"), h(f"lowerarm_{s}"))
        bones[s, "fore"] = (h(f"lowerarm_{s}"), h(f"hand_{s}"))
    sums = {key: [[0.0, 0] for _ in range(4)] for key in bones}
    for obj in dancer.rig.children:
        if obj.type != "MESH" or obj.get("MhObjectType") not in ("Basemesh", "Clothes"):
            continue
        names = {g.index: g.name for g in obj.vertex_groups}
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        mw = ev.matrix_world
        for v in mesh.vertices:
            name = main_bone(v, names, dancer.rig.data.bones)
            part = (
                "upper"
                if name.startswith("upperarm")
                else "fore"
                if name.startswith("lowerarm")
                else None
            )
            if part is None or name[-2:] not in ("_l", "_r"):
                continue
            a, b = bones[name[-1], part]
            p = mw @ v.co
            ab = b - a
            k = (p - a).dot(ab) / max(ab.length_squared, 1e-12)
            # A ring at the middle of each quarter (SOLVER 17.2), not the whole quarter: the
            # quarter at the shoulder took in the shoulder's cap and read 7 cm.
            q = min(int(k * 4), 3) if 0.0 <= k <= 1.0 else -1
            if q >= 0 and abs(k - (q + 0.5) / 4) <= RING_HALF:
                cell = sums[name[-1], part][q]
                cell[0] += (p - (a + ab * k)).length
                cell[1] += 1
        ev.to_mesh_clear()
    out: dict[str, dict[str, list[float]]] = {"l": {}, "r": {}}
    for (s, part), cells in sums.items():
        default = [ARM_RADIUS["upper"]] * 4 if part == "upper" else list(ARM_RADIUS["fore"])
        out[s][part] = [c[0] / c[1] if c[1] else d for c, d in zip(cells, default, strict=True)]
    return out


class Body:
    """A dancer's body as the partner's limbs meet it (SOLVER 17.2): the probe's surface for
    the torso, neck and head, and capsules for both arms and both hands, which fill the holes
    the probe leaves. The check and the solver both measure with it."""

    def __init__(self, dancer: Dancer):
        self.dancer = dancer

    def capsules(self, posed: dict[str, Matrix]) -> list[tuple[Vector, Vector, float, str]]:
        """Both arms, a capsule per quarter of each bone with its measured radius, and the
        hands where their fingers are posed: (from, to, radius, part)."""
        d = self.dancer

        def at(name: str) -> Vector:
            return (posed[name] if name in posed else d.carried(name, posed)).translation

        out = []
        for side, s in ARMS.items():
            shoulder, elbow, wrist = at(f"upperarm_{s}"), at(f"lowerarm_{s}"), at(f"hand_{s}")
            for part, a, b in (("upper arm", shoulder, elbow), ("forearm", elbow, wrist)):
                radii = d.arm_radii[s]["upper" if part == "upper arm" else "fore"]
                for i, r in enumerate(radii):
                    out.append((a.lerp(b, i / 4), a.lerp(b, (i + 1) / 4), r, f"{side} {part}"))
            if f"index_03_{s}" in posed:
                out += [(a, b, r, f"{side} hand") for a, b, r in d.capsules(side, posed)]
        return out

    def shape(self, posed: dict[str, Matrix]) -> tuple:
        """The body in one pose, for many queries: the probe's frames, and the capsules with
        a bounding sphere each (middle, half length plus radius)."""
        caps = [
            (a, b, r, part, (a + b) / 2, (b - a).length / 2 + r)
            for a, b, r, part in self.capsules(posed)
        ]
        return self.dancer.probe.frames(posed), caps

    def gaps(
        self, posed: dict[str, Matrix], spheres: list[tuple[Vector, float]], shape=None
    ) -> list[tuple[float, str]]:
        """Each sphere's gap from this body, negative inside it, and what of the body is
        nearest: "body" (torso, neck, head) or an arm or hand. A sphere is (point, radius) or
        (point, radius, skin, contact): ``skin`` is kept off every part of the body except
        those in ``contact``, which it may lie on (SOLVER 17.7, the contact pairs).
        ``shape``: this pose's ``shape``, when many calls share one pose."""
        frames, caps = shape or self.shape(posed)
        probe = self.dancer.probe
        out = []
        for sphere in spheres:
            point, radius = sphere[0], sphere[1]
            skin, contact = (sphere[2], sphere[3]) if len(sphere) > 2 else (0.0, ())
            best, what, near = math.inf, "body", math.inf
            for a, b, r, part, mid, bound in caps:
                if (point - mid).length - bound - skin >= best:
                    continue
                dist = point_segment(point, a, b)[0] - r
                near = min(near, dist)
                g = dist - (0.0 if part in contact else skin)
                if g < best:
                    best, what = g, part
            d, doubt = probe.signed_in(frames, point)
            if doubt and near < CAPSULE_NEAR:
                d = math.inf  # near a hole of the surface: the capsule there decides
            d -= 0.0 if "body" in contact else skin
            if d < best:
                best, what = d, "body"
            out.append((best - radius, what))
        return out

    def gap(
        self, posed: dict[str, Matrix], point: Vector, radius: float, shape=None
    ) -> tuple[float, Vector]:
        """One sphere's gap, and the direction out of the body that increases it."""
        shape = shape or self.shape(posed)
        ((g, what),) = self.gaps(posed, [(point, radius)], shape)
        if what != "body":
            dist, near = min(
                (point_segment(point, c[0], c[1]) for c in shape[1] if c[3] == what),
                key=lambda x: x[0],
            )
            if dist > 1e-9:
                return g, (point - near).normalized()
        h = 0.002
        grad = Vector(
            [
                self.gaps(posed, [(point + e * h, radius)], shape)[0][0]
                - self.gaps(posed, [(point - e * h, radius)], shape)[0][0]
                for e in (Vector((1, 0, 0)), Vector((0, 1, 0)), Vector((0, 0, 1)))
            ]
        )
        ok = grad.length > 1e-9 and all(math.isfinite(x) for x in grad)
        return g, grad.normalized() if ok else UP.copy()


class Dancer:
    def __init__(self, rig: bpy.types.Object, data: dict):
        self.rig = rig
        self.data = data
        self.role = rig["tango_role"]
        self.rolls: dict[str, float] = {}  # each hand's last palm roll (pose_hand, in order)
        self.bend_most: dict[str, float] = {}  # the most each wrist was asked to bend (radians)
        # 17.18: per hand ("l", "r"), each finger joint's curl as last posed (degrees about its
        # hinge), with THUMB_LAY the thumb's turn toward the index; and the degrees a given
        # curl had to open further to be clear (CURL_EXTRA), per joint, as last posed.
        self.curls: dict[str, dict[str, float]] = {"l": {}, "r": {}}
        self.extra: dict[str, dict[str, float]] = {"l": {}, "r": {}}
        # SOLVER 17.24, item 12 of 20.11: the joints the last curl_fingers left inside, a side
        self.short: dict[str, list[str]] = {"l": [], "r": []}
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
        # SOLVER 18.4, 1: the sole in front of each ball at rest (the rest foot stands flat and
        # faces -Y), every point of the shoe within TOE_SOLE of the floor there; at least the
        # toe bone's tip on the floor. His oxford reaches 3.6 cm past the bone.
        self.toe_sole = {}
        shoes = [o for o in rig.children if o.type == "MESH" and is_shoe(o.name)]
        for s, sign in (("l", 1.0), ("r", -1.0)):
            tip = self.tail[f"ball_{s}"]
            ball_y = rig.matrix_world @ rig.data.bones[f"ball_{s}"].head_local
            points = [Vector((tip.x, tip.y, 0.0))]
            for o in shoes:
                for v in o.data.vertices:
                    w = o.matrix_world @ v.co
                    if (w.x > 0) == (sign > 0) and w.y < ball_y.y and w.z < TOE_SOLE:
                        points.append(w)
            inv = self.rest[f"ball_{s}"].inverted()
            self.toe_sole[s] = [inv @ p for p in points[:: max(1, len(points) // 60)]]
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
        # The knuckles from the wrist at rest, along the hand and across it (SOLVER 17.4).
        self.palm_rest = {}
        for s in "lr":
            knuckles, out = self.hand_rest[s]
            across = knuckles.cross(out)
            self.palm_rest[s] = [
                (
                    (h(f"{f}_01_{s}") - h(f"hand_{s}")).dot(knuckles),
                    (h(f"{f}_01_{s}") - h(f"hand_{s}")).dot(across),
                )
                for f in FINGERS
            ]
        # SOLVER 17.19 C: the fingertips of the straight fingers from the wrist at rest, along
        # the hand and across it: each finger's length from its knuckle, along the middle
        # finger (FINGER_CLOSE draws them parallel to it).
        self.tip_rest = {}
        for s in "lr":
            knuckles, out = self.hand_rest[s]
            across = knuckles.cross(out)
            mid = self.tail[f"middle_03_{s}"] - h(f"middle_01_{s}")
            d = Vector((mid.dot(knuckles), mid.dot(across)))
            d = d.normalized() if d.length > 1e-9 else Vector((1.0, 0.0))
            tips = []
            for (a, b), f in zip(self.palm_rest[s], FINGERS, strict=True):
                length = sum(
                    (self.tail[f"{f}_0{j}_{s}"] - h(f"{f}_0{j}_{s}")).length for j in (1, 2, 3)
                )
                tips.append((a + d.x * length, b + d.y * length))
            self.tip_rest[s] = tips
        self.back_depth = self._back_depth()
        eyes = [o for o in rig.children if o.type == "MESH" and "high-poly" in o.name]
        pts = [o.matrix_world @ v.co for o in eyes for v in o.data.vertices]
        self.eyes_rest = sum(pts, Vector()) / len(pts) if pts else self.head_rest("head")
        self.probe = Probe(self)
        self.arm_radii = arm_radii(self)
        print(
            f"NOTE {self.role} arm radii (cm, shoulder to wrist): "
            + "; ".join(
                f"{s} " + " ".join(f"{r * 100:.1f}" for r in v["upper"] + v["fore"])
                for s, v in self.arm_radii.items()
            )
        )
        self.body = Body(self)
        for pb in rig.pose.bones:
            pb.rotation_mode = "QUATERNION"
        self.last_q: dict[str, Quaternion] = {}
        self._toe_pitches: dict[tuple[str, str], list[float]] = {}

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
        out = min(d["lean_out"][k], lean) if "lean_out" in d else 0.0
        back = 0.0
        if out > 1e-6:  # SOLVER 20.11, item 10: where the neck would be with the closed lean
            closed = dict(posed)
            for name in SPINE:
                m = twist(self.carried(name, closed), chest / len(SPINE))
                closed[name] = tilt(m, axis, (lean - out) / len(SPINE))
        for name in SPINE:
            m = twist(self.carried(name, posed), chest / len(SPINE))
            posed[name] = tilt(m, axis, lean / len(SPINE))
        if out > 1e-6:
            back = neck_back(
                self.carried(NECK[0], posed).translation - posed[SPINE[-1]].translation,
                self.carried(NECK[0], closed).translation - closed[SPINE[-1]].translation,
                toward,
                lean,
                out,
                (self.head_rest(NECK[1]) - self.head_rest(NECK[0])).length,
            )
        head = wrap(d["head_yaw"][k] - d["chest_yaw"][k])
        for name, more in zip(NECK, (-back, back), strict=True):
            m = twist(self.carried(name, posed), head / len(NECK))
            posed[name] = tilt(m, axis, -lean / len(NECK) + more)
        if out > 1e-6:
            # 20.11, item 10: the head as upright as in the closed embrace. Tilting back about
            # the lean's axis after the head's turn leaves a tilt of up to 7 degrees where the
            # head is turned from the chest; the out-share of it is taken out.
            posed[NECK[1]] = stood_up(posed[NECK[1]], self.rest[NECK[1]], min(out / lean, 1.0))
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
            head = posed[f"calf_{s}"] @ (
                self.rest[f"calf_{s}"].inverted() @ self.head_rest(f"foot_{s}")
            )
            posed[f"foot_{s}"], toes, lateral = self.foot_at(s, f, k, head)
            # SOLVER 18.4, 1: a tipped foot turns about the ball; its toes bend up only as far
            # as keeps the sole under the toe tip on the floor, not through it.
            toes = toes_bent(toes, lateral, toe_need(toes, self.toe_sole[s], lateral))
            # ... and their pitch over the floor changes no faster than TOE_PITCH_RATE: they stay
            # up a little longer, or go up a little earlier, instead (as the ball left the floor
            # at the end of a tip-toe the need fell from 70 degrees to none in one sample; her
            # toes turned 48 degrees in one anim sample in molinete_right).
            own = toe_pitch(toes, lateral)
            lift = toe_lift(self.toe_pitches(s, foot), k, own) - own
            posed[f"ball_{s}"] = toes_bent(toes, lateral, lift)
        return posed, fwd

    def foot_at(self, s: str, f: dict, k: int, head: Vector) -> tuple[Matrix, Matrix, Vector]:
        """A foot at sample ``k`` with its head at ``head``: (foot, toes before they are kept out
        of the floor, the foot's lateral axis). ``f``: the foot's data in the poses."""
        foot_yaw = f["yaw"][k]
        foot_fwd = Vector((math.cos(foot_yaw), math.sin(foot_yaw), 0.0))
        # The foot: the rest foot (flat, facing -Y) tilted heel-up by alpha, then turned.
        alpha = self.data["rest_angle"] - f["pitch"][k]
        turn = rot_z(foot_yaw + math.pi / 2) @ Matrix.Rotation(alpha, 4, "X")
        rest_foot = self.rest[f"foot_{s}"]
        m = turn @ Matrix.Translation(-rest_foot.translation) @ rest_foot
        m.translation = head
        # Toes: flat on the floor while the ball is down, rigid with the foot in the air.
        toes = self.carried(f"ball_{s}", {f"foot_{s}": m})
        flat_w = toe_flat([b[2] for b in f["ball"]], k)
        if flat_w > 0:
            rest_ball = self.rest[f"ball_{s}"]
            flat = (
                rot_z(foot_yaw + math.pi / 2)
                @ Matrix.Translation(-rest_ball.translation)
                @ rest_ball
            )
            q = toes.to_quaternion().slerp(flat.to_quaternion(), flat_w)
            at = toes.translation.copy()
            toes = q.to_matrix().to_4x4()
            toes.translation = at
        return m, toes, UP.cross(foot_fwd).normalized()

    def toe_pitches(self, s: str, foot: str) -> list[float]:
        """Each sample's toes' pitch over the floor (``toe_pitch``), kept out of the floor,
        read from the poses alone: the foot's head at its ankle target, where the leg puts it.
        Once per foot."""
        if (s, foot) not in self._toe_pitches:
            f = self.data["feet"][foot]
            pitches = []
            for k in range(len(f["ankle"])):
                _, toes, lateral = self.foot_at(s, f, k, Vector(f["ankle"][k]))
                toes = toes_bent(toes, lateral, toe_need(toes, self.toe_sole[s], lateral))
                pitches.append(toe_pitch(toes, lateral))
            self._toe_pitches[s, foot] = pitches
        return self._toe_pitches[s, foot]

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
        hand jumped 7 cm. The probe leaves the arm out, so the ray can fall through where the
        arm was into the armpit: a hit below the joint is no top, and the top is then the
        upper arm's ring above the joint."""
        if getattr(self, "_top", None) is None:
            shoulder = self.head_rest("upperarm_r")
            right = self.forward.cross(UP)
            hit = self.probe.hit(self.rest, shoulder + UP * 0.4 - right * 0.03, -UP, shoulder)
            if hit is not None and (hit[0] - shoulder).length < TOP_NEAR and hit[0].z > shoulder.z:
                self._top = hit[0] + hit[1] * HAND_DEPTH
            else:
                self._top = shoulder + UP * (self.arm_radii["r"]["upper"][0] + HAND_DEPTH)
            print(f"NOTE his shoulder top {(self._top - shoulder).z * 100:+.1f} cm over the joint")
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
        stop=None,
        given: dict[str, float] | None = None,
    ) -> None:
        """Turn the hand so its palm faces ``palm``, sharing the turn with the forearm, point the
        fingers along ``fingers`` as far as the wrist bends, and curl them (round the capsules
        ``against``, if given, stopping where they touch; or, with ``stop(head, tip)``, from
        straight until it says a finger bone touches, SOLVER 17.4; or to the curls ``given``,
        17.18, see ``curl_fingers``)."""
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
        self.bend_most[side] = max(self.bend_most.get(side, 0.0), bend)
        most = wrist_most(self.role, side)
        if bend > most:
            point = axis.slerp(point, most / bend)
        posed[hand] = aim(carried, turn @ knuckles0, turn @ palm0, point, palm)
        self.curl_fingers(side, posed, curl, against, stop, given)

    def curl_fingers(
        self,
        side: str,
        posed: dict[str, Matrix],
        curl: tuple[float, float, float],
        against: list[tuple[Vector, Vector, float]] | None = None,
        stop=None,
        given: dict[str, float] | None = None,
    ) -> None:
        """Curl the fingers of a placed hand anew, from straight (see ``pose_hand``), each
        joint's curl recorded in ``curls``. With ``given`` (17.18: joint -> degrees, and
        THUMB_LAY) no joint is searched: each finger is set to its curls and tested once, and
        opened from them only as far as it takes to be clear (``give_finger``)."""
        s = ARMS[side]
        palm = self.palm(side, posed)  # as placed, made square to the fingers
        self._close_fingers(s, posed)
        curls = self.curls[s] = {}
        self.extra[s] = {}
        self.short[s] = []
        for finger in FINGERS:
            hinge = self.hinge(f"{finger}_01_{s}", posed, palm)  # 17.18: one axis a finger
            if given is not None:
                self.give_finger(finger, s, posed, hinge, given, against, stop)
                continue
            for j, angle in enumerate(curl, start=1):
                name = f"{finger}_0{j}_{s}"
                curls[name] = self._curl(name, posed, palm, angle, against, stop, hinge=hinge)
        # The thumb closes as the fingers do, only until it touches (17.4); where it stands in
        # what the hand rests on (under a palm laid over his shoulder), it is first laid toward
        # the index finger from straight, only as far as it takes to come out; its hinge is
        # taken after that (17.18).
        name = f"thumb_01_{s}"
        posed[name] = self.carried(name, posed)
        curls[THUMB_LAY] = 0.0
        if stop is not None:
            lay = None if given is None else given.get(THUMB_LAY, 0.0)
            curls[THUMB_LAY] = self._thumb_out(s, posed, stop, lay)
        hinge = self.hinge(name, posed, palm, posed[name])
        if given is not None:
            self.give_finger("thumb", s, posed, hinge, given, against, stop, posed[name])
            return
        for j, angle in enumerate(THUMB_CURL, start=1):
            bone = f"thumb_0{j}_{s}"
            start = posed[name] if j == 1 else None
            curls[bone] = self._curl(bone, posed, palm, angle, against, stop, start, hinge)

    def give_finger(
        self,
        finger: str,
        s: str,
        posed: dict[str, Matrix],
        hinge: Vector | None,
        given: dict[str, float],
        against: list[tuple[Vector, Vector, float]] | None = None,
        stop=None,
        start: Matrix | None = None,
    ) -> None:
        """SOLVER 17.18: a finger set to its ``given`` curls about its ``hinge``, from straight
        (its first bone from ``start`` if given, a thumb opened or laid), and tested once by the
        whole-finger test (``stop`` for a resting hand, the capsules ``against`` in the grip).
        Not clear: opened from the given curls, first joint first, CURL_OPEN_STEP at a time,
        each joint at most to -FINGER_OPEN_MOST, until it is; what that took is CURL_EXTRA."""
        names = [f"{finger}_0{j}_{s}" for j in (1, 2, 3)]
        want = [given.get(name, 0.0) for name in names]
        now = list(want)
        if hinge is not None and (stop is not None or against):
            trial = dict(posed)
            trial[names[0]] = self.carried(names[0], trial) if start is None else start
            for name in names[1:]:
                trial[name] = self.carried(name, trial)
            last = trial[names[-1]]
            turn = last.to_3x3() @ self.rest[names[-1]].to_3x3().inverted()
            tip = last.translation + turn @ (
                self.tail[names[-1]] - self.rest[names[-1]].translation
            )
            straight = [tuple(trial[name].translation) for name in names] + [tuple(tip)]
            mine = FINGER_RADIUS[self.role]
            axis = tuple(hinge.normalized())
            depth = CLEAR_FAIL_DEPTH / 2  # 17.19 B: in only where the wrist would be lifted

            def clear(curls: list[float]) -> bool:
                points = [Vector(p) for p in curl_chain(straight, axis, curls)]
                for a, b in zip(points, points[1:], strict=False):
                    if stop is not None and stop(a, b, depth):
                        return False
                    if any(segment_gap(a, b, c, d) < mine + r - depth for c, d, r in against or ()):
                        return False
                return True

            if not clear(now):
                for j in range(3):
                    while now[j] - CURL_OPEN_STEP >= -FINGER_OPEN_MOST - 1e-9 and not clear(now):
                        now[j] -= CURL_OPEN_STEP
                    if clear(now):
                        break
                else:
                    FINGERS_OPEN_SHORT[f"{self.role} {finger}_{s} (given)"] += 1
                    self.short[s].append(f"{self.role} {finger}_{s} (given)")
        for j, name in enumerate(names):
            m = start if j == 0 and start is not None else self.carried(name, posed)
            posed[name] = m if hinge is None else rotate_about(m, hinge, math.radians(now[j]))
            self.curls[s][name] = now[j]
            if want[j] - now[j] > 1e-9:
                self.extra[s][name] = want[j] - now[j]

    def close_onto(
        self, side: str, posed: dict[str, Matrix], gap, given: dict[str, float] | None = None
    ) -> tuple[dict[str, float], dict[str, float]]:
        """SOLVER 20.13, item 6: a resting hand whose palm is on the partner; each finger whose
        tip is further off than FINGER_OFF (``gap(point, radius)``: a sphere's signed gap, m)
        closes at its knuckle, the mirror of 17.11's opening, until its tip lies on the surface
        (``knuckle_closed``); the wrist, the palm and the other joints stay. Every other finger
        whose tip is off is tried the same way and left as it was, for how far it could close.
        With ``given`` (finger -> degrees, the closing at CURL_SPEED, 17.18; ``closing_given``)
        each finger closes by that and opens back from it only as far as it takes to press no
        deeper than FINGER_PRESS. Returns (finger -> degrees closed, for the fingers that closed;
        finger -> degrees each finger could close, every one tried)."""
        s = ARMS[side]
        palm = self.palm(side, posed)
        radius = FINGER_RADIUS[self.role]
        out: dict[str, float] = {}
        could: dict[str, float] = {}
        for finger in FINGERS:
            names = [f"{finger}_0{j}_{s}" for j in (1, 2, 3)]
            if given is not None and given.get(finger, 0.0) <= 0.0:
                continue
            off = gap(self.tip(names[-1], posed), radius)[0] + radius
            if given is None and off <= radius:
                continue  # the tip already lies on her
            hinge = self.hinge(names[0], posed, palm)
            if hinge is None:
                continue
            was = {name: posed[name] for name in names}
            curls = [self.curls[s].get(name, 0.0) for name in names]

            def pose(first: float, names=names, hinge=hinge, curls=curls) -> None:
                for j, name in enumerate(names):
                    angle = first if j == 0 else curls[j]
                    posed[name] = rotate_about(
                        self.carried(name, posed), hinge, math.radians(angle)
                    )

            def trial(first: float, names=names, pose=pose) -> tuple[float, float]:
                pose(first)
                points = [posed[name].translation for name in names[1:]]
                points.append(self.tip(names[-1], posed))
                gaps = [gap(p, radius)[0] for p in points]
                return gaps[-1], min(gaps)

            if given is None:
                got = knuckle_closed(trial, curls[0], FINGER_MOST[0], CURL_OPEN_STEP, FINGER_PRESS)
                if got > curls[0] + 1e-9:
                    could[finger] = got - curls[0]
                if off <= FINGER_OFF:
                    got = curls[0]  # not needed here: left as it was
            else:
                got = min(curls[0] + given[finger], FINGER_MOST[0])
                while got > curls[0] + 1e-9 and trial(got)[1] < -FINGER_PRESS:
                    got = max(got - CURL_OPEN_STEP, curls[0])
            if got > curls[0] + 1e-9:
                pose(got)  # not into curls: 17.18's measure stays the fingers' own
                out[finger] = got - curls[0]
            else:
                posed.update(was)
        return out, could

    def hand_reading(self, side: str, posed: dict[str, Matrix], surface) -> dict:
        """SOLVER 20.13, item 12: a resting hand on ``surface`` (a PosedSurface) as the laying
        reads it: the palm's gap as ``palm_on`` takes it, and each fingertip's distance as
        ``close_onto`` takes it (the tip sphere's gap plus its radius: the tip's point), with
        the mesh nearest to each. Returns {"palm": (m, mesh), finger: (m, mesh)}."""
        s = ARMS[side]
        on_fingers = ON_FINGERS[0] and self.role == "leader"
        parts = ("knuckle",) if on_fingers else ("wrist", "palm", "knuckle")
        palm = (math.inf, "-")
        for p, r, part in self.limb(side, posed)[len(ARM_PARTS) :]:
            if any(w in part for w in parts):
                g, _, mesh, _ = surface.nearest(p)
                if g - r < palm[0]:
                    palm = (g - r, mesh)
        out = {"palm": palm}
        for finger in FINGERS:
            g, _, mesh, _ = surface.nearest(self.tip(f"{finger}_03_{s}", posed))
            out[finger] = (g, mesh)
        return out

    def hold_report(
        self, side: str, posed: dict[str, Matrix], gap, closed: dict[str, float]
    ) -> dict[str, tuple]:
        """SOLVER 20.13, item 11: for each finger of a resting hand whose tip is off the partner
        (as the laying reads it, which Contacts may read further off), what holds it there
        (``hold_cause``): the palm's gap (as
        ``palm_on`` reads it), and its knuckle swept from where it is (its curl and ``closed``,
        item 6's closing) to FINGER_MOST's first joint, CURL_OPEN_STEP at a time, posed as
        ``close_onto`` poses it: the tip's gap and the least gap of its joints and tip at each
        step. The pose is left as it was. Returns finger -> (the tip off, m; the cause; the
        numbers that show it)."""
        s = ARMS[side]
        palm = self.palm(side, posed)
        radius = FINGER_RADIUS[self.role]
        on_fingers = ON_FINGERS[0] and self.role == "leader"
        parts = ("knuckle",) if on_fingers else ("wrist", "palm", "knuckle")
        under = [
            gap(p, r)[0]
            for p, r, part in self.limb(side, posed)[len(ARM_PARTS) :]
            if any(w in part for w in parts)
        ]
        palm_gap = min(under) if under else math.inf
        out: dict[str, tuple] = {}
        for finger in FINGERS:
            names = [f"{finger}_0{j}_{s}" for j in (1, 2, 3)]
            off = gap(self.tip(names[-1], posed), radius)[0] + radius
            if off <= radius:
                continue  # it lies on the partner
            hinge = self.hinge(names[0], posed, palm)
            was = {name: posed[name] for name in names}
            curls = [self.curls[s].get(name, 0.0) for name in names]
            now = curls[0] + closed.get(finger, 0.0)
            sweep = []
            if hinge is not None:
                angle = 0.0
                while now + angle + CURL_OPEN_STEP <= FINGER_MOST[0] + 1e-9:
                    angle += CURL_OPEN_STEP
                    for j, name in enumerate(names):
                        posed[name] = rotate_about(
                            self.carried(name, posed),
                            hinge,
                            math.radians(now + angle if j == 0 else curls[j]),
                        )
                    points = [posed[name].translation for name in names[1:]]
                    points.append(self.tip(names[-1], posed))
                    gaps = [gap(p, radius)[0] for p in points]
                    sweep.append((angle, gaps[-1] + radius, min(gaps)))
                    if gaps[-1] <= 0.0 or min(gaps) < -FINGER_PRESS:
                        break  # the cause is settled (hold_cause)
                posed.update(was)
            out[finger] = (
                off,
                *hold_cause(palm_gap, sweep, FINGER_MOST[0] - now, hinge is None, radius),
            )
        return out

    def hinge(
        self, name: str, posed: dict[str, Matrix], palm: Vector, start: Matrix | None = None
    ) -> Vector | None:
        """A finger's hinge (``finger_hinge``, 17.18) from its first bone ``name``, straight as
        the hand carries it, or ``start`` (a thumb opened or laid)."""
        m = self.carried(name, posed) if start is None else start
        turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
        along = turn @ (self.tail[name] - self.rest[name].translation)
        axis = finger_hinge(tuple(along), tuple(palm))
        return None if axis is None else Vector(axis)

    def _thumb_points(self, s: str, posed: dict[str, Matrix], first: Matrix) -> list:
        """The thumb's three bones, (head, tail), straight from ``first`` (thumb_01)."""
        trial = dict(posed)
        out = []
        for j in (1, 2, 3):
            name = f"thumb_0{j}_{s}"
            m = first if j == 1 else self.carried(name, trial)
            trial[name] = m
            turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
            out.append(
                (
                    m.translation,
                    m.translation + turn @ (self.tail[name] - self.rest[name].translation),
                )
            )
        return out

    def _thumb_out(
        self, s: str, posed: dict[str, Matrix], stop, given: float | None = None
    ) -> float:
        """Turn thumb_01 toward the index finger, step by step, until no bone of the thumb
        touches (``stop``); at most until it lies along the index. With ``given`` (17.18,
        degrees) turned by that much, at most along the index. Returns the degrees turned."""
        name, index = f"thumb_01_{s}", f"index_01_{s}"

        def along(bone: str, m: Matrix) -> Vector:
            turn = m.to_3x3() @ self.rest[bone].to_3x3().inverted()
            return turn @ (self.tail[bone] - self.rest[bone].translation)

        m = posed[name]
        thumb, toward = along(name, m), along(index, self.carried(index, posed))
        axis = thumb.cross(toward)
        if axis.length < 1e-9:
            return 0.0
        total = thumb.angle(toward, 0.0)
        if given is not None:
            turn = min(max(math.radians(given), 0.0), total)
            posed[name] = rotate_about(m, axis, turn)
            return math.degrees(turn)
        steps = max(1, round(math.degrees(total) / GRASP_STEP))
        for i in range(steps + 1):
            turned = rotate_about(m, axis, total * i / steps)
            if not any(stop(a, b) for a, b in self._thumb_points(s, posed, turned)):
                posed[name] = turned
                THUMB_SEEN[f"{i}/{steps}"] += 1
                return math.degrees(total * i / steps)
        posed[name] = rotate_about(m, axis, total)
        hits = [stop(a, b) for a, b in self._thumb_points(s, posed, posed[name])]
        THUMB_SEEN[f"never ({math.degrees(total):.0f} deg; bones in {hits})"] += 1
        return math.degrees(total)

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
        stop=None,
        start: Matrix | None = None,
        hinge: Vector | None = None,
    ) -> float:
        """Curl a finger bone toward the palm by ``degrees``; with capsules to close
        ``against``, only as far as it goes without entering one of them; with ``stop``,
        only as far as ``stop(head, tip)`` is false. From ``start`` if given (a thumb opened
        first, 17.15), else straight as its parent carries it; about the finger's ``hinge``
        (17.18), else about the bone across the palm. Returns the degrees it turned (under 0
        where 17.11 opened it)."""
        m = self.carried(name, posed) if start is None else start
        turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
        along = turn @ (self.tail[name] - self.rest[name].translation)
        bend = along.cross(palm) if hinge is None else hinge  # toward the palm
        if bend.length < 1e-9:
            posed[name] = m
            return 0.0
        if not against and stop is None:
            posed[name] = rotate_about(m, bend, math.radians(degrees))
            return degrees
        mine = FINGER_RADIUS[self.role]
        head = m.translation
        # The finger from this joint to its tip, the bones beyond it straight as they are
        # carried: turning this joint turns them all, so all of them must stay clear (a joint
        # that curls only its own bone carries the rest of the finger into what it holds).
        finger, j, s = name.split("_")
        trial = dict(posed)
        trial[name] = m
        chain = [(head, head + along)]
        for i in range(int(j) + 1, 4):
            bone = f"{finger}_0{i}_{s}"
            mb = trial[bone] = self.carried(bone, trial)
            tb = mb.to_3x3() @ self.rest[bone].to_3x3().inverted()
            chain.append(
                (
                    mb.translation,
                    mb.translation + tb @ (self.tail[bone] - self.rest[bone].translation),
                )
            )

        def clear(angle: float, depth: float = 0.0) -> bool:
            """No bone of the finger deeper than ``depth`` in what it rests on or holds."""
            turn_ = Matrix.Rotation(angle, 3, bend.normalized())
            for a0, a1 in chain:
                a, b = head + turn_ @ (a0 - head), head + turn_ @ (a1 - head)
                if stop is not None and stop(a, b, depth):
                    return False
                if any(segment_gap(a, b, c, d) < mine + r - depth for c, d, r in against or ()):
                    return False
            return True

        if not clear(0.0, FINGER_PRESS):
            # 17.11: a finger that starts inside what it rests on or holds opens away from the
            # palm only as far as it takes to come out, at most FINGER_OPEN_MOST a joint; 17.19
            # B: only where it is pressed in deeper than FINGER_PRESS, until it no longer is,
            # a degree at a time. A finger between touching and that is left straight.
            opened = 0.0
            for i in range(1, round(FINGER_OPEN_MOST / FINGER_OPEN_STEP) + 1):
                opened = -math.radians(FINGER_OPEN_STEP * i)
                if clear(opened, FINGER_PRESS):
                    break
            else:
                FINGERS_OPEN_SHORT[f"{self.role} {name}"] += 1
                self.short[s].append(f"{self.role} {name}")
            posed[name] = rotate_about(m, bend, opened)
            return math.degrees(opened)
        best = 0.0
        steps = max(1, round(degrees / GRASP_STEP))
        for i in range(1, steps + 1):
            angle = math.radians(degrees * i / steps)
            if not clear(angle):
                break
            best = angle
        posed[name] = rotate_about(m, bend, best)
        return math.degrees(best)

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

    def lift_shoulder(self, s: str, posed: dict[str, Matrix], lift: float) -> None:
        """Raise the shoulder joint by ``lift`` (m), turning the clavicle up about the level line
        across it (20.13 item 23, step 10: her shoulder rises as she reaches over his)."""
        name = f"clavicle_{s}"
        clav = posed[name] if name in posed else self.carried(name, posed)
        head = clav.translation.copy()
        shoulder = self.carried(f"upperarm_{s}", {**posed, name: clav}).translation
        arm = shoulder - head
        axis = arm.cross(UP)
        if axis.length < 1e-9 or arm.length < 1e-6 or lift <= 0.0:
            return
        angle = math.asin(min(1.0, lift / arm.length))
        for sign in (1.0, -1.0):
            turned = rotate_about(clav, axis.normalized(), sign * angle)
            up = self.carried(f"upperarm_{s}", {**posed, name: turned}).translation.z
            if up > shoulder.z:
                posed[name] = turned
                return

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
        for side in ARMS:
            self.pose_arm(side, posed, fwd, targets[side], elbows[side])

    def reroll(self, side: str, posed: dict[str, Matrix]) -> None:
        """The forearm's half of the palm's roll (``pose_hand``) put back after ``pose_arm`` has
        made the forearm again without it, the hand as it was: the second look moved arms
        without it, and the wrist wrung by up to half a turn in those samples."""
        roll = self.rolls.get(side)
        if not roll:
            return
        s = ARMS[side]
        lower = f"lowerarm_{s}"
        axis = (
            self.carried(f"hand_{s}", posed).translation - posed[lower].translation
        ).normalized()
        posed[lower] = rotate_about(posed[lower], axis, roll / 2)

    def pose_arm(
        self, side: str, posed: dict[str, Matrix], fwd: Vector, target: Vector, pole_point: Vector
    ) -> None:
        """One arm as a two-bone chain: the wrist on its target, the elbow toward its point."""
        s = ARMS[side]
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

    def tip(self, name: str, posed: dict[str, Matrix]) -> Vector:
        """The tail of a posed bone."""
        m = posed[name] if name in posed else self.carried(name, posed)
        turn = m.to_3x3() @ self.rest[name].to_3x3().inverted()
        return m.translation + turn @ (self.tail[name] - self.rest[name].translation)

    def limb(self, side: str, posed: dict[str, Matrix]) -> list[tuple[Vector, float, str]]:
        """An embracing arm with its hand as spheres (point, radius, part), SOLVER 17.2: the
        eight arm points, their radii widened by SKIN_GAP, then the hand (wrist, palm,
        knuckles, every finger and thumb joint and tip), which may touch the partner. The palm
        spheres are those whose part starts with "wrist", "palm" or ends with "knuckle"."""
        s = ARMS[side]
        out = [
            (p, r, part) for (p, r), part in zip(self.arm_points(s, posed), ARM_PARTS, strict=True)
        ]
        wrist = posed[f"hand_{s}"].translation
        out.append((wrist.copy(), PALM_RADIUS, "wrist"))
        finger = FINGER_RADIUS[self.role]
        for f in FINGERS:
            knuckle = posed[f"{f}_01_{s}"].translation
            out.append((wrist.lerp(knuckle, 0.5), PALM_RADIUS, f"palm ({f})"))
            out.append((knuckle.copy(), PALM_RADIUS, f"{f} knuckle"))
        out.append((posed[f"thumb_01_{s}"].translation.copy(), finger, "thumb base"))
        for f in (*FINGERS, "thumb"):
            for j in (2, 3):
                out.append((posed[f"{f}_0{j}_{s}"].translation.copy(), finger, f"{f} joint {j}"))
            out.append((self.tip(f"{f}_03_{s}", posed), finger, f"{f} tip"))
        return out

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


# SOLVER 17.3, 17.4: each resting arm solved clear of the partner, the hand laid on what it
# finds. Three freedoms an arm, tried in this order: the elbow's swing about the line from
# shoulder to wrist (phi), the hand's place on its track (t), its height off the surface (h).
CLEAR_TS = tuple(i / 5 - 1 for i in range(11))  # the track, back end -1, home 0, arm end 1
# SOLVER 17.17: his hand stays on her back. His track ends here, 3 cm short of her side; the leg
# up to her upper arm is closed to the table and to the give's wish alike.
HIS_T_MOST = 0.2
HIS_TS = tuple(t for t in CLEAR_TS if t <= HIS_T_MOST + 1e-9)  # his table's rows
CLEAR_PHIS = tuple(math.radians(10 * j - 60) for j in range(13))  # about the wished elbow
HER_PHIS = tuple(math.radians(15 * j - 90) for j in range(13))  # 17.8: about her home, +-90 deg
CLEAR_EVERY = 2  # the table on every second sample; the path between them interpolated
CLEAR_T_COST = 5.0  # a cell of t costs five of phi: an elbow moves before a hand does
CLEAR_INSIDE_COST = 1000.0  # a cm inside: entered only when no clear cell can be reached
CLEAR_UNDER_CM = 10.0  # her arm under his costs as much as this many cm inside
# SOLVER 20.13, item 23: her path moves her hand along her track before it turns her elbow up (a
# cell of phi above the wish costs five cells of t, 5 x CLEAR_T_COST; turned down, one as
# before), and takes a cell with her elbow high only where no clear cell without that is at hand:
# it costs as much as 0.1 cm inside. High, for the path: more than HER_PATH_HIGH above her own
# shoulder joint, 1 cm under the warned line HER_ELBOW_HIGH so that what is laid between two
# table samples stays under it (step 6); HER_LAST_HIGH where no place of an open stretch has a
# clear cell under HER_PATH_HIGH (step 6's last resort, each sample printed).
HER_UP_COST = 25.0
HER_ELBOW_HIGH = 0.06  # m, warned (ELBOW_HIGH)
HER_PATH_HIGH = 0.05  # m
HER_LAST_HIGH = 0.10  # m: step 7 (ruling 2), never over this in any clip, at any sample
HER_MARK_COST = 100.0  # a cell over the path's line (step 6's HER_HIGH_COST, renamed)
HER_HOLD_COST = 1.0e6  # step 6: in an open stretch her path keeps the kept place's row
HER_OUT_COST = 1.0e9  # step 7 (ruling 2): a cell with her elbow over HER_LAST_HIGH is out
# Step 7b (ruling 3): where no cell of her table is clear, a cell costs its depth (cm) plus this
# many cm a cm of her elbow over HER_PATH_HIGH: a cm of depth weighs as two of height.
HER_HIGH_COST = 0.5
# Ruling 2, point 1, and step 7b: at those samples only, her arm in his right upper arm or forearm
# by no more than this counts as clear (17.6's 0.5 cm for an arm; embrace.her_left.rest there).
HER_REST = 0.005
HER_REST_ON = frozenset(("right upper arm", "right forearm"))
# Step 7a: the last resort's line rises over this before the first sample that needs it and falls
# over as long after the last; raised spans nearer than HER_RAISE_JOIN are one (counts).
HER_RAISE_EASE = 0.5
HER_RAISE_JOIN = 1.0
HER_EARLY = 0.5  # counts: step 7e, her hand at the kept place this much before the stretch
HER_KEPT_EASE = 0.5  # counts: step 7e, try 2: the ease to and from a kept place (else HER_EASE)
# Steps 7a and 7b: the stretches where his arm does not answer hers: (first, last, the sample his
# laying is taken at, ease in samples, why); in samples.
HIS_HELD: list = []
HIS_HELD_NOW: set = set()  # ... their samples: his layings there do not read her arm
HER_KEPT: list = []  # step 6: (first count, last count, the kept place) per open stretch
# Step 7 (ruling 3): whether his table reads her arm at home (17.10's term). With item 23's
# home her arm at home lies along his upper arm, and his table answering it lifted his elbow
# (molinete_right phi +40 for main's +20 at 12.4 to 13.7, his wrist turned in 33 samples).
# Not reading it changed nothing in back_ochos (s7e against s7f) and is left on, as main.
HIS_TABLE_READS_HER_ARM = True
# Steps 7a and 7b as ruled, his arm not answering hers over the spans (his path and lift held,
# his layings not reading her arm): built and off. Baked (s7e, s7g), it moved the turns of his
# arm to the ease (back_ochos upper arm 15.3 to 18.7 a sample) and, in molinete_left's one-sample
# span, put his forearm 2.4 cm into her and turned his hand 171 degrees in a sample; back to
# Fable with the rows.
HIS_HOLDS = False
HIS_TABLE_WHY: list = []  # per table sample, row and cell of his: what makes the cell deep
CLEAR_STATE: dict = {}  # step 8: clear_paths' tables and paths, for his_room
CAP_K: list = []  # the sample being laid, for CAP_ACTED
CAP_ACTED: dict = {}  # sample -> her elbow over HER_LAST_HIGH before the cap (the last laying's)
HIS_ROOM_SCAN: set = set()  # step 8: his room's samples, where his scan lets her arm give way
# SOLVER 17.16: a governed hand's forearm steeper on the partner than WRIST_FLAT costs the cell
# this much a degree over it. Withdrawn by 17.17 (ruling 4): the forearm was steep on the leg to
# her upper arm, now closed; the table still reports how steep the path is.
WRIST_FLAT = math.radians(45)
CLEAR_STEEP_COST = 0.0
CLEAR_LIFTS = 4  # the last step lifts a wrist out of what it is still in, at most so often
CLEAR_LIFT_MOST = 0.08  # m: h, at most
CLEAR_FAIL_DEPTH = 0.005  # m: any sphere of a limb still this deep fails the bake (CLEAR_FAIL)
FINGER_MOST = (35.0, 50.0, 30.0)  # a resting hand's fingers close until they touch, at most
RESTING = {"his": ("leader", "right"), "her": ("follower", "left")}
HOME_CELL: dict = {}  # diagnosis: the home cell (t 0, phi 0) of the last table row
TABLE_PARTS: dict = {"his": collections.Counter(), "her": collections.Counter()}  # diagnosis


def swing(pole: Vector, shoulder: Vector, wrist: Vector, phi: float) -> Vector:
    """An elbow point turned by ``phi`` about the line from shoulder to wrist."""
    axis = wrist - shoulder
    if abs(phi) < 1e-9 or axis.length < 1e-9:
        return pole
    return shoulder + Matrix.Rotation(phi, 3, axis.normalized()) @ (pole - shoulder)


def palm_points(me: Dancer, side: str, wrist: Vector, palm: Vector, fingers: Vector) -> list:
    """The wrist and the four knuckles of a hand at ``wrist``, palm toward ``palm``, the
    fingers along ``fingers`` (SOLVER 17.4)."""
    across = fingers.cross(palm)
    return [wrist] + [wrist + fingers * a + across * b for a, b in me.palm_rest[ARMS[side]]]


NINE_NAMES = ("wrist", *(f"{f} knuckle" for f in FINGERS), *(f"{f} tip" for f in FINGERS))


def nine_points(me: Dancer, side: str, wrist: Vector, palm: Vector, fingers: Vector) -> list:
    """SOLVER 17.19 C: ``palm_points`` and the four fingertips of the straight fingers, in the
    palm's plane (NINE_NAMES' order)."""
    across = fingers.cross(palm)
    tips = [wrist + fingers * a + across * b for a, b in me.tip_rest[ARMS[side]]]
    return palm_points(me, side, wrist, palm, fingers) + tips


def fit_plane(points: list) -> tuple[float, float, float] | None:
    """SOLVER 17.22: the unit normal of the least-squares plane through ``points`` (x, y, z),
    its sign arbitrary; None where they do not span a plane (fewer than three, or in a line).
    The covariance's eigenvector of the least eigenvalue, by Jacobi rotations."""
    n = len(points)
    if n < 3:
        return None
    c = [sum(p[i] for p in points) / n for i in range(3)]
    a = [[sum((p[i] - c[i]) * (p[j] - c[j]) for p in points) for j in range(3)] for i in range(3)]
    v = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(50):
        off = max(abs(a[0][1]), abs(a[0][2]), abs(a[1][2]))
        if off < 1e-15:
            break
        for p, q in ((0, 1), (0, 2), (1, 2)):
            if abs(a[p][q]) < 1e-18:
                continue
            theta = (a[q][q] - a[p][p]) / (2 * a[p][q])
            t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1))
            cs = 1 / math.sqrt(t * t + 1)
            sn = t * cs
            for k in range(3):  # a = J^T a J, v = v J
                akp, akq = a[k][p], a[k][q]
                a[k][p], a[k][q] = cs * akp - sn * akq, sn * akp + cs * akq
            for k in range(3):
                apk, aqk = a[p][k], a[q][k]
                a[p][k], a[q][k] = cs * apk - sn * aqk, sn * apk + cs * aqk
            for k in range(3):
                vkp, vkq = v[k][p], v[k][q]
                v[k][p], v[k][q] = cs * vkp - sn * vkq, sn * vkp + cs * vkq
    values = sorted(range(3), key=lambda i: a[i][i])
    _, middle, most = (a[i][i] for i in values)
    if most <= 0 or middle <= 1e-9 * most:  # a point, or a line
        return None
    k = values[0]
    normal = (v[0][k], v[1][k], v[2][k])
    length = math.sqrt(sum(x * x for x in normal))
    return tuple(x / length for x in normal)


def hand_shift_pitch(
    knuckles: list[float], tips: list[float], reach: list[float], want: float
) -> tuple[float, float]:
    """SOLVER 17.22: the two corrections of a hand laid on its fingers, from the gaps (m, signed,
    under 0 inside) under its four knuckles and four straight fingertips as posed, and each
    finger's reach (knuckle to tip, m): the shift along the surface's outward normal that puts
    the lowest knuckle ``want`` off it, and the pitch about the knuckle line (radians, positive
    lifting the fingertips) that then puts the lowest fingertip ``want`` off it, a tip rising by
    its reach times the pitch's sine. The pitch is at most 60 degrees either way."""
    shift = want - min(knuckles)
    most = math.radians(60)

    def lowest(pitch: float) -> float:
        return min(g + shift + r * math.sin(pitch) for g, r in zip(tips, reach, strict=True))

    lo, hi = -most, most
    if lowest(lo) >= want:
        return shift, lo
    if lowest(hi) <= want:
        return shift, hi
    for _ in range(60):
        mid = (lo + hi) / 2
        if lowest(mid) < want:
            lo = mid
        else:
            hi = mid
    return shift, (lo + hi) / 2


def hand_stays(ts: list[float], phis: list[float]) -> bool:
    """SOLVER 17.23: whether his hand keeps one place on its track and one swing of its elbow
    over the whole clip (``clear_paths``' two rows)."""
    return max(ts) - min(ts) < 1e-6 and max(phis) - min(phis) < 1e-6


def eight_points(me: Dancer, side: str, wrist: Vector, palm: Vector, fingers: Vector) -> list:
    """SOLVER 17.22: ``nine_points`` without the wrist: the four knuckles and the four
    fingertips of the straight fingers."""
    return nine_points(me, side, wrist, palm, fingers)[1:]


def lay_on_eight(me: Dancer, side: str, gap, wrist: Vector, palm, fingers) -> tuple | None:
    """SOLVER 17.22, his right hand: the palm's plane the least-squares plane (``fit_plane``)
    through the feet of ``eight_points``, its normal on the side of their mean outward
    direction, the wrist HAND_DEPTH off it as a start (``lay_on_fingers`` then sets the height).
    None where the feet do not give a plane."""
    feet, outs = [], []
    for q in eight_points(me, side, wrist, palm, fingers):
        g, out = gap(q)
        if math.isfinite(g):
            feet.append(q - out * g)
            outs.append(out)
    out = sum(outs, Vector())
    if len(feet) < 3 or out.length < 1e-6:
        return None
    normal = fit_plane([tuple(f) for f in feet])
    if normal is None:
        return None
    n = Vector(normal)
    n = n if n.dot(out) >= 0 else -n
    centre = sum(feet, Vector()) / len(feet)
    wrist = wrist - n * (wrist - centre).dot(n) + n * HAND_DEPTH
    along = fingers - n * fingers.dot(n)
    return wrist, -n, along.normalized() if along.length > 1e-6 else fingers


def lay_on_fingers(
    me: Dancer, side: str, gap, posed: dict, fwd, elbow: Vector, wrist: Vector, palm, fingers
) -> tuple[Vector, Vector, Vector]:
    """SOLVER 17.22: the hand laid on its eight points, then posed straight at the arm (``posed``
    is posed by it) and measured as posed: the gaps under its four knuckles and four fingertips.
    Moved along the plane's normal and pitched about the knuckle line (``hand_shift_pitch``)
    until the lowest of each is FINGER_RADIUS + FINGER_PRESS off her; at most
    LAY_FINGERS_TRIES times. The heel takes what is left."""
    laid = lay_on_eight(me, side, gap, wrist, palm, fingers)
    if laid is None:
        return lay_hand(me, side, gap, wrist, palm, fingers)
    wrist, palm, fingers = laid
    s = ARMS[side]
    want = FINGER_RADIUS[me.role] + FINGER_PRESS
    saved, rolls, bend = dict(posed), dict(me.rolls), dict(me.bend_most)  # put back after
    for _ in range(LAY_FINGERS_TRIES):
        me.pose_arm(side, posed, fwd, wrist, elbow)
        me.pose_hand(side, posed, palm, fingers, (0.0, 0.0, 0.0))
        knuckles = [posed[f"{f}_01_{s}"].translation.copy() for f in FINGERS]
        tips = [me.tip(f"{f}_03_{s}", posed) for f in FINGERS]
        under_k = [gap(q)[0] for q in knuckles]
        under_t = [gap(q)[0] for q in tips]
        if not all(math.isfinite(g) for g in under_k + under_t):
            break
        reach = [(b - a).length for a, b in zip(knuckles, tips, strict=True)]
        shift, pitch = hand_shift_pitch(under_k, under_t, reach, want)
        n = -palm
        wrist = wrist + n * shift
        axis = fingers.cross(n)
        if abs(pitch) < 1e-6 or axis.length < 1e-9:
            continue
        turn = Matrix.Rotation(pitch, 3, axis.normalized())
        line = sum(knuckles, Vector()) / len(knuckles) + n * shift
        wrist = line + turn @ (wrist - line)
        palm, fingers = turn @ palm, turn @ fingers
    posed.clear()
    posed.update(saved)
    me.rolls, me.bend_most = rolls, bend
    return wrist, palm, fingers


def knuckle_closed(trial, start: float, most: float, step: float, press: float) -> float:
    """SOLVER 20.13, item 6: a finger's knuckle closed from ``start`` degrees, ``step`` at a
    time and at most to ``most`` (FINGER_MOST's first joint), until its tip lies on the surface
    (``trial(degrees)``: (the tip's gap, the least gap of its joints and tip), m; on: at most 0);
    a step that would press any of them deeper than ``press`` is not taken. Returns the curl."""
    curl = start
    while curl + step <= most + 1e-9:
        tip, least = trial(curl + step)
        if least < -press:
            break
        curl += step
        if tip <= 0.0:
            break
    return curl


def closed_note(
    closed: dict, n: int, spc: float, u0: float, lets: tuple = (), knuckles: dict | None = None
) -> str:
    """SOLVER 20.13, item 6: for each hand, in how many samples a finger closed onto the
    partner, the most degrees and where, and the fastest change of a knuckle (its held curl,
    ``knuckles`` as ``knuckle_curls`` gives them, and the closing on it) from one sample to the
    next (degrees a count; CURL_SPEED for comparison). Item 8: ``lets``, the finger-samples let
    off after each laying with the closing given (``let_off``)."""
    knuckles = knuckles or {}
    parts = []
    for who in ("his", "her"):
        ks = sorted(k for w, k in closed if w == who)
        if not ks:
            parts.append(f"{who} none")
            continue
        most = max(((d, f, k) for k in ks for f, d in closed[who, k].items()), default=None)
        fastest = (0.0, "-", 0)
        over = 0
        for f in FINGERS:
            series = [
                closed.get((who, k), {}).get(f, 0.0) + knuckles.get((who, k), {}).get(f, 0.0)
                for k in range(n)
            ]
            for k in range(1, n):
                speed = abs(series[k] - series[k - 1]) * spc
                fastest = max(fastest, (speed, f, k))
                over += speed > CURL_SPEED + 1e-6
        parts.append(
            f"{who} in {len(ks)} samples ({spans_text(ks, spc, u0)}), up to {most[0]:.0f} deg "
            f"({most[1]}, count {u0 + most[2] / spc:.2f}), the knuckle with its curl changing up "
            f"to {fastest[0]:.0f} deg a count ({fastest[1]}, count {u0 + fastest[2] / spc:.2f}), "
            "faster than CURL_SPEED "
            f"({CURL_SPEED:.0f}) in {over} finger-samples"
        )
    if lets:
        parts.append(
            f"let off where a finger would press (item 8): {' then '.join(map(str, lets))} "
            f"finger-samples, {len(lets)} more layings"
        )
    return "NOTE fingers closed onto the partner (20.13, items 6 and 8): " + "; ".join(parts)


# 20.13, item 6: who -> the resting hands whose fingers close onto the partner (Dancer.close_onto);
# hers too, as the ruling asks where item 5 leaves her fingertip over FINGER_OFF.
CLOSE_ONTO = {"his": True, "her": True}
CLOSED: dict = {}  # (who, sample) -> finger -> degrees closed, the last laying's last try
CLOSE_COULD: dict = {}  # ... how far each finger could close there, the search laying's
CLOSE_GIVEN: dict = {}  # ... a laying's, at CURL_SPEED (closing_given), for the next
CLOSE_NEED: dict = {}  # ... the search laying's closing, lowered where let off (item 8)
CLOSE_BOUND: dict = {}  # ... the search laying's CLOSE_COULD, lowered where let off (item 8)
CLOSE_LETS = 3  # item 8: at most this many more layings to let a pressing finger off
CLOSE_LET: list[int] = []  # ... the finger-samples let off after each, the last try's
CLOSE_MODE = ["search"]  # "search": closed until the tip lies on her; "given": CLOSE_GIVEN
CLOSE_KNUCKLES: dict = {}  # ... the knuckles' held curls CLOSE_GIVEN was given on (knuckle_curls)


def closing_given(
    closed: dict, could: dict, n: int, step: float, knuckles: dict | None = None
) -> dict:
    """SOLVER 20.13, item 6 with 17.18: the closing to give a laying, per hand, sample and
    finger, such that the knuckle (its held curl, ``knuckles``: per hand and sample, finger ->
    degrees, ``knuckle_curls``; 0 without) and the closing on it change at most ``step``
    degrees a sample together (CURL_SPEED). ``closed``: where the search closed a finger (its
    tip over FINGER_OFF); ``could``: how far each finger could close at every sample its palm
    was on. The knuckle is never closed more than a finger could close (the greatest curve under
    the curl and ``could`` within the step), and where no finger needs it, the closing is only
    the way in and out of where one does (the least curve over the curl and the needed samples'
    closing, within the step). (Tried: the least curve over ``closed`` alone pressed the fingers
    in beside the samples that needed it and opened them back in one sample; the greatest under
    ``closed`` alone could not close a short need in time. The closing at the step on top of a
    curl changing at the step turned a knuckle twice the step in a sample, which the release's
    finger gate stops.)"""
    out: dict = {}
    knuckles = knuckles or {}
    for who in {w for w, _ in closed}:
        for f in FINGERS:
            need = [f in closed.get((who, k), {}) for k in range(n)]
            if not any(need):
                continue
            curl = [knuckles.get((who, k), {}).get(f, 0.0) for k in range(n)]
            bound = [
                curl[k]
                + max(could.get((who, k), {}).get(f, 0.0), closed.get((who, k), {}).get(f, 0.0))
                for k in range(n)
            ]
            low = [-v for v in slew_envelope([-v for v in bound], [step] * n)]
            high = slew_envelope([v if need[k] else curl[k] for k, v in enumerate(low)], [step] * n)
            for k in range(n):
                v = min(low[k], high[k]) - curl[k]
                if v > 1e-6:
                    out.setdefault((who, k), {})[f] = v
    return out


def knuckle_curls(held: dict) -> dict:
    """SOLVER 20.13, item 6 with 17.18: each resting hand's knuckles as 17.18 holds them, for
    ``closing_given``: ``held`` (``keep_curls`` per hand, (role, side letter) -> per sample,
    joint -> degrees) as (who, sample) -> finger -> degrees."""
    out: dict = {}
    for who, (role, side) in RESTING.items():
        s = ARMS[side]
        for k, curls in enumerate(held.get((role, s), ())):
            out[who, k] = {f: curls.get(f"{f}_01_{s}", 0.0) for f in FINGERS}
    return out


HOLD_DIAG: dict = {}  # 20.13, item 11: (who, sample) -> finger -> (off, cause, numbers)
# 20.13, item 12 (--trace): (who, sample) -> stage -> Dancer.hand_reading, the last laying's
TRACE12: dict = {}
LAYINGS: list[tuple[int, str, float]] = []  # 20.13, item 9: (item 3's try, why, seconds)
PLACE_TRY = [1]  # ... item 3's try now laid
DECIDED: list[bool] = []  # ... whether item 3's places moved, once scored in the try


def laying_why(needed: bool, again: bool, closing: bool, lets: list) -> list[str]:
    """SOLVER 20.13, item 9: what asks for the next laying: 17.18's curls again (``needed``),
    17.24's lift made again (``again``), item 6's closing given or, once given, item 8's
    letting off (``closing``, with ``lets`` the finger-samples let off so far)."""
    why = []
    if needed:
        why.append("17.18's curls again")
    if again:
        why.append("17.24's lift again")
    if closing:
        why.append("item 8's letting off" if lets else "item 6's closing given")
    return why


def layings_note(layings: list[tuple[int, str, float]]) -> str:
    """SOLVER 20.13, item 9: each laying of the clip, per try of item 3's places, what asked
    for it and its seconds."""
    tries: dict[int, list[str]] = {}
    for t, why, s in layings:
        tries.setdefault(t, []).append(f"{len(tries.get(t, [])) + 1} {why} {s:.0f} s")
    total = sum(s for _, _, s in layings)
    return (
        f"NOTE layings (20.13, item 9): {len(layings)} in {len(tries)} tries of item 3's places, "
        f"{total:.0f} s; "
        + "; ".join(f"try {t}: " + ", ".join(v) for t, v in sorted(tries.items()))
    )


def hold_cause(
    palm_gap: float, sweep: list, left: float, no_hinge: bool = False, radius: float = 0.0
) -> tuple:
    """SOLVER 20.13, item 11: what holds a fingertip over FINGER_OFF, from the palm's gap (m)
    and the knuckle's sweep (``sweep``: (degrees more, the tip off the surface, the least gap
    of the finger's joints and tip, m), each CURL_OPEN_STEP to FINGER_MOST; the tip lies on it
    within ``radius``, the finger's, as ``knuckle_closed`` reads it) with ``left``
    degrees left to FINGER_MOST's first joint. (v) the palm off; (i) the closing's pace: the tip
    would lie on the partner within the sweep before any joint presses; (iii) FINGER_PRESS in
    the way: a joint presses first; (ii) the knuckle at FINGER_MOST; (iv) nothing under the
    tip within the sweep, with its nearest. Returns (the cause, the numbers that show it)."""
    if palm_gap > PALM_ON:
        cause, numbers = hold_cause(0.0, sweep, left, no_hinge, radius)
        return "v", (
            f"the palm {palm_gap * 100:.2f} cm off (PALM_ON {PALM_ON * 100:.0f}); the finger "
            f"alone: ({cause}) {numbers}"
        )
    if no_hinge:
        return "-", "no hinge for the knuckle"
    touch = next((a for a, tip, _ in sweep if tip <= radius), None)
    press = next((a for a, _, least in sweep if least < -FINGER_PRESS), None)
    if touch is not None and (press is None or touch < press):
        return "i", f"on her {touch:.0f} deg further closed, no joint pressing (of {left:.0f} left)"
    if press is not None:
        tip = next(t for a, t, _ in sweep if a == press)
        return "iii", (
            f"a joint presses past FINGER_PRESS {press:.0f} deg further closed, the tip then "
            f"{tip * 100:.1f} cm off (of {left:.0f} deg left)"
        )
    if left <= CURL_OPEN_STEP:
        return "ii", f"the knuckle at FINGER_MOST ({FINGER_MOST[0]:.0f} deg), {left:.0f} left"
    nearest = min(sweep, key=lambda s: s[1]) if sweep else (0.0, math.inf, math.inf)
    return "iv", (
        f"nothing under the tip in the knuckle's sweep of {left:.0f} deg: nearest "
        f"{nearest[1] * 100:.1f} cm, {nearest[0]:.0f} deg further closed"
    )


def hold_line(who: str, name: str, tip: str, off: float, count: float, u0: float, spc) -> str:
    """SOLVER 20.13, item 11: the line for a hand's FINGER_OFF warning: what holds that finger
    at that sample in the last laying (HOLD_DIAG), as the laying measured it."""
    k = round((count - u0) * spc)
    finger = tip.split(" ")[0]
    found = HOLD_DIAG.get((who, k), {}).get(finger)
    head = (
        f"what holds the fingertip (20.13, item 11): {name} {tip} {off * 100:.1f} cm at {count:.2f}"
    )
    if found is None:
        return head + "; the last laying found it on the partner there"
    laid_off, cause, numbers = found
    closed = CLOSED.get((who, k), {}).get(finger, 0.0)
    given = CLOSE_GIVEN.get((who, k), {}).get(finger, 0.0)
    seen = (
        ""
        if laid_off > FINGER_OFF
        else "not seen: the laying reads the tip within FINGER_OFF, so item 6 leaves it; "
    )
    return (
        f"{head}: {seen}({cause}) {numbers}; the laying's tip {laid_off * 100:.1f} cm off, "
        f"closed {closed:.0f} deg (given {given:.0f})"
    )


STAGE_NAMES = {
    "search": "the closing's search",
    "before his look": "before his second look",
    "after his look": "after his second look",
    "before her look": "before her second look",
    "after her look": "after her second look",
}


def parting_line(name: str, tip: str, count: float, stages: dict, finger: str, keyed: dict) -> str:
    """SOLVER 20.13, item 12: a fingertip and its palm (cm, the nearest mesh or part) at each
    stage of the last laying, on the partner's posed mesh as the laying reads it; then the
    keyed pose on the posed mesh (posed_measure) and as Contacts reads it (Body.gaps: the
    probe, the rest mesh without arms moved by the nearest bone, and the arms' capsules)."""

    def cm(reading) -> str:
        return "-" if reading is None else f"{reading[0] * 100:.1f} ({reading[1]})"

    out = [
        f"{STAGE_NAMES.get(stage, stage)} tip {cm(r[finger])}, palm {cm(r['palm'])}"
        for stage, r in stages.items()
    ]
    if keyed:
        (tip_posed, palm_posed), (tip_probe, palm_probe) = keyed["posed"], keyed["probe"]
        out.append(f"as keyed, the posed mesh tip {cm(tip_posed)}, palm {cm(palm_posed)}")
        out.append(f"Contacts (the probe) tip {cm(tip_probe)}, palm {cm(palm_probe)}")
    return f"where the readings part (20.13, item 12): {name} {tip} at {count:.2f}: " + "; ".join(
        out
    )


def let_off(given: dict, laid: dict, need: dict, bound: dict) -> int:
    """SOLVER 20.13, item 8: where the laying with the closing given (``given``, per hand and
    sample, finger -> degrees) closed a finger less (``laid``, what ``close_onto`` closed: it
    opens back from what it is given while the finger would press deeper than FINGER_PRESS),
    the search's closing there (``need``) and what the finger could close (``bound``) are
    lowered to what was laid, so that ``closing_given`` ramps in and out of it within
    CURL_SPEED. Returns how many finger-samples were let off."""
    count = 0
    for key, fingers in given.items():
        for f, g in fingers.items():
            got = laid.get(key, {}).get(f, 0.0)
            if got >= g - 1e-6:
                continue
            count += 1
            bound.setdefault(key, {})[f] = min(bound.get(key, {}).get(f, got), got)
            if f in need.get(key, {}):
                need[key][f] = min(need[key][f], got)
    return count


# SOLVER 20.13 item 23, step 9: her left hand keeps its lie on him and slides. Its fingers'
# pitch and heading in his frame (his right upper arm, his upper back, blended across his
# shoulder cap) are the square pose's at every sample; they turn at most HER_LIE_TURN, her wrist
# slides at most HER_LIE_SHIFT, and the laying lifts her hand at most HER_LIFT_MOST.
HER_LIE = True
HER_LIE_CAP = 0.15  # of his upper arm's length either side of his shoulder: the frames blended
HER_LIE_TURN = 45.0  # degrees a count at most (3 an anim sample)
HER_LIE_SHIFT = 0.10  # m a count at most
HER_LIFT_MOST = 0.01  # m: her hand's lift off him, at most
HER_LIE_DEPTH = 0.005  # m: what of her hand in him the laying lifts it out of (contacts' line)
HER_LIE_REF: list = []  # (pitch, heading) at the square pose, radians
HER_LIFT_CUT: dict = {}  # sample -> the lift asked of her hand past HER_LIFT_MOST (m)
HER_TRACK_AT: dict = {}  # sample -> (her place along her track (m), its direction in his frame)
HER_HEADING: dict = {}  # sample -> her fingers' heading against her track on his surface (rad)
HER_HEADING_LINES = (15.0, 25.0, 3.0)  # degrees: at 95 %, at every sample, a sample's change
HER_HEEL_MOST = 0.03  # m: the heel of her hand off him, at most (Fable, step 9 as baked)
HER_SWING = 0.015  # m: a turn of her slide counts once she comes back this far


HER_FINGER_STEP = 2.5  # degrees a solver sample at most, each joint of her left hand's fingers
HER_FINGER_PREV: dict = {}  # bone -> its turn against its parent as keyed at the last sample
HER_FINGERS_L = tuple(
    f"{f}_{i:02d}_l" for f in ("thumb", "index", "middle", "ring", "pinky") for i in (1, 2, 3)
)


def finger_slew(posed: dict, parent: dict, prev: dict, most: float, bones=HER_FINGERS_L) -> int:
    """Step 9: each joint in ``bones`` (parents first) turns against its parent at most ``most``
    (radians) from ``prev`` (its turn at the last sample, updated), its children carried; how
    many joints were held. A finger that a laying opens or closes in one sample does so over
    the next ones."""
    local = {b: posed[parent[b]].inverted() @ posed[b] for b in bones if b in posed}
    held = 0
    for b in bones:
        if b not in local:
            continue
        m = local[b]
        q = m.to_quaternion()
        if b in prev:
            angle = prev[b].rotation_difference(q).angle
            if angle > most:
                q = prev[b].slerp(q, most / angle)
                m = Matrix.LocRotScale(m.translation, q, m.to_scale())
                held += 1
        prev[b] = q
        posed[b] = posed[parent[b]] @ m
    return held


def arc_on(points: list, p) -> tuple:
    """Step 9: where ``p`` lies along a polyline (``points``): (the distance along it to the
    nearest point, the line's direction there)."""
    best = (float("inf"), 0.0, points[1] - points[0])
    run = 0.0
    for a, b in zip(points, points[1:], strict=False):
        d = b - a
        length = d.length
        if length < 1e-9:
            continue
        t = min(1.0, max(0.0, (p - a).dot(d) / (length * length)))
        gap = (a + d * t - p).length
        if gap < best[0]:
            best = (gap, run + t * length, d * (1.0 / length))
        run += length
    return best[1], best[2]


def lie_summary(heading: list[float], place: list[float], every: int, swing: float) -> dict:
    """Step 9 as baked: her heading against the square pose's (``heading[0]``, radians) and her
    slide along her track (``place``, m) over the clip: the share of samples within the first
    line, the furthest, the largest change between anim samples (``every`` apart), the slide's
    furthest from home and its turns (a turn once she comes back ``swing``)."""
    h0 = heading[0]
    dev = [abs(math.degrees((h - h0 + math.pi) % (2 * math.pi) - math.pi)) for h in heading]
    steps = [
        abs(math.degrees((heading[k] - heading[k - every] + math.pi) % (2 * math.pi) - math.pi))
        for k in range(every, len(heading), every)
    ]
    within = sum(1 for d in dev if d <= HER_HEADING_LINES[0]) / max(len(dev), 1)
    off = [x - place[0] for x in place]
    turns, way, last = 0, 0, off[0]
    for x in off[1:]:
        if way >= 0 and x < last - swing:
            turns += way > 0
            way, last = -1, x
        elif way <= 0 and x > last + swing:
            turns += way < 0
            way, last = 1, x
        elif (way > 0 and x > last) or (way < 0 and x < last):
            last = x
    return {
        "within": within,
        "most": max(dev, default=0.0),
        "most_at": max(range(len(dev)), key=lambda k: dev[k]) if dev else 0,
        "step": max(steps, default=0.0),
        "slide": max((abs(x) for x in off), default=0.0),
        "turns": turns,
    }


def lie_frame(shoulder, elbow, palm, back, up, cap: float = HER_LIE_CAP) -> tuple:
    """Step 9: her hand's frame on him at ``palm`` (vectors): (normal, up, weight on his arm).
    On his upper arm (``shoulder`` to ``elbow``) the normal points from its line to her palm and
    "up" toward his shoulder; on his upper back they are ``back`` and ``up``; between, blended
    by where her palm is along his upper arm, ``cap`` of its length either side of his shoulder.
    As `tango anim contacts` reads it."""
    axis = elbow - shoulder
    length = axis.length
    a = axis.normalized()
    rel = palm - shoulder
    s = rel.dot(a) / length
    w = min(1.0, max(0.0, (s + cap) / (2 * cap)))
    radial = (rel - a * rel.dot(a)).normalized()
    normal = (radial * w + back.normalized() * (1 - w)).normalized()
    ref = a * -w + up.normalized() * (1 - w)
    return normal, ref, w


def lie_read(line, normal, ref) -> tuple[float, float]:
    """Step 9: (pitch, heading) of a fingers' ``line`` in the frame ``normal``, ``ref``: pitch
    up off him positive, heading from ``ref`` about the normal (radians)."""
    f = line.normalized()
    pitch = math.asin(max(-1.0, min(1.0, f.dot(normal))))
    x = (f - normal * f.dot(normal)).normalized()
    y = (ref - normal * ref.dot(normal)).normalized()
    return pitch, math.atan2(normal.dot(y.cross(x)), x.dot(y))


def lie_line(normal, ref, pitch: float, heading: float):
    """Step 9: the fingers' line with this ``pitch`` and ``heading`` in the frame (lie_read's
    inverse)."""
    y = (ref - normal * ref.dot(normal)).normalized()
    x = y * math.cos(heading) + normal.cross(y) * math.sin(heading)
    return (x * math.cos(pitch) + normal * math.sin(pitch)).normalized()


def her_lie_frame(lead, lp: dict, palm_at) -> tuple:
    """Step 9: lie_frame from his posed bones (``lp``) at her palm's point."""
    turn = lp["spine_03"].to_3x3() @ lead.rest["spine_03"].to_3x3().inverted()
    return lie_frame(
        lp["upperarm_r"].translation,
        lp["lowerarm_r"].translation,
        palm_at,
        -(turn @ lead.forward),
        turn @ UP,
    )


def lay_hand(
    me: Dancer, side: str, gap, wrist: Vector, palm, fingers
) -> tuple[Vector, Vector, Vector]:
    """A resting hand laid on what it finds (SOLVER 17.4): the palm's plane from the body's
    points nearest the wrist and the four knuckles, the palm against their mean outward
    direction, the wrist HAND_DEPTH off that plane. ``gap(point)``: (signed distance from the
    surface, outward direction), the probe's or the posed mesh's (17.13)."""
    feet, outs = [], []
    for p in palm_points(me, side, wrist, palm, fingers):
        g, out = gap(p)
        if math.isfinite(g):
            feet.append(p - out * g)
            outs.append(out)
    out = sum(outs, Vector())
    if not feet or out.length < 1e-6:
        return wrist, palm, fingers
    out.normalize()
    centre = sum(feet, Vector()) / len(feet)
    wrist = wrist - out * (wrist - centre).dot(out) + out * HAND_DEPTH
    along = fingers - out * fingers.dot(out)
    return wrist, -out, along.normalized() if along.length > 1e-6 else fingers


def palm_on(me: Dancer, side: str, posed: dict, gap) -> bool:
    """Whether a resting hand's palm is on the partner as Contacts reads it (17.2, 17.22): the
    wrist, palm and knuckle spheres, on its fingers the knuckles, within PALM_ON."""
    parts = ("knuckle",) if ON_FINGERS[0] and me.role == "leader" else ("wrist", "palm", "knuckle")
    under = [
        gap(p, r)[0]
        for p, r, part in me.limb(side, posed)[len(ARM_PARTS) :]
        if any(w in part for w in parts)
    ]
    return bool(under) and min(under) <= PALM_ON


POLE_HELD: set = set()  # 17.16: samples of the last laying where his forearm stood past WRIST_POLE


def wish_share(wish: Vector, palm: Vector) -> float:
    """17.16's ``m``: how much of a resting hand's raw wished fingers lies in the surface under
    ``palm`` (``lay_hand``'s ``along`` before it is normalised)."""
    w, out = wish.normalized(), -palm.normalized()
    return (w - out * w.dot(out)).length


def arm_hand(
    me: Dancer, side: str, posed: dict, palm: Vector, fingers: Vector, share: float, kept=None
) -> tuple[Vector, bool, float]:
    """SOLVER 17.16: the fingers ``pose_hand`` is given for a resting hand governed by its
    forearm as posed (``fingers_from_arm``): ``fingers`` itself, the same object, where the
    wrist reaches them; whether the forearm stood past WRIST_POLE; and its elevation off the
    surface. Past the pole the fingers keep the turn against the forearm they had when last
    asked (``kept``, updated on every answer), or ``fingers`` if never asked."""
    s = ARMS[side]
    lower = posed[f"lowerarm_{s}"]
    axis = me.carried(f"hand_{s}", posed).translation - lower.translation
    most = wrist_most(me.role, side)  # 17.24: his reaches WRIST_REST in every clip
    got, _, e, _ = fingers_from_arm(tuple(axis), tuple(-palm), fingers, share, most=most)
    turn = lower.to_3x3().normalized()
    if got is None:
        if kept is not None and "turn" in kept:
            return turn @ kept["turn"], True, e
        return fingers, True, e
    got = got if got is fingers else Vector(got)
    if kept is not None:
        kept["turn"] = turn.inverted() @ got
    return got, False, e


# SOLVER 17.8: her home, found once on a map at the square pose (sample 0) of every clip: the
# track's fraction and the elbow's turn from the wish. Both stay the same for the clip.
HER_HOME: dict = {}
THUMB_SEEN: collections.Counter = collections.Counter()  # diagnosis: how far thumbs turned
MAP_TS = 21  # places along her whole track
MAP_PHI_STEP = 15  # degrees: the elbow round the whole circle
MAP_T_COST = 5.0  # his home: a place of t weighs five of phi; hers the reverse (20.13, item 23)
# 20.13 item 23, step 10 (readout): per place of her map, her elbow over her shoulder joint per
# cell (m), and her palm's centre, taken PALM_FROM_WRIST along her fingers from the wrist.
MAP_ELBOW: list = []
MAP_PALM: list = []
PALM_FROM_WRIST = 0.045
STEP10_ELBOW = 0.10  # step 10, point 3: her elbow at the most this over her own shoulder
STEP10_REACH = 0.97  # step 10 corrected, point 2: her arm at the most this share of its length
HER_SHOULDER_LIFT = 0.025  # step 10 corrected, way 1: her left shoulder up this much at the most


def find_her_home(
    lead: Dancer, lp: dict, foll: Dancer, fp: dict, ff, line: list[Vector], cfg: dict, trace
) -> None:
    """17.8: the map at the square pose, and home on it, into HER_HOME; the bake stops if the
    map has no home."""
    s_wish = her_wish_place(foll, fp, line, cfg["reach"])
    rows = her_map(lead, lp, foll, fp, ff, line, cfg)
    home = map_home(rows, s_wish)
    o, f, r = lead.chest(lp)
    length = track_length(line)

    def c(v: Vector) -> str:
        d = v - o
        return f"({d.dot(f) * 100:+.0f} fwd {d.dot(r) * 100:+.0f} right {d.z * 100:+.0f} up)"

    def where(t: float) -> str:
        return f"wrist {c(track_point(line, t * length))}"

    wished = rows[round(s_wish * (MAP_TS - 1))][0]
    wrist = track_point(line, s_wish * length)
    elbow = her_elbow(foll, fp, wrist, r, math.radians(cfg["elbow_drop"]), 0.0)
    print(
        f"NOTE her wish (17.8): wrist at t {s_wish:.2f} {where(s_wish)}, the elbow {c(elbow)}"
        f"; her shoulder {c(foll.shoulder('left', fp))}; his shoulder "
        f"{c(lp['upperarm_r'].translation)}, elbow {c(lp['lowerarm_r'].translation)}; the "
        f"wished cell {wished[0] * 100:.1f} cm in ({wished[1]}), under {wished[2]}"
    )
    print_map(rows, s_wish, home, where, trace or home is None)
    if home is None:
        raise RuntimeError(
            "SOLVER 17.8: her map at the square pose has no clear cell with clear neighbours; "
            "the bake stops here (the map goes to the designer: a question of couple.distance)"
        )
    step10_map(rows, lp, foll, fp, o, f, r)
    # 20.13 item 23, step 10 corrected (readout): her left shoulder lifted HER_SHOULDER_LIFT and
    # her palm laid fingers to his spine; home above is the map's as before.
    lifted = dict(fp)
    foll.lift_shoulder("l", lifted, HER_SHOULDER_LIFT)
    print(
        f"NOTE step 10 map, her shoulder lifted {HER_SHOULDER_LIFT * 100:.1f} cm (got "
        f"{(foll.shoulder('left', lifted).z - foll.shoulder('left', fp).z) * 100:.1f}), "
        "fingers to his spine:"
    )
    step10_map(her_map(lead, lp, foll, lifted, ff, line, cfg, True), lp, foll, lifted, o, f, r)
    print("NOTE step 10 laid, her shoulder as it is:")
    step10_laid(lead, lp, foll, fp, ff, line, cfg)
    print(f"NOTE step 10 laid, her shoulder lifted {HER_SHOULDER_LIFT * 100:.1f} cm:")
    step10_laid(lead, lp, foll, lifted, ff, line, cfg)
    i, j = home
    HER_HOME.update(
        t=i / (MAP_TS - 1), phi=math.radians(j * MAP_PHI_STEP), shift=i / (MAP_TS - 1) - s_wish
    )
    clear = sum(1 for row in rows for d, _, u, _ in row if d <= CLEAR_FAIL_DEPTH and not u)
    print(
        f"NOTE her home (17.8): t {HER_HOME['t']:.2f} {where(HER_HOME['t'])}, phi "
        f"{j * MAP_PHI_STEP} deg, reach {rows[i][j][3]:.2f}; {clear} of "
        f"{len(rows) * len(rows[0])} cells clear"
    )


def step10_map(rows: list, lp: dict, foll, fp: dict, o: Vector, f: Vector, r: Vector) -> None:
    """20.13 item 23, step 10 (readout): per place of her map at the square pose, her palm's
    centre (right of his spine, under his right shoulder joint, forward of his chest) and the
    lowest clear elbow over her shoulder, with its turn; a place on his blade with one at
    STEP10_ELBOW or under is home."""
    top = lp["upperarm_r"].translation.z
    print(
        f"NOTE step 10 map (20.13 item 23): her shoulder {foll.shoulder('left', fp).z - top:+.3f}"
        " m against his right shoulder joint; per place t: palm centre cm (right of his spine, "
        "under his shoulder joint, fwd of his chest), lowest clear elbow over her shoulder"
    )
    for i, row in enumerate(rows):
        d = MAP_PALM[i] - o
        clear = [
            (MAP_ELBOW[i][j], j * MAP_PHI_STEP)
            for j, (depth, _, under, _) in enumerate(row)
            if depth <= CLEAR_FAIL_DEPTH and not under
        ]
        low = min(clear, default=None)
        least = min(row, key=lambda c: c[0])  # the cell least in him, whatever its elbow
        print(
            f"NOTE step 10 map t {i / (len(rows) - 1):.2f}: palm {d.dot(r) * 100:+.0f} right "
            f"{(top - MAP_PALM[i].z) * 100:+.0f} under {d.dot(f) * 100:+.0f} fwd; reach "
            f"{row[0][3]:.2f}{' (over 0.97)' if row[0][3] > STEP10_REACH else ''}; least in "
            f"{least[0] * 100:.1f} cm ({least[1]}); "
            + (
                f"lowest clear elbow {low[0] * 100:+.1f} cm (phi {low[1]}), {len(clear)} clear"
                + (" <= 10" if low[0] <= STEP10_ELBOW else "")
                if low
                else "no clear cell"
            )
        )


# SOLVER 17.10: his home, on a map made with her arm at her home: his track's t, his elbow's
# turn and his hand's height on her back (the present first, then lower, then higher).
HIS_HOME: dict = {}
CONTACTS: dict = {}  # "now": this bake's Contacts, for main() to measure on the posed mesh
POSED_TRUST = 0.05  # 17.13: a point read inside with the nearest face further: side not trusted
LIFT_JUMP = 0.01  # 17.14: a hand's lift changing more than this between samples is reported
LIFT_SPEED = 0.20  # m a count: embrace.lift_speed when the poses file has none (17.15)
LIFT_EXTRA = {"his": 0.0, "her": 0.0}  # 17.15: the most the last step added past the smooth lift
LIFT_JUMPS: list = []  # (count, who, m)
LIFT_RELAYS = 2  # 17.24: the smooth lift made again from a laying's lifts, at most so often
LIFT_HOLD = 0.5  # counts: 17.24 item 5, a smooth lift does not come down for less than this
LIFT_WHY: dict = {}  # 17.24: (who, sample) -> what the last step lifted the wrist out of
# The arm out of the partner on the posed mesh: as she pivots, her side turns into his forearm
# where no cell of his table is clear; his elbow opens away from her (his hand stays on her
# back), each try by the depth over the point's share of the elbow's move.
ELBOW_TRIES = 6
ELBOW_STEP_MOST = 0.04  # m: one try's elbow move, at most
ELBOW_MOST = 0.15  # m: the smoothed elbow move, at most
ELBOW_LEVER_LEAST = 0.3  # a point moving less than this share of the elbow's move: the wrist moves
ELBOW_EXTRA = {"his": 0.0, "her": 0.0}  # the most the last step moved an elbow past the smooth
# An arm is moved until it at most lies on the surface: hers is laid after his against the same
# evaluation, and her side's mesh moves with her arm by up to half a centimetre (forward_ochos).
ARM_CLEAR_AT = 0.0
ELBOW_GAIN_LEAST = 0.001  # m: an elbow move that took the arm out by less: the wrist moves next
RECHECKED = {"his": 0, "her": 0}  # samples where an elbow moved at the second look (printed)
RECHECK_ROUNDS = 3  # the second look, his then hers, at most so often while either moves
# 17.16, item 0: his resting hand against his forearm per sample of the last laying, as asked of
# pose_hand: sample -> (bend asked, elevation e, D, m, psi, whether the rule turned the laid
# fingers), radians but m.
HIS_WRIST: dict[int, tuple] = {}
# ... and with --trace, as keyed (the last try): those, the clamped fingers' angle from the palm
# given and the roll pose_hand chose.
HIS_LAST: dict[int, tuple] = {}
# 20.13, item 3: his resting hand as keyed on the last laying, sample -> (whether 17.16's rule
# turned the laid fingers, D, m, e, the laid fingers' bend from the forearm; radians but m).
# Where it did, his hand's place moves along his track first: each run of such samples is laid
# again at the places along the track beside it, a place a try, at most HIS_PLACE_TRIES tries,
# while his wrist still turns there or his fingertip is further off her than FINGER_OFF; then
# each run at its best place, laid once more if that is not the last try's.
HIS_TURNED: dict[int, tuple] = {}
HIS_PLACE_TRIES = 2
HIS_PLACE_STEP = 0.1  # his track's t between the places tried
TIP_EQUAL = 0.005  # m: fingertips off by as much as this apart are as good (HIS_PLACE_TRIES)


def sample_runs(ks: list[int], gap: int) -> list[list[int]]:
    """Sorted samples in runs: a new run where the next is more than ``gap`` samples on."""
    runs: list[list[int]] = []
    for k in ks:
        if runs and k - runs[-1][-1] <= gap:
            runs[-1].append(k)
        else:
            runs.append([k])
    return runs


def place_candidates(t: float, step: float, least: float, most: float) -> list[float]:
    """SOLVER 20.13, item 3: the places along his track tried for a run of samples whose place is
    ``t``: toward her side first (t up, as far as ``most``), then toward her far shoulder blade
    (t down, as far as ``least``), each way nearest first, ``step`` apart."""
    n = round((most - least) / step) + 1
    up = [round(t + i * step, 6) for i in range(1, n + 1)]
    down = [round(t - i * step, 6) for i in range(1, n + 1)]
    return [p for p in up if p <= most + 1e-9] + [p for p in down if p >= least - 1e-9]


def hand_read(rows: list[tuple[float, str]], finger: float, on_fingers: bool) -> tuple:
    """SOLVER 17.2 with 20.13, item 15: a resting hand's palm and fingertip in one sample from
    its spheres' gaps (``rows``: (gap, part), the hand's alone), by whichever reader measured
    them: (the palm's gap: the wrist, palm and knuckle spheres, on its fingers the knuckles; the
    wrist's gap on its fingers (17.22), else None; (the furthest fingertip but the thumb's, its
    distance off, and its part), or None)."""
    if on_fingers:
        palm = min(g for g, part in rows if "knuckle" in part)
        heel = min(g for g, part in rows if part == "wrist")
    else:
        palm = min(g for g, part in rows if part == "wrist" or "palm" in part or "knuckle" in part)
        heel = None
    tips = [(g + finger, part) for g, part in rows if part.endswith(" tip") and part != "thumb tip"]
    return palm, heel, max(tips, key=lambda t: t[0]) if tips else None


PROBE_FURTHER = 0.003  # m: 20.13, item 15: a fingertip read further than this on the posed mesh


def probe_text(tip: tuple) -> str:
    """A fingertip reading (off, m; part; count) as the contact lines print it."""
    return f"{tip[0] * 100:.1f} cm ({tip[1]}, count {tip[2]:.2f})"


def palm_summary(palm: list[float], spc: float) -> tuple[float, float, float]:
    """A resting palm's gaps per sample: (the share of samples on the partner, within PALM_ON;
    the longest stretch off, counts; the furthest off, m)."""
    flags = [g > PALM_ON for g in palm]
    return 1 - sum(flags) / max(len(flags), 1), stretches(flags) / spc, max(palm, default=0.0)


def tip_off(rows: list[tuple[float, str]], finger: float, on_fingers: bool, palm_on: float):
    """SOLVER 20.13, item 3: how far his furthest fingertip but the thumb's is off the partner in
    one sample, as Contacts reads it (17.2: ``rows``, each sphere's gap and part), while the palm
    is on her (within ``palm_on``; on its fingers, the knuckles); None while it is off."""
    under = [g for g, part in rows if "knuckle" in part]
    if not on_fingers:
        under += [g for g, part in rows if part == "wrist" or "palm" in part]
    if not under or min(under) > palm_on:
        return None
    tips = [g + finger for g, part in rows if part.endswith(" tip") and part != "thumb tip"]
    return max(tips, default=0.0)


def run_states(elbow: bool, tries: int) -> list[tuple[str, int]]:
    """SOLVER 20.13, item 17: the ways a run of turned samples is laid, in order, each (way, the
    place along his track, -1 the table's): at the table's place, as item 3 starts; where his
    elbow would swing for it (item 14), with his elbow first there too; then item 3's places,
    ``tries`` of them, each alone and, where it would swing, with his elbow first. (Tried: both
    of the elbow's places before item 3's alone, a try more in `molinete_left`.)"""
    out = [("alone", -1)] + ([("elbow", -1)] if elbow else [])
    for i in range(tries):
        out += [("alone", i)] + ([("elbow", i)] if elbow else [])
    return out


def runs_scored(
    runs: list[dict], turned: list[int], tips: dict[int, float], gap: int, tip_most: float
) -> list[int]:
    """SOLVER 20.13, items 3 and 17: for each run (``lo``, ``hi``: its samples; ``states``: its
    ways, ``run_states``; ``at``: the one it is laid in), within ``gap`` of it: in how many
    samples the wrist turned, and how far the fingertip was off at most (``tips``, per sample),
    into its ``scores`` for that way; it is ``done`` when neither turns nor is further off than
    ``tip_most``. Returns the turned samples near no run."""
    near: set[int] = set()
    for r in runs:
        lo, hi = r["lo"] - gap, r["hi"] + gap
        mine = [k for k in turned if lo <= k <= hi]
        off = max((v for k, v in tips.items() if lo <= k <= hi), default=0.0)
        r["scores"][r["states"][r["at"]]] = (len(mine), off)
        r["done"] = not mine and off <= tip_most
        near.update(mine)
    return [k for k in turned if k not in near]


ELBOW_WINS_BY = 2  # 20.13, item 19: samples fewer turned for his elbow first, short of clearing


def elbow_may(scores: dict) -> bool:
    """SOLVER 20.13, item 19: whether a run may keep his elbow first: on the search laying, some
    way with his elbow first left none of its samples turned, or ELBOW_WINS_BY fewer than the
    best of item 3's places alone (``scores``: way -> (turned, off), as ``runs_scored`` keeps
    them). A gain the last laying need not confirm is not taken."""
    elbow = [n for (way, _), (n, _) in scores.items() if way == "elbow"]
    alone = [n for (way, _), (n, _) in scores.items() if way == "alone"]
    if not elbow:
        return False
    best = min(elbow)
    return best == 0 or not alone or best <= min(alone) - ELBOW_WINS_BY


def runs_next(runs: list[dict], equal: float) -> bool:
    """SOLVER 20.13, items 3, 17 and 19: each run not done goes to its next way; once none does,
    each run goes, once, to the way that left its wrist turned in the fewest samples, then its
    fingertip least off (``equal`` apart as good), then item 3's places alone, then the first
    tried; the ways with his elbow first only where ``elbow_may``. Returns whether any run
    moved (another try is laid)."""
    moved = False
    for r in runs:
        if not r.get("settled") and not r["done"] and r["at"] + 1 < len(r["states"]):
            r["at"] += 1
            moved = True
    if moved or all(r.get("settled") for r in runs):
        return moved
    for r in runs:
        r["settled"] = True
        may = elbow_may(r["scores"])
        order = [s for s in r["states"] if s in r["scores"] and (may or s[0] == "alone")]

        def worse(s, r=r, order=order):
            turned, off = r["scores"][s]
            return turned, round(off / equal), s[0] != "alone", order.index(s)

        best = r["states"].index(min(order, key=worse))
        if best != r["at"]:
            r["at"] = best
            moved = True
    return moved


def state_text(r: dict, state: tuple[str, int]) -> str:
    """A run's way as the notes give it: the place (t; "table" for the table's), his elbow
    first or not."""
    way, i = state
    place = "table" if i < 0 else f"{r['places'][i] + 0.0:+.1f}"  # no "-0.0"
    return place if way == "alone" else f"elbow {place}"


def runs_text(runs: list[dict], outside: list[int], spc: float, u0: float) -> str:
    """SOLVER 20.13, items 3 and 17: each run's counts, the ways it was laid (``state_text``),
    and there in how many samples near it the wrist turned and how far the fingertip was off at
    most (cm, as Contacts reads it)."""
    parts = [
        f"{u0 + r['lo'] / spc:.2f} to {u0 + r['hi'] / spc:.2f}: "
        + ", ".join(
            f"{state_text(r, s)} turned {n} tip {off * 100:.1f}"
            for s, (n, off) in r["scores"].items()
        )
        for r in runs
    ]
    if outside:
        parts.append(f"turned near no run: {spans_text(outside, spc, u0)}")
    return "; ".join(parts)


PLACE_RATES = [0.0, 0.0]  # 20.13, item 3: hold_shift a sample as t, toward the arm end and back
# 20.13, item 3: while a try is made, [the stdout, what the try printed]; main() shows it if the
# bake fails in the try.
PENDING_OUT: list = []


# 20.13, item 14: where 17.16 turns his wrist for a forearm steeper than WRIST_REST, his elbow
# swings first (17.17, ruling 2), within ELBOW_SWING_MOST of the wished elbow either way and the
# cells his table finds clear, ELBOW_SWING_STEP at a time; one try, before item 3's places.
ELBOW_SWING_MOST = math.radians(60)  # CLEAR_PHIS' ends
ELBOW_SWING_STEP = math.radians(5)
ELBOW_NEED: dict = {}  # sample -> (swing, e before, e reached, phi, what stopped each way)
# 20.13, item 17: ELBOW_NEED as the first try's laying found it, at the table's places: the swing
# each run laid with his elbow first is given.
ELBOW_FIRST: dict = {}


def run_elbow(lo: int, hi: int, gap: int, first: dict) -> list[int]:
    """SOLVER 20.13, item 17: the samples within ``gap`` of a run (``lo`` to ``hi``) where his
    elbow would swing on the first try (``first``: ELBOW_FIRST)."""
    return [k for k in range(lo - gap, hi + gap + 1) if first.get(k, (0.0,))[0]]


def elbow_needs(runs: list[dict], gap: int, first: dict, n: int) -> list[float]:
    """SOLVER 20.13, item 17: the swing each sample needs (0 where none, ``elbow_shift`` eases
    it): ELBOW_FIRST's near each run laid with his elbow first, nothing near the others."""
    need = [0.0] * n
    for r in runs:
        if r["states"][r["at"]][0] == "elbow":
            for k in run_elbow(r["lo"], r["hi"], gap, first):
                if 0 <= k < n:
                    need[k] = first[k][0]
    return need


def way_best(r: dict, way: str) -> tuple[str, int, float] | None:
    """A run's best way of one kind ("elbow" or "alone") by its scores, as ``runs_next`` ranks
    them (fewest turned, then the fingertip, then the first tried): (its text, turned, off)."""
    ways = [s for s in r["states"] if s[0] == way and s in r["scores"]]
    if not ways:
        return None
    s = min(
        ways, key=lambda s: (r["scores"][s][0], round(r["scores"][s][1] / TIP_EQUAL), ways.index(s))
    )
    return state_text(r, s), *r["scores"][s]


def elbow_kept(runs: list[dict], gap: int, first: dict, spc: float, u0: float) -> list[str]:
    """SOLVER 20.13, items 17 and 19's note: each run his elbow would swing for, the way it
    keeps (``state_text``) with its score on the search laying, the other way's best, whether
    item 19 let his elbow go first, and where it does, by how much it swings at most."""
    out = []
    for r in runs:
        ks = run_elbow(r["lo"], r["hi"], gap, first)
        if not ks:
            continue
        state = r["states"][r["at"]]
        n, off = r["scores"].get(state, (0, 0.0))
        other = way_best(r, "alone" if state[0] == "elbow" else "elbow")
        text = (
            f"{u0 + r['lo'] / spc:.2f} to {u0 + r['hi'] / spc:.2f} keeps {state_text(r, state)}, "
            f"turned {n} tip {off * 100:.1f}"
        )
        if other:
            text += f" (best {'alone' if state[0] == 'elbow' else 'with his elbow first'}: "
            text += f"{other[0]} turned {other[1]} tip {other[2] * 100:.1f}"
            if state[0] == "alone" and not elbow_may(r["scores"]):
                text += f"; neither clear nor {ELBOW_WINS_BY} fewer, item 19"
            text += ")"
        if state[0] == "elbow":
            most = max(ks, key=lambda k: abs(first[k][0]))
            text += (
                f" (swung in {len(ks)} samples by up to {math.degrees(first[most][0]):+.0f} deg, "
                f"count {u0 + most / spc:.2f}, e {math.degrees(first[most][1]):.0f} to "
                f"{math.degrees(first[most][2]):.0f})"
            )
        out.append(text)
    return out


def elbow_choice(scans: list[tuple[float, float]], most: float, e0: float) -> tuple[float, float]:
    """SOLVER 20.13, item 14: from the swings tried (swing, the forearm's elevation e there; rad),
    the least swing that brings e to at most ``most``; with none, the one with the least e (the
    lesser swing of equals); none at all, or none lower than ``e0``: no swing. Returns (swing,
    e)."""
    reach = [(abs(d), d, e) for d, e in scans if e <= most]
    if reach:
        _, d, e = min(reach)
        return d, e
    if not scans:
        return 0.0, e0
    d, e = min(scans, key=lambda s: (round(s[1], 9), abs(s[0])))
    return (d, e) if e < e0 else (0.0, e0)


def elbow_shift(need: list[float], w: int) -> list[float]:
    """SOLVER 20.13, item 14: his elbow's added swing per sample from the swing each sample needs
    (0 where none), eased as his table's path is (a running mean over ``w`` samples either side),
    on the need widened by ``w`` first so that no sample falls short of its need; each way apart."""

    def one(part: list[float]) -> list[float]:
        n = len(part)
        wide = [max(part[max(0, i - w) : i + w + 1]) for i in range(n)]
        return running_mean(wide, w)

    up = one([max(v, 0.0) for v in need])
    down = one([max(-v, 0.0) for v in need])
    return [a - b for a, b in zip(up, down, strict=True)]


def elbow_note(kept: list[str], left: dict, turned: list[int], spc: float, u0: float) -> str:
    """SOLVER 20.13, items 14, 17 and 19's note: the way each run his elbow would swing for keeps
    (``kept``, ``elbow_kept``), then each sample where his wrist is still turned as keyed: the
    forearm's elevation, as keyed and the least the elbow's scan reached on the last laying
    (``left``, ELBOW_NEED), and what stopped the elbow each way."""
    text = "NOTE his elbow before his wrist (20.13, items 14, 17 and 19): " + (
        "; ".join(kept) if kept else "no run of turned samples his elbow would swing for"
    )
    parts = []
    for k in turned:
        if k not in left:
            parts.append(f"{u0 + k / spc:.2f} (not for steepness)")
            continue
        d, e0, e, phi, stops = left[k]
        parts.append(
            f"{u0 + k / spc:.2f} (e {math.degrees(e0):.0f}, the elbow's scan down to "
            f"{math.degrees(e):.0f} at {math.degrees(d):+.0f} deg more from phi "
            f"{math.degrees(phi):+.0f}; stopped by {stops[0]} one way, {stops[1]} the other)"
        )
    return text + (
        "; his wrist still turned as keyed in " + f"{len(turned)} samples: " + ", ".join(parts)
        if turned
        else "; his wrist turned as keyed in no sample"
    )


def his_place_note(moves: list[str], t0: list[float], t: list[float], spc: float, u0: float) -> str:
    """SOLVER 20.13, item 3's note: each try that moved his hand's place, how far the place moved
    in the end and over which counts, and where his wrist is still turned as keyed."""
    left = sorted(k for k, v in HIS_TURNED.items() if v[0])
    shift = [b - a for a, b in zip(t0, t, strict=True)]
    moved = [k for k, s in enumerate(shift) if abs(s) > 1e-9]
    text = "NOTE his hand's place before his wrist's turn (20.13, item 3): "
    if not moves:
        return text + (
            "his wrist is not turned as keyed; the place as the table has it"
            if not left
            else f"turned as keyed in {len(left)} samples, and no try made: "
            + spans_text(left, spc, u0)
        )
    most = max(moved, key=lambda k: abs(shift[k])) if moved else 0
    text += "; ".join(moves)
    if moved:
        text += (
            f"; the place moved in {len(moved)} samples ({spans_text(moved, spc, u0)}), by up to "
            f"{shift[most]:+.2f} of his track (count {u0 + most / spc:.2f})"
        )
    turned = ", ".join(
        f"{u0 + k / spc:.2f} (D {math.degrees(HIS_TURNED[k][1]):+.0f}, m {HIS_TURNED[k][2]:.2f}, "
        f"e {math.degrees(HIS_TURNED[k][3]):.0f})"
        for k in left[:12]
    )
    return text + (
        f"; his wrist still turned as keyed in {len(left)} samples: {turned}"
        if left
        else "; his wrist turned as keyed in no sample"
    )


def spans_text(ks: list[int], spc: float, u0: float) -> str:
    """Sorted samples as runs of counts: "a to b, c"."""
    runs, first = [], None
    for a, b in zip(ks, [*ks[1:], None], strict=False):
        first = a if first is None else first
        if b != a + 1:
            runs.append(
                f"{u0 + first / spc:.2f}"
                if first == a
                else f"{u0 + first / spc:.2f} to {u0 + a / spc:.2f}"
            )
            first = None
    return ", ".join(runs)


def kept_counts(lead, foll, short: dict) -> tuple:
    """20.13, item 3: what a laying adds to the bake's printed counts and largest values, and
    what the dancers carry from one posed sample to the next, kept before a try that may be made
    again: a try made again starts as the first did."""
    return (
        collections.Counter(FINGERS_OPEN_SHORT),
        collections.Counter(THUMB_SEEN),
        ON_BACK_MISSES[0],
        GRIP_APART_SHORT[0],
        GRIP_PLANE_LEFT[0],
        dict(short),
        dict(lead.bend_most),
        dict(foll.bend_most),
        dict(lead.last_q),
        dict(foll.last_q),
        [
            (
                dict(d.rolls),
                *({s: type(v)(v) for s, v in x.items()} for x in (d.curls, d.extra, d.short)),
            )
            for d in (lead, foll)
        ],
    )


def put_back_counts(kept: tuple, lead, foll, short: dict) -> None:
    """20.13, item 3: the counts as ``kept_counts`` found them."""
    FINGERS_OPEN_SHORT.clear()
    FINGERS_OPEN_SHORT.update(kept[0])
    THUMB_SEEN.clear()
    THUMB_SEEN.update(kept[1])
    ON_BACK_MISSES[0], GRIP_APART_SHORT[0], GRIP_PLANE_LEFT[0] = kept[2:5]
    short.clear()
    short.update(kept[5])
    lead.bend_most, foll.bend_most = dict(kept[6]), dict(kept[7])
    lead.last_q, foll.last_q = dict(kept[8]), dict(kept[9])
    for d, (rolls, curls, extra, short_) in zip((lead, foll), kept[10], strict=True):
        d.rolls = dict(rolls)
        d.curls, d.extra, d.short = (
            {s: type(v)(v) for s, v in x.items()} for x in (curls, extra, short_)
        )


def place_shift(need: list[float], out: float, back: float) -> list[float]:
    """SOLVER 20.13, item 3: his hand's shift along his track per sample (t) from the shift
    each sample needs (0 where none): at most ``out`` a sample toward the arm end and ``back``
    toward the back end (hold_shift as t), never short of the need, setting off before it is
    needed and coming back after it at that speed: each way's envelope, as the give's (13.2)."""
    n = len(need)
    ahead = slew_envelope([max(v, 0.0) for v in need], [out] * n)
    behind = slew_envelope([max(-v, 0.0) for v in need], [back] * n)
    return [a - b for a, b in zip(ahead, behind, strict=True)]


HAND_BONE = re.compile(r"(hand|thumb|index|middle|ring|pinky)(_\d\d)?_(?P<s>[lr])$")


def wrist_terms(axis: Vector, out: Vector, laid: Vector, wish: Vector, fingers: Vector) -> tuple:
    """17.16's terms for a resting hand: (bend asked of ``fingers``, elevation e of the forearm
    off the surface, D the laid fingers' angle from the forearm's projection about ``out``, m
    the share of the raw ``wish`` in the surface, psi the given fingers' angle as D)."""
    axis, out, wish = axis.normalized(), out.normalized(), wish.normalized()
    s = axis.dot(out)
    e = math.asin(min(1.0, abs(s)))
    u = axis - out * s

    def about(v: Vector) -> float:
        w = v - out * v.dot(out)
        return math.atan2(out.dot(u.cross(w)), u.dot(w)) if min(u.length, w.length) > 1e-9 else 0.0

    m = (wish - out * wish.dot(out)).length
    return axis.angle(fingers.normalized(), 0.0), e, about(laid), m, about(fingers)


def hand_bones(posed: dict, s: str) -> list[str]:
    """The posed hand and finger bones of one side (``s``: "l" or "r")."""
    return [n for n in posed if (m := HAND_BONE.match(n)) and m["s"] == s]


HER_ARM_NEAR = 0.03  # m: 20.13 item 23, step 7: a point of his this near her arm is at her arm


def off_arm(point, radius: float, arm: list, near: float = HER_ARM_NEAR) -> bool:
    """SOLVER 20.13 item 23, steps 7a and 7b: whether a point of his (with its sphere's radius)
    is away from her arm, given as the chain of its points ``[(centre, radius)]``: not within
    ``near`` of the surface of any capsule between two neighbours of the chain."""
    for (a, ra), (b, rb) in zip(arm, arm[1:], strict=False):
        ab = b - a
        length = ab.dot(ab)
        w = 0.0 if length <= 0.0 else min(max((point - a).dot(ab) / length, 0.0), 1.0)
        if (point - (a + ab * w)).length - (ra + (rb - ra) * w) - radius < near:
            return False
    return True


def not_her_arm(her: Dancer, pose: dict):
    """The ``keep`` that reads his arm and hand against her body but not against her resting
    (left) arm: his arm does not answer hers (SOLVER 20.13 item 23, rulings 2 and 3)."""
    arm = her.arm_points(ARMS[RESTING["her"][1]], pose)
    return lambda p, r: off_arm(p, r, arm)


HER_CAP_TRIES = 3  # step 7 (ruling 2): her elbow brought under HER_LAST_HIGH in this many moves


def elbow_excess(posed: dict, side: str, most: float) -> float:
    """SOLVER 20.13 item 23, step 7 (ruling 2): how far an arm's elbow is above its shoulder
    joint past ``most`` (m, 0 when not), as Contacts reads it (elbow_reading)."""
    s = ARMS[side]
    return max(
        posed[f"lowerarm_{s}"].translation[2] - posed[f"upperarm_{s}"].translation[2] - most, 0.0
    )


def pose_arm_capped(me: Dancer, who: str, side: str, posed: dict, fwd, wrist, elbow) -> None:
    """pose_arm, and for her resting arm the elbow brought down under HER_LAST_HIGH over her
    shoulder joint (ruling 2: never over 10 cm, in any clip, at any sample): the elbow's aim
    lowered by what is over, HER_CAP_TRIES times at most. His arm as ever."""
    me.pose_arm(side, posed, fwd, wrist, elbow)
    if who != "her":
        return
    aim = elbow.copy()
    for n in range(HER_CAP_TRIES):
        over = elbow_excess(posed, side, HER_LAST_HIGH - 0.002)
        if over <= 0.0:
            return
        if n == 0 and CAP_K:  # 20.13 item 23 (Fable's trace): where the cap acted, by how much
            CAP_ACTED[CAP_K[0]] = max(CAP_ACTED.get(CAP_K[0], 0.0), over)
        aim.z -= over + 0.005
        me.pose_arm(side, posed, fwd, wrist, aim)


def arm_deepest(me: Dancer, side: str, posed: dict, on: PosedSurface, keep=None):
    """The arm's deepest point inside the partner's posed mesh past ARM_CLEAR_AT, as
    the publish gate measures it (17.7's contact parts without SKIN_GAP, untrusted readings
    left out): (depth past the surface less radius and skin, the outward direction, the share
    of the elbow's move that point makes), or None when the arm is clear. ``keep(point,
    radius)`` (20.13 item 23, steps 7a and 7b): only the points it keeps are read."""
    lie, _ = ARM_CONTACT[me.role]
    levers = (0.4, 0.6, 0.8, 1.0, 0.75, 0.5, 0.25, 0.0)
    best = None
    points = me.arm_points(ARMS[side], posed)
    for (p, r), part, lever in zip(points, ARM_PARTS, levers, strict=True):
        if keep is not None and not keep(p, r):
            continue
        g, out, _, trusted = on.nearest(p)
        if not trusted and g < 0:
            continue
        depth = -(g - r - (0.0 if part in lie else SKIN_GAP))
        if depth > ARM_CLEAR_AT and (best is None or depth > best[0]):
            best = (depth, out, lever)
    return best


class PosedSurface:
    """SOLVER 17.13: one dancer's skin and clothes as evaluated at one frame, the surface the
    partner's hands are laid against and the second look measures on. The side comes from the
    nearest face's normal (clothes are open shells, the skin under them deleted)."""

    def __init__(self, dancer: Dancer, depsgraph) -> None:
        from mathutils.bvhtree import BVHTree

        self.trees = []
        for o in dancer.rig.children:
            if o.type == "MESH" and o.get("MhObjectType") in ("Basemesh", "Clothes"):
                world = o.matrix_world.copy()
                self.trees.append(
                    (
                        BVHTree.FromObject(o, depsgraph),
                        world,
                        world.inverted(),
                        world.to_3x3().inverted().transposed(),
                        o.name.split(".", 1)[-1],
                    )
                )

    def nearest(self, point: Vector) -> tuple[float, Vector, str, bool]:
        """(signed distance in metres, negative inside; the outward direction; the mesh; whether
        the side can be trusted: not where the nearest face is over POSED_TRUST away)."""
        best = None
        for tree, world, inv, normals, mesh in self.trees:
            q = inv @ point
            loc, normal, _, _ = tree.find_nearest(q)
            if loc is None:
                continue
            dist = (point - world @ loc).length
            if best is None or dist < best[0]:
                best = (dist, (normals @ normal).normalized(), (q - loc).dot(normal) >= 0, mesh)
        if best is None:
            return math.inf, UP.copy(), "-", True
        dist, out, outside, mesh = best
        return (dist if outside else -dist), out, mesh, dist <= POSED_TRUST

    def gap(self, point: Vector, radius: float = 0.0) -> tuple[float, Vector]:
        g, out, _, _ = self.nearest(point)
        return g - radius, out


def posed_measure(dancers: dict, contacts: Contacts) -> dict:
    """SOLVER 17.12: each kept sample's spheres against the partner's meshes as rendered at
    that frame (skin and clothes, evaluated with the bake's keys): (sample, who) -> [(gap,
    part, mesh, the probe's gap, trusted)], the gap the sphere's distance from the nearest
    surface, negative inside, less its radius and skin. 20.13, item 15: every sample's resting
    hands too, the same way, into ``contacts.hand_posed``: (sample, who) -> [(gap, part)]."""
    scene = bpy.context.scene
    role_of = {w[0]: w[2] for w in Contacts.WHO}
    partner = {"leader": "follower", "follower": "leader"}
    out = {}
    hands = contacts.hand_spheres
    for k in sorted(set(contacts.keep) | {k for k, _ in hands}):
        scene.frame_set(k)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        surfaces: dict[str, PosedSurface] = {}

        def on(who: str, surfaces=surfaces, depsgraph=depsgraph) -> PosedSurface:
            other = partner[role_of[who]]
            if other not in surfaces:
                surfaces[other] = PosedSurface(dancers[other], depsgraph)
            return surfaces[other]

        for who, spheres in contacts.keep.get(k, {}).items():
            rows = []
            for point, radius, skin, part, probe in spheres:
                g, _, mesh, trusted = on(who).nearest(point)
                rows.append((g - radius - skin, part, mesh, probe, trusted or g >= 0))
            out[k, who] = rows
        for who in role_of:
            if (k, who) in hands:  # the hand's spheres keep no skin (measured)
                contacts.hand_posed[k, who] = [
                    (on(who).nearest(point)[0] - radius, part)
                    for point, radius, part in hands[k, who]
                ]
    return out


MAP_FILE: dict = {}  # "path": where map_line() writes, beside the anim file


def map_line(text: str, show: bool = True) -> None:
    """A line of a map: into the maps file beside the anim file (kept when the bake stops), and
    printed as a NOTE when ``show``."""
    if "path" in MAP_FILE:
        with MAP_FILE["path"].open("a", encoding="utf-8") as out:
            out.write(text + "\n")
    if show:
        print("NOTE " + text)


# m from LEAD_HAND_UP, in order of preference (17.21: the highest with a home)
HIS_HEIGHTS = (0.04, 0.0, -0.04, -0.08, -0.12)
HIS_MAP_TS = tuple(i / 10 - 1 for i in range(21))  # his track, back end -1, arm end 1
HIS_HOME_T_MOST = HIS_T_MOST  # 17.17: past it his hand would leave her back


def his_map(lead: Dancer, lp: dict, lf, foll: Dancer, her_posed: dict, her_hand, wish_at) -> dict:
    """17.10's map: for each height, t and turn of his elbow, (his limb's depth in her, m; her
    arm's depth in him; her arm under his). ``her_posed``: her pose with her arm at home;
    ``her_hand``: its (palm, fingers); ``wish_at(t, up)``: embrace()'s answer there."""
    her_shape = foll.body.shape(her_posed)
    her_spheres = limb_spheres(foll, "left", her_posed, *her_hand)
    shoulder = lead.shoulder("right", lp)
    cells = {}
    for h in HIS_HEIGHTS:
        for i, t in enumerate(HIS_MAP_TS):
            lt, le, _, _ = wish_at(t, LEAD_HAND_UP + h)
            target, (palm, fingers, _) = lt["right"], lt["hold"]["right"]
            for j in range(360 // MAP_PHI_STEP):
                posed = dict(lp)
                elbow = swing(le["right"], shoulder, target, math.radians(j * MAP_PHI_STEP))
                lead.pose_arm("right", posed, lf, target, elbow)
                his = foll.body.gaps(
                    her_posed, limb_spheres(lead, "right", posed, palm, fingers), her_shape
                )
                hers = lead.body.gaps(posed, her_spheres, lead.body.shape(posed))
                cells[h, i, j] = (
                    -min(g for g, _ in his),
                    -min(g for g, _ in hers),
                    arm_under(foll, her_posed, lead, posed),
                )
    return cells


def his_home_cell(
    cells: dict, t_wish: float, heights: tuple = HIS_HEIGHTS
) -> tuple[float, int, int] | None:
    """17.10 as 17.11 mends it: the clear cell, its neighbours in t and phi clear (the table
    never moves the height), nearest the wish: ``heights`` in their order, the first with such a
    cell; t weighing MAP_T_COST of phi; none from HIS_HOME_T_MOST on. A place past the track's
    ends is not clear."""
    nphi = 360 // MAP_PHI_STEP

    def clear(h: float, i: int, j: int) -> bool:
        if not 0 <= i < len(HIS_MAP_TS):
            return False
        mine, hers, under = cells[h, i, j % nphi]
        return mine <= CLEAR_FAIL_DEPTH and hers <= CLEAR_FAIL_DEPTH and not under

    i_wish = min(range(len(HIS_MAP_TS)), key=lambda i: abs(HIS_MAP_TS[i] - t_wish))
    for h in heights:
        best, home = math.inf, None
        for i, t in enumerate(HIS_MAP_TS):
            if t >= HIS_HOME_T_MOST - 1e-9:
                continue
            for j in range(nphi):
                if not all(clear(h, i + a, j + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):
                    continue
                cost = MAP_T_COST * abs(i - i_wish) + min(j, nphi - j)
                if cost < best:
                    best, home = cost, (h, i, j)
        if home is not None:
            return home
    return None


def best_his_cell(cells: dict, t_wish: float) -> tuple[float, int, int]:
    """With no home: the clear cell (t short of HIS_HOME_T_MOST) with the most clear
    neighbours in t and phi at its height, nearest the wish; the least deep cell if none is
    clear."""
    nphi = 360 // MAP_PHI_STEP
    i_wish = min(range(len(HIS_MAP_TS)), key=lambda i: abs(HIS_MAP_TS[i] - t_wish))

    def clear(h: float, i: int, j: int) -> bool:
        if not 0 <= i < len(HIS_MAP_TS):
            return False
        mine, hers, under = cells[h, i, j % nphi]
        return mine <= CLEAR_FAIL_DEPTH and hers <= CLEAR_FAIL_DEPTH and not under

    ok = [k for k in cells if clear(*k) and HIS_MAP_TS[k[1]] < HIS_HOME_T_MOST - 1e-9]
    if not ok:
        return min(cells, key=lambda k: max(cells[k][0], cells[k][1]) + (0.1 if cells[k][2] else 0))
    return max(
        ok,
        key=lambda k: (
            sum(clear(k[0], k[1] + a, k[2] + b) for a in (-1, 0, 1) for b in (-1, 0, 1)),
            -(MAP_T_COST * abs(k[1] - i_wish) + min(k[2], nphi - k[2])),
        ),
    )


def his_home_roomy(cells: dict, best: tuple[float, int, int]) -> tuple[tuple, int] | None:
    """17.20, only when 17.10's strict rule found no home at ``best``'s height: ``best``
    (best_his_cell's cell at that height) is the home if it is clear, its two neighbours in phi
    are clear and one of its neighbouring rows of t is clear in all three cells, that row on the
    map and not past HIS_T_MOST. Returns (the home, the row of t on its other side), or None."""
    nphi = 360 // MAP_PHI_STEP
    h, i, j = best

    def clear(i: int, j: int) -> bool:
        if not 0 <= i < len(HIS_MAP_TS) or HIS_MAP_TS[i] > HIS_T_MOST + 1e-9:
            return False
        mine, hers, under = cells[h, i, j % nphi]
        return mine <= CLEAR_FAIL_DEPTH and hers <= CLEAR_FAIL_DEPTH and not under

    if not all(clear(i, j + b) for b in (-1, 0, 1)):
        return None
    for a in (-1, 1):
        if all(clear(i + a, j + b) for b in (-1, 0, 1)):
            return (h, i, j % nphi), i - a
    return None


def his_home_by_height(cells: dict, t_wish: float) -> tuple[tuple, int | None] | None:
    """17.21 B2: his home at the highest height that has one. The heights from the top, each
    by 17.10's strict rule and then by 17.20's (its best cell among that height's cells).
    Returns (the home, None) for a strict home, (the home, the row of t on its other side) for
    one with room on one side, or None: the bake stops."""
    for h in sorted({k[0] for k in cells}, reverse=True):
        at = {k: v for k, v in cells.items() if k[0] == h}
        home = his_home_cell(at, t_wish, (h,))
        if home is not None:
            return home, None
        roomy = his_home_roomy(at, best_his_cell(at, t_wish))
        if roomy is not None:
            return roomy
    return None


def find_his_home(
    lead: Dancer,
    lp: dict,
    lf,
    foll: Dancer,
    fp: dict,
    ff,
    wish_at,
    her_cfg: dict,
    t_wish: float,
    trace: bool = False,
) -> None:
    """17.10: his map with her arm at her home (HER_HOME, found first), and his home into
    HIS_HOME; the bake stops if the map has none."""
    tracks: dict = {}
    lt, le, _, _ = wish_at(t_wish, LEAD_HAND_UP, tracks)
    mine = dict(lp)
    lead.pose_arm("right", mine, lf, lt["right"], le["right"])
    line = her_line(tracks)
    wrist, elbow, palm, fingers = her_pose(
        lead, mine, foll, fp, line, her_cfg, 0.0, lead.body.shape(mine)
    )
    her_posed = dict(fp)
    foll.pose_arm("left", her_posed, ff, wrist, elbow)
    cells = his_map(lead, lp, lf, foll, her_posed, (palm, fingers), wish_at)
    found = his_home_by_height(cells, t_wish)
    home, other = (None, None) if found is None else found
    o, f, r = foll.chest(fp)

    def c(v: Vector) -> str:
        d = v - o
        return f"({d.dot(f) * 100:+.0f} fwd {d.dot(r) * 100:+.0f} right {d.z * 100:+.0f} up)"

    nphi = 360 // MAP_PHI_STEP
    for h in sorted(HIS_HEIGHTS, reverse=True):
        clear = sum(
            1
            for i in range(len(HIS_MAP_TS))
            for j in range(nphi)
            if cells[h, i, j][0] <= CLEAR_FAIL_DEPTH
            and cells[h, i, j][1] <= CLEAR_FAIL_DEPTH
            and not cells[h, i, j][2]
        )
        map_line(
            f"his map (17.10) hand {h * 100:+.0f} cm: {clear} of {len(HIS_MAP_TS) * nphi} "
            "cells clear; rows t -1 (across her back) to 1 (her upper arm), columns phi 0 to "
            f"{360 - MAP_PHI_STEP} by {MAP_PHI_STEP}; '.' clear, 'u' her arm under his, 'h' "
            "her arm in his, else cm his limb in her"
        )
        for i, t in enumerate(HIS_MAP_TS):
            marks = []
            for j in range(nphi):
                mine_, hers, under = cells[h, i, j]
                mark = (
                    "H"
                    if home == (h, i, j)
                    else "u"
                    if under
                    else f"{min(mine_ * 100, 99):.0f}"
                    if mine_ > CLEAR_FAIL_DEPTH
                    else "h"
                    if hers > CLEAR_FAIL_DEPTH
                    else "."
                )
                marks.append(f"{mark:>3}")
            map_line(f"his map {h * 100:+.0f} t {t:+.1f}:" + "".join(marks), trace)
    if home is None:
        best = best_his_cell(cells, t_wish)
        map_line(
            f"his map: no home; the best cell hand {best[0] * 100:+.0f} cm, t "
            f"{HIS_MAP_TS[best[1]]:+.1f}, phi {best[2] * MAP_PHI_STEP}: his limb "
            f"{cells[best][0] * 100:.1f} cm in her, hers {cells[best][1] * 100:.1f} in him, "
            f"under {cells[best][2]}"
        )
        map_line(
            "his map, the best cell's depths: "
            + "; ".join(
                f"hand {k[0] * 100:+.0f} t {HIS_MAP_TS[k[1]]:+.1f} phi {k[2] * MAP_PHI_STEP}: "
                f"his {cells[k][0] * 100:.1f} hers {cells[k][1] * 100:.1f} under {cells[k][2]}"
                for k in sorted(
                    cells, key=lambda k: max(cells[k][0], cells[k][1]) + (0.1 if cells[k][2] else 0)
                )[:5]
            )
        )
        if os.environ.get("TANGO_HIS_BEST") != "1":
            raise RuntimeError(
                "SOLVER 17.10: his map at the square pose has no clear cell with clear "
                "neighbours; the bake stops here (the map and the best cell go to the designer; "
                "TANGO_HIS_BEST=1 bakes at the best cell for its stills)"
            )
        print("NOTE warn: no home on his map; baked at the best cell, for its stills only")
        home = best
    h, i, j = home
    HIS_HOME.update(t=HIS_MAP_TS[i], phi=math.radians(j * MAP_PHI_STEP), up=LEAD_HAND_UP + h)
    lt, le, _, _ = wish_at(HIS_HOME["t"], HIS_HOME["up"])
    shoulder = lead.shoulder("right", lp)
    rule, why = "(17.10), the highest height with one (17.21), strict", ""
    if other is not None:
        rule = "(17.10), the highest height with one (17.21), room on one side (17.20)"
        if 0 <= other < len(HIS_MAP_TS):
            depths = []
            for b in (-1, 0, 1):
                mine_, hers, under = cells[h, other, (j + b) % nphi]
                depths.append(
                    f"phi {(j + b) % nphi * MAP_PHI_STEP}: his {mine_ * 100:.1f} hers "
                    f"{hers * 100:.1f}" + (" under" if under else "")
                )
            why = f"; the row t {HIS_MAP_TS[other]:+.1f} not clear, cm in: " + ", ".join(depths)
        else:
            why = "; the other row is off the map"
    text = (
        f"his home {rule}: hand {h * 100:+.0f} cm, t {HIS_HOME['t']:+.1f}, phi "
        f"{j * MAP_PHI_STEP} deg; wrist {c(lt['right'])}, elbow "
        f"{c(swing(le['right'], shoulder, lt['right'], HIS_HOME['phi']))} in her chest frame{why}"
    )
    map_line(text)


def her_line(tracks: dict) -> list[Vector]:
    """Her whole track, its back end first: across his back, the home spot, his shoulder top,
    the outside of his upper arm."""
    back, arm = tracks["her"]
    return list(reversed(back)) + arm[1:]


def her_wish_place(foll: Dancer, fp: dict, line: list[Vector], reach: float) -> float:
    """17.8 step 1: the fraction of her track where her wrist is ``reach`` of her arm's length
    from her left shoulder, looked for from the arm end (the outside of his upper arm) toward
    the back: further from her the wrist goes down his arm, closer over the top."""
    shoulder = foll.shoulder("left", fp)
    want = reach * sum(foll.lengths["arm_l"])
    length = track_length(line)
    steps = 400
    for i in range(steps + 1):
        s = 1.0 - i / steps
        if (track_point(line, s * length) - shoulder).length >= want:
            return s
    return 0.0


def her_elbow(
    foll: Dancer, fp: dict, wrist: Vector, right: Vector, drop: float, phi: float
) -> Vector:
    """17.8 step 2: her elbow on the circle her arm allows about the line from her shoulder to
    ``wrist``, at the point toward his ``right`` lowered ``drop`` (radians) under level, turned
    by ``phi`` about that line."""
    shoulder = foll.shoulder("left", fp)
    upper, fore = foll.lengths["arm_l"]
    axis = wrist - shoulder
    d = min(max(axis.length, 1e-6), 0.999 * (upper + fore))
    u = axis.normalized()
    x = (upper * upper - fore * fore + d * d) / (2 * d)
    h = math.sqrt(max(upper * upper - x * x, 0.0))
    want = right * math.cos(drop) - UP * math.sin(drop)
    perp = want - u * want.dot(u)
    if perp.length < 1e-6:
        perp = UP.cross(u)
    return swing(shoulder + u * x + perp.normalized() * h, shoulder, wrist, phi)


def her_hand_at(
    lead: Dancer, lp: dict, foll: Dancer, line: list[Vector], s: float, shape, to_spine=False
) -> tuple[Vector, Vector, Vector]:
    """Her hand laid on him at the fraction ``s`` of her track: wrist, palm, fingers; with
    ``to_spine`` (20.13 item 23, step 10) the fingers level toward his spine. Else toward his
    back, turned toward his spine by S10B_IN (step 10b: over his shoulder's back edge)."""
    wrist = track_point(line, s * track_length(line))
    palm = lp["upperarm_r"].translation - wrist
    palm = palm.normalized() if palm.length > 1e-6 else -lead.chest(lp)[1]
    fingers = -lead.chest(lp)[1]
    inward = lead.chest(lp)[0] - wrist
    inward.z = 0.0
    if inward.length > 1e-6:  # step 10b: over the back edge, turned toward his spine
        fingers = fingers + inward.normalized() * S10B_IN
    if to_spine:
        fingers = lead.chest(lp)[0] - wrist
        fingers.z = 0.0
    fingers = fingers - palm * fingers.dot(palm)
    fingers = fingers.normalized() if fingers.length > 1e-6 else UP
    return lay_hand(foll, "left", lambda p: lead.body.gap(lp, p, 0.0, shape), wrist, palm, fingers)


def her_base(foll: Dancer, fp: dict, line: list[Vector], cfg: dict) -> float:
    """Her home's place on her track at this pose: the reach rule of 17.8 step 1, carried by
    the home's offset from the wish at the square pose."""
    s = her_wish_place(foll, fp, line, cfg["reach"]) + HER_HOME["shift"]
    return min(max(s, 0.0), 1.0)


# SOLVER 20.11, item 11: her give, her home's place on her track per sample (her_base, which
# follows how far her shoulder is from his), eased over HER_EASE counts; and per sample, in his
# spine_03's frame, where that place alone puts her wrist (the movement it explains).
HER_EASE = 0.5
GIVE_STILL = 0.01  # m: shoulders whose distance varies less than this (rms) keep one place
HER_BASE: list = []
HER_EXPLAINED: dict = {}
HER_EASED: dict = {}  # HER_EXPLAINED eased over HER_EASE, once every sample has been laid
HER_SOLVED: dict = {}  # her wrist as the arms are solved, in his spine_03's frame (--trace)
# 20.11, item 18 (--trace): her wrist at each stage of the layings, in his spine_03's frame:
# sample -> {stage: Vector}; the first laying's "laid" and "held", the last laying's others.
HER_STAGES: dict = {}
KEYED_HERS: dict = {}  # 20.13 (--trace): her wrist as keyed, his spine_03 frame, per measured frame
KEYED_ARM: dict = {}  # 20.13, item 5 (--trace): her shoulder to wrist as keyed, share of her arm
# 20.11, item 19: who -> no_clear_spans' spans, as the clear solve found them
NO_CLEAR: dict = {"his": [], "her": []}


def give_line(dists: list[float], places: list[float]) -> tuple[float, float]:
    """SOLVER 20.11, item 11: her place on her track as a straight line in the distance of her
    shoulder joint from his, ``a + b * d``, fitted to ``places`` (the reach rule's, sample by
    sample) by least squares; never going back toward his back as she goes out (b >= 0), and
    level where the distance hardly changes."""
    n = len(dists)
    if n == 0:
        return 0.0, 0.0
    md, mp = sum(dists) / n, sum(places) / n
    var = sum((d - md) ** 2 for d in dists)
    if var < GIVE_STILL**2 * n:
        return mp, 0.0
    b = max(sum((d - md) * (p - mp) for d, p in zip(dists, places, strict=True)) / var, 0.0)
    return mp - b * md, b


U0 = [0.0]  # the clip's first count, for the notes of clear_paths


def true_runs(flags: list[bool]) -> list[tuple[int, int]]:
    """The runs of consecutive true ``flags``: (first index, last index) each."""
    runs: list[tuple[int, int]] = []
    for i, f in enumerate(flags):
        if f and runs and runs[-1][1] == i - 1:
            runs[-1] = (runs[-1][0], i)
        elif f:
            runs.append((i, i))
    return runs


def kept_places(
    places: list[float], bases: list[float], on: list[bool], needs: list[float] | None = None
) -> list[float]:
    """SOLVER 20.13, item 4: her place on her track per table sample (``places``, her give's
    line) with each stretch where the embrace is open (``on``: `open` or `hips_out` in force)
    at one place, the mean of the reach rule's (``bases``) over the stretch. Item 5: where the
    stretch needs a greater place for her arm to fit (``needs``: per sample, the least place
    where it is at most give_reach's hi of its length), the greatest of those."""
    out = list(places)
    for lo, hi in true_runs(on):
        kept = sum(bases[lo : hi + 1]) / (hi - lo + 1)
        if needs is not None:
            kept = max(kept, *needs[lo : hi + 1])
        out[lo : hi + 1] = [min(max(kept, 0.0), 1.0)] * (hi - lo + 1)
    return out


def eased(values: list[float], spc: float, counts: float) -> list[float]:
    """``values`` (one a sample) as a running mean over ``counts``."""
    return running_mean(values, max(int(round(counts * spc / 2)), 0))


def eased_points(points: dict, spc: float, counts: float) -> dict:
    """``points`` (sample -> a point in the partner's frame) eased over ``counts`` like
    ``eased``, each coordinate: where her give puts her hand moves with his arm sample by
    sample, and her hand is held steady over about as long (13.8, 17.19 4d)."""
    ks = sorted(points)
    if not ks:
        return {}
    axes = [eased([points[k][i] for k in ks], spc, counts) for i in range(3)]
    return {k: Vector((axes[0][m], axes[1][m], axes[2][m])) for m, k in enumerate(ks)}


def floor_place(rows: list, base: float, ts: tuple = CLEAR_TS) -> float:
    """SOLVER 20.11, item 14: where her give's place ``base`` is not clear at this sample, the
    least place toward the arm end that her clear table allows (a row with a clear cell at some
    turn of her elbow: not inside him, her arm not under his). 0, no floor, where ``base`` is
    clear, or where no row is (the table's path is left to find its way, as before). ``rows``:
    her_table's, one per t of ``ts``."""
    for t, row in zip(ts, rows, strict=True):
        if t >= 0 and any(d <= 0.0 and not under for d, under in row):
            return base + t * (1.0 - base) if t > 0 else 0.0
    return 0.0


def running_max(values: list[float], w: int) -> list[float]:
    n = len(values)
    return [max(values[max(0, i - w) : i + w + 1]) for i in range(n)]


def eased_floor(values: list[float], spc: float, counts: float) -> list[float]:
    """SOLVER 20.11, item 14: the floor (one a sample) raised ``counts`` / 2 ahead of where it
    is needed and let down as long after (a running max), then eased over ``counts`` (a running
    mean over as many samples): never under the floor itself, and one rise and one fall round
    each close pivot."""
    w = max(int(round(counts * spc / 2)), 0)
    return running_mean(running_max(values, w), w)


def her_pose(
    lead: Dancer,
    lp: dict,
    foll: Dancer,
    fp: dict,
    line: list[Vector],
    cfg: dict,
    t: float,
    shape,
    base: float | None = None,
) -> tuple[Vector, Vector, Vector, Vector]:
    """Her left arm at ``t`` of the table about home (0 home, -1 the back end, 1 the arm end),
    the elbow at home's turn: wrist, elbow, palm, fingers. The table's own turn is ``swing``.
    ``base``: her home's place, eased (item 11); found at this pose when not given."""
    base = her_base(foll, fp, line, cfg) if base is None else base
    s = base + t * (base if t < 0 else 1.0 - base)
    wrist, palm, fingers = her_hand_at(lead, lp, foll, line, s, shape)
    drop = math.radians(cfg["elbow_drop"])
    elbow = her_elbow(foll, fp, wrist, lead.chest(lp)[2], drop, HER_HOME["phi"])
    return wrist, elbow, palm, fingers


def rested_least(gaps: list, rest: float, arm: int = len(ARM_PARTS)) -> float:
    """Step 7 (ruling 2, point 1): the least gap of a limb's spheres (Body.gaps': (gap, what),
    the arm's ``arm`` points first), those of the arm in HER_REST_ON counted ``rest`` shallower."""
    return min(
        g + (rest if a < arm and what in HER_REST_ON else 0.0) for a, (g, what) in enumerate(gaps)
    )


def raised_lines(
    flags: list[bool],
    ks: list[int],
    spc: float,
    low: float,
    high: float,
    ease: float = HER_RAISE_EASE,
    join: float = HER_RAISE_JOIN,
) -> tuple[list[float], list[tuple[int, int]]]:
    """Step 7a: her elbow's line per table sample (samples ``ks``): ``high`` over the samples
    ``flags`` asks it at (two runs less than ``join`` counts apart are one), rising from ``low``
    over ``ease`` counts before each and falling over as long after, an envelope; and the
    raised spans, (first, last sample)."""
    spans: list[tuple[int, int]] = []
    for a, b in index_runs([m for m, f in enumerate(flags) if f]):
        if spans and ks[a] - spans[-1][1] < join * spc:
            spans[-1] = (spans[-1][0], ks[b])
        else:
            spans.append((ks[a], ks[b]))
    e = ease * spc
    out = []
    for k in ks:
        r = 0.0
        for ka, kb in spans:
            if ka <= k <= kb:
                r = 1.0
            elif e > 0 and ka - e < k < ka:
                r = max(r, (k - (ka - e)) / e)
            elif e > 0 and kb < k < kb + e:
                r = max(r, (kb + e - k) / e)
        out.append(low + (high - low) * r)
    return out, spans


def mix_values(a: float, b: float, w: float) -> float:
    """``w`` of the way from ``a`` to ``b`` (held_over's mix for plain numbers)."""
    return a + (b - a) * w


def held_over(values: list, spans: list, mix) -> list:
    """Steps 7a and 7b: a value per sample with each of ``spans`` ((first, last, the sample held,
    ease, ...), samples) held at the held sample's value, eased in over ``ease`` samples before
    and out over as many after: ``mix(value, held, w)``, w 0 to 1."""
    out = list(values)
    n = len(values)
    for k0, k1, kh, e, *_ in spans:
        held = values[kh]
        for k in range(max(0, k0 - e), min(n, k1 + e + 1)):
            if k0 <= k <= k1:
                w = 1.0
            elif k < k0:
                w = (k - (k0 - e)) / e
            else:
                w = (k1 + e - k) / e
            out[k] = mix(out[k], held, w)
    return out


def early_kept(
    places: list[float], ks: list[int], runs: list[tuple[int, int]], spc: float, counts: float
) -> list[float]:
    """Step 7e: her place per table sample with each kept stretch (``runs``, table samples)
    begun ``counts`` earlier: her hand reaches the kept place that much before the stretch's
    first pivot, its ease ending there."""
    out = list(places)
    for lo, _ in runs:
        for m in range(lo - 1, -1, -1):
            if ks[lo] - ks[m] > counts * spc + 1e-9:
                break
            out[m] = places[lo]
    return out


def held_samples(spans: list, n: int) -> set[int]:
    """Steps 7a and 7b: the samples inside ``spans`` (held_over's), with their ease."""
    return {k for k0, k1, _, e, *_ in spans for k in range(max(0, k0 - e), min(n, k1 + e + 1))}


def her_table(
    lead: Dancer,
    lp: dict,
    foll: Dancer,
    fp: dict,
    ff,
    line: list[Vector],
    cfg: dict,
    base: float | None = None,
    high: list | None = None,
    rest: float = 0.0,
) -> list[list[tuple[float, bool]]]:
    """17.3 about her home (17.9): for each t and phi of HER_PHIS, (depth of her limb in him
    beyond CLEAR_FAIL_DEPTH, m; her arm under his), his arm as solved. ``high`` (20.13 item
    23): filled with a row per t, for each phi how far her elbow stands above her own shoulder
    joint (m). ``rest`` (step 7, ruling 2 point 1): her arm's points may be this much deeper in
    his right upper arm or forearm (HER_REST_ON) and count as clear."""
    shape = lead.body.shape(lp)
    shoulder = foll.shoulder("left", fp)
    rows = []
    if high is not None:
        high.clear()
    for t in CLEAR_TS:
        wrist, elbow, palm, fingers = her_pose(lead, lp, foll, fp, line, cfg, t, shape, base)
        row, tall = [], []
        for phi in HER_PHIS:
            posed = dict(fp)
            foll.pose_arm("left", posed, ff, wrist, swing(elbow, shoulder, wrist, phi))
            gaps = lead.body.gaps(lp, limb_spheres(foll, "left", posed, palm, fingers), shape)
            depth = max(0.0, -rested_least(gaps, rest) - CLEAR_FAIL_DEPTH)
            row.append((depth, arm_under(foll, posed, lead, lp)))
            rise = posed["lowerarm_l"].translation.z - posed["upperarm_l"].translation.z
            tall.append(round(rise, 4))
        rows.append(row)
        if high is not None:
            high.append(tall)
    return rows


# SOLVER 20.13 item 23, step 10b (fable-2013-24): her left hand on the top of his right
# shoulder, its fingers over the back edge; its lines, measured in the bake (``step10b_at``).
S10B_IN = float(os.environ.get("TANGO_S10B_IN", "0.0"))  # fingers to his spine, of back
S10B_HOME = 0.03  # m: her palm's centre from the top of his shoulder over the joint, at most
S10B_BEHIND = 0.04  # m: her fingertips behind her palm's centre (toward his back), at least
S10B_SPINE = 0.02  # m: ... and nearer his spine than it, at least
S10B_JOINT = 0.03  # m: ... and behind his shoulder joint, at least
S10B_ELBOW = (0.06, 0.10)  # m: her elbow over her shoulder, at the square pose and at any sample
S10B_UPPER = 101.0  # degrees: her upper arm from straight down at the square pose, at most
S10B_FALL = 5.0  # degrees: her forearm falling toward the hand, at most
S10B_SLIDE = (0.06, 0.06, 2)  # m from home, m a count, turns a figure: at most
S10B_NECK = 0.06  # m: her palm's centre from the side of his neck, at least
STEP10B: dict = {}  # sample -> step10b_at's measures, as the last laying keyed them


def step10b_at(lead: Dancer, lp: dict, foll: Dancer, fp: dict) -> dict:
    """Step 10b's measures at one sample, from the poses being keyed: her palm's centre in his
    chest's frame (for the slide), from the top of his shoulder over the joint and from the side
    of his neck; her fingertips (their mean) behind her palm's centre, nearer his spine than it,
    behind his shoulder joint, and (the furthest of four) off him; her elbow over her shoulder,
    her upper arm from straight down, her forearm's fall toward the hand (degrees under level);
    the distance between the chests. Nearer his spine: sideways, along his chest's right."""
    shape = lead.body.shape(lp)
    origin, fwd, right = lead.chest(lp)
    back = -fwd
    palm = palm_centre(fp, "l")
    joint = lp["upperarm_r"].translation
    top = joint.copy()
    for _ in range(40):  # up from the joint to his surface
        if lead.body.gap(lp, top, 0.0, shape)[0] >= 0.0:
            break
        top = top + UP * 0.005
    neck0, neck1 = lp[NECK[0]].translation, lp[NECK[1]].translation
    mid = (neck0 + neck1) / 2
    out_ = palm - mid
    out_.z = 0.0
    out_ = out_.normalized() if out_.length > 1e-6 else right
    side = mid.copy()
    for _ in range(40):  # out from the neck's axis to its skin, toward her palm
        if lead.body.gap(lp, side, 0.0, shape)[0] >= 0.0:
            break
        side = side + out_ * 0.0025

    def aside(v: Vector) -> float:  # from his spine's line, sideways (along his right)
        return abs((v - origin).dot(right))

    tips = [foll.tip(f"{f}_03_l", fp) for f in FINGERS]
    tip = sum(tips, Vector()) / len(tips)  # the fingertips as one
    r = FINGER_RADIUS[foll.role]
    shoulder = fp["upperarm_l"].translation
    elbow = fp["lowerarm_l"].translation
    wrist = fp["hand_l"].translation
    fore = wrist - elbow
    to_frame = Matrix((fwd, right, UP))  # rows: his forward, right, up
    return {
        "at": to_frame @ (palm - origin),
        "home": (palm - top).length,
        "neck": (palm - side).length,
        "chests": (origin - foll.chest(fp)[0]).length,
        "behind": (tip - palm).dot(back),
        "spine": aside(palm) - aside(tip),
        "joint": (tip - joint).dot(back),
        "off": max(lead.body.gap(lp, t, r, shape)[0] for t in tips),
        "elbow": elbow.z - shoulder.z,
        "upper": math.degrees((elbow - shoulder).angle(-UP, 0.0)),
        "fall": math.degrees(math.asin(max(-1.0, min(1.0, -fore.z / max(fore.length, 1e-9))))),
    }


def correlation(a: list[float], b: list[float]) -> float:
    """Pearson's correlation of two equal lists; 0 where either does not vary."""
    n = len(a)
    if n < 2:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if va < 1e-12 or vb < 1e-12:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True)) / math.sqrt(va * vb)


def step10b_lines(ms: list[dict], spc: float, swing: float) -> dict:
    """Step 10b's lines over a clip (``step10b_at`` per sample, the square pose first): the
    worst of each, the slide from home (the square pose's place in his chest's frame), its most
    in a count, its turns (a turn counted once it comes back ``swing``), and the failed lines."""
    home = ms[0]["at"]
    w = max(int(round(spc)), 1)
    slide = [(m["at"] - home).length for m in ms]
    per_count = max(
        ((ms[i + w]["at"] - ms[i]["at"]).length for i in range(len(ms) - w)), default=0.0
    )
    turns, peak, going = 0, 0.0, 0
    for d in slide:  # the distance from home rising and falling: each fall of swing is a turn
        if going >= 0 and d > peak:
            peak = d
            going = 1
        elif going == 1 and peak - d >= swing:
            turns, going, peak = turns + 1, -1, d
        elif going == -1 and d < peak:
            peak = d
        elif going == -1 and d - peak >= swing:
            turns, going, peak = turns + 1, 1, d
    out = {
        "home": ms[0]["home"],
        "behind": min(m["behind"] for m in ms),
        "spine": min(m["spine"] for m in ms),
        "joint": min(m["joint"] for m in ms),
        "off": max(m["off"] for m in ms),
        "elbow0": ms[0]["elbow"],
        "elbow": max(m["elbow"] for m in ms),
        "upper0": ms[0]["upper"],
        "fall": max(m["fall"] for m in ms),
        "slide": max(slide),
        "per_count": per_count,
        "turns": turns,
        "neck": min(m["neck"] for m in ms),
        "follows": correlation([m["chests"] for m in ms], [m["neck"] for m in ms]),
    }
    rules = (
        ("1 home", out["home"] <= S10B_HOME),
        ("2 behind", out["behind"] >= S10B_BEHIND),
        ("2 spine", out["spine"] >= S10B_SPINE),
        ("2 joint", out["joint"] >= S10B_JOINT),
        ("2 on him", out["off"] <= FINGER_OFF),
        ("3 elbow", out["elbow0"] <= S10B_ELBOW[0] and out["elbow"] <= S10B_ELBOW[1]),
        ("3 upper arm", out["upper0"] <= S10B_UPPER),
        ("3 forearm", out["fall"] <= S10B_FALL),
        ("4 slide", out["slide"] <= S10B_SLIDE[0] and out["per_count"] <= S10B_SLIDE[1]),
        ("4 turns", out["turns"] <= S10B_SLIDE[2]),
        ("4 neck", out["neck"] >= S10B_NECK),
    )
    out["fail"] = [n for n, ok in rules if not ok]
    return out


STEP10_LAID_TS = (0.45, 0.50, 0.55)  # fable-2013-23 (readout): her hand laid on his back here


def step10_laid(lead: Dancer, lp: dict, foll: Dancer, fp: dict, ff, line, cfg: dict) -> None:
    """SOLVER 20.13 item 23, step 10 (fable-2013-23, a readout): her left hand laid on his back
    by the laying at the places STEP10_LAID_TS of her track: the palm on his surface
    (``her_hand_at``, fingers toward his spine), the hand turned onto it at the wrist
    (``pose_hand``), the fingers curled until they touch (as a resting hand's); her elbow at
    the turn that leaves the least in him. Prints, per place, what is left in him, the forearm
    and upper arm apart from the hand, and the wrist's bend."""
    shape = lead.body.shape(lp)
    shoulder = foll.shoulder("left", fp)
    right = lead.chest(lp)[2]
    drop = math.radians(cfg["elbow_drop"])
    radius = FINGER_RADIUS[foll.role]

    def touches(head, tip, depth=0.0):
        return lead.body.gap(lp, tip, radius, shape)[0] < -depth

    for t in STEP10_LAID_TS:
        wrist, palm, fingers = her_hand_at(lead, lp, foll, line, t, shape, True)
        best = None
        for j in range(360 // MAP_PHI_STEP):
            posed = dict(fp)
            elbow = her_elbow(foll, fp, wrist, right, drop, math.radians(j * MAP_PHI_STEP))
            foll.pose_arm("left", posed, ff, wrist, elbow)
            foll.pose_hand("left", posed, palm, fingers, FINGER_MOST, None, touches)
            limb = foll.limb("left", posed)
            gaps = lead.body.gaps(lp, measured(foll.role, limb), shape)
            pairs = list(zip(gaps, limb, strict=True))
            arm = min(
                (g, f"{part} in {what}") for (g, what), (_, _, part) in pairs if part in ARM_PARTS
            )
            hand = min(
                (g, f"{part} in {what}")
                for (g, what), (_, _, part) in pairs
                if part not in ARM_PARTS
            )
            worst = max(-arm[0], -hand[0])
            if best is None or worst < best[0]:
                fore = posed["hand_l"].translation - posed["lowerarm_l"].translation
                along = posed["middle_01_l"].translation - posed["hand_l"].translation
                bend = math.degrees(fore.angle(along, 0.0))
                best = (worst, j * MAP_PHI_STEP, arm, hand, elbow.z - shoulder.z, bend)
        _, phi, arm, hand, up, bend = best
        print(
            f"NOTE step 10 laid (fable-2013-23) t {t:.2f}: forearm and upper arm "
            f"{max(-arm[0], 0) * 100:.1f} cm in him ({arm[1]}), the hand "
            f"{max(-hand[0], 0) * 100:.1f} ({hand[1]}); elbow phi {phi}, "
            f"{up * 100:+.1f} cm over her shoulder; the wrist bent {bend:.0f} deg"
        )


def her_map(
    lead: Dancer,
    lp: dict,
    foll: Dancer,
    fp: dict,
    ff,
    line: list[Vector],
    cfg: dict,
    to_spine: bool = False,
) -> list[list[tuple[float, str, bool, float]]]:
    """17.8's map at one pose, his arm as solved: for each place of her track and each turn of
    her elbow, (depth of her limb in him, m; what of it and in what; her arm under his; her
    reach as a share of her arm)."""
    shoulder = foll.shoulder("left", fp)
    arm = sum(foll.lengths["arm_l"])
    right = lead.chest(lp)[2]
    drop = math.radians(cfg["elbow_drop"])
    shape = lead.body.shape(lp)
    names = ARM_PARTS + ("wrist",) + tuple(f"{f} knuckle" for f in FINGERS)
    rows = []
    MAP_ELBOW.clear()
    MAP_PALM.clear()
    for i in range(MAP_TS):
        wrist, palm, fingers = her_hand_at(lead, lp, foll, line, i / (MAP_TS - 1), shape, to_spine)
        MAP_PALM.append(wrist + fingers * PALM_FROM_WRIST)
        MAP_ELBOW.append([])
        row = []
        for j in range(360 // MAP_PHI_STEP):
            posed = dict(fp)
            elbow = her_elbow(foll, fp, wrist, right, drop, math.radians(j * MAP_PHI_STEP))
            MAP_ELBOW[-1].append(elbow.z - shoulder.z)
            foll.pose_arm("left", posed, ff, wrist, elbow)
            gaps = lead.body.gaps(lp, limb_spheres(foll, "left", posed, palm, fingers), shape)
            m = min(range(len(gaps)), key=lambda i, gaps=gaps: gaps[i][0])
            reach = (foll.carried("hand_l", posed).translation - shoulder).length / arm
            row.append(
                (
                    -gaps[m][0],
                    f"{names[m]} in {gaps[m][1]}",
                    arm_under(foll, posed, lead, lp),
                    reach,
                )
            )
        rows.append(row)
    return rows


def map_home(rows: list, s_wish: float) -> tuple[int, int] | None:
    """17.8: the clear cell, its eight neighbours clear as well, nearest the wish; None if there
    is none. Clear: no deeper than CLEAR_FAIL_DEPTH, her arm not under his. 20.13 item 23: her
    elbow first, a step of phi weighing MAP_T_COST of a place of t (17.8 had the reverse, and
    home turned her elbow a quarter turn up to keep the hand's wished place)."""
    nt, nphi = len(rows), len(rows[0])

    def clear(i: int, j: int) -> bool:
        if not 0 <= i < nt:
            return False
        depth, _, under, _ = rows[i][j % nphi]
        return depth <= CLEAR_FAIL_DEPTH and not under

    best, home = math.inf, None
    for i in range(nt):
        for j in range(nphi):
            if not all(clear(i + a, j + b) for a in (-1, 0, 1) for b in (-1, 0, 1)):
                continue
            cost = abs(i - s_wish * (nt - 1)) + MAP_T_COST * min(j, nphi - j)
            if cost < best:
                best, home = cost, (i, j)
    return home


def print_map(
    rows: list, s_wish: float, home: tuple[int, int] | None, where, show: bool = True
) -> None:
    """The map, a row per place of the track: '.' clear, 'u' her arm under his, else cm in;
    into the maps file, and printed when ``show``."""
    map_line(
        "her map (17.8): rows t 0 (back end) to 1 (arm end), columns phi 0 to "
        f"{360 - MAP_PHI_STEP} by {MAP_PHI_STEP} deg; '.' clear, 'u' under his arm, else cm "
        f"in; the wish t {s_wish:.2f} phi 0",
        show,
    )
    for i, row in enumerate(rows):
        cells = []
        for j, (depth, _, under, _) in enumerate(row):
            mark = (
                "u"
                if under
                else "."
                if depth <= CLEAR_FAIL_DEPTH
                else f"{min(depth * 100, 99):.0f}"
            )
            if home == (i, j):
                mark = "H"
            cells.append(f"{mark:>3}")
        t = i / (len(rows) - 1)
        deepest = max(row, key=lambda c: c[0])
        map_line(
            f"her map t {t:.2f} {where(t)} reach {row[0][3]:.2f}:"
            + "".join(cells)
            + f"  | deepest {deepest[1]}",
            show,
        )


def arm_under(foll: Dancer, fp: dict, lead: Dancer, lp: dict) -> bool:
    """Her left arm under his right where they cross, seen from above (17.3, the layering)."""
    hers = [fp[f"{b}_l"].translation for b in ("upperarm", "lowerarm")]
    hers.append(foll.carried("hand_l", fp).translation)
    his = [lp[f"{b}_r"].translation for b in ("upperarm", "lowerarm")]
    his.append(lead.carried("hand_r", lp).translation)
    her_r = sum(foll.arm_radii["l"]["upper"] + foll.arm_radii["l"]["fore"]) / 8
    his_r = sum(lead.arm_radii["r"]["upper"] + lead.arm_radii["r"]["fore"]) / 8
    dz = arm_layer(hers, her_r, his, his_r)
    return dz is not None and dz < 0


def limb_spheres(me: Dancer, side: str, posed: dict, palm: Vector, fingers: Vector) -> list:
    """An arm's eight points (radii widened by SKIN_GAP) and its palm, wrist and knuckles, as
    the hand would lie on the arm as posed: the table's measure (the fingers close until they
    touch, so they are left to the final pose)."""
    s = ARMS[side]
    wrist = me.carried(f"hand_{s}", posed).translation
    out = [(p, r, part) for (p, r), part in zip(me.arm_points(s, posed), ARM_PARTS, strict=True)]
    out += [(p, PALM_RADIUS, "palm") for p in palm_points(me, side, wrist, palm, fingers)]
    return measured(me.role, out)


def measured(role: str, spheres: list[tuple[Vector, float, str]]) -> list:
    """A limb's spheres as Body.gaps takes them: the arm's points keep SKIN_GAP off the partner
    except where 17.7 lets them lie on it; the hand may touch anything it rests on."""
    lie, on = ARM_CONTACT[role]
    return [
        (p, r, SKIN_GAP, on if part in lie else ()) if part in ARM_PARTS else (p, r, 0.0, ())
        for p, r, part in spheres
    ]


def arm_table(
    who: str,
    dancers: dict,
    mine: dict,
    fwd: Vector,
    theirs: dict,
    per_t: list,
    hers=None,
    steep: list | None = None,
    why: list | None = None,
    turns: list | None = None,
    bare: bool = False,
):
    """For one sample and one arm, every (t, phi) of the table: (depth of the limb in the
    partner, m; her arm under his). ``hers`` (his table, 17.10): her hand's (palm, fingers) with
    her arm posed at home in ``theirs``: a cell is clear only if her arm is clear of his there
    too, and over it. ``steep`` (17.16): the table's degrees of forearm over WRIST_FLAT, a row
    per t, are appended to it (0 for a hand the rule does not govern). ``turns`` (20.13 item 23,
    step 8): whether 17.16's rule turns the wrist in each cell, a row per t, appended to it.
    ``bare`` (step 8): the partner's resting arm (her left) left out of the table."""
    role, side = RESTING[who]
    me = dancers[role]
    other = dancers["follower" if role == "leader" else "leader"]
    shape = other.body.shape(theirs)
    if bare:
        rest_side = RESTING["her" if who == "his" else "his"][1]
        shape = (shape[0], [c for c in shape[1] if not c[3].startswith(f"{rest_side} ")])
    at = 0 if role == "leader" else 2  # the wrists' place in embrace()'s answer
    shoulder = me.shoulder(side, mine)
    rows = []
    steeps = []
    whys = []  # 20.13 item 23 (Fable's rows): per cell, what in the partner makes it deep
    flips = []  # step 8: per cell, whether the wrist is turned (17.16)
    HOME_CELL.clear()
    for wish in per_t:
        targets, elbows = wish[at], wish[at + 1]
        target, (palm, fingers, _) = targets[side], targets["hold"][side]
        row = []
        steeps.append([])
        whys.append([])
        flips.append([])
        for phi in CLEAR_PHIS:
            posed = dict(mine)
            me.pose_arm(side, posed, fwd, target, swing(elbows[side], shoulder, target, phi))
            hand, over, flip = fingers, 0.0, False
            if HAND_FROM_ARM[who]:  # 17.16: the knuckles where this cell's forearm lays them
                share = wish_share(fingers, palm)
                hand, flip, e = arm_hand(me, side, posed, palm, fingers, share)
                over = max(0.0, math.degrees(e - WRIST_FLAT))
            steeps[-1].append(over)
            flips[-1].append(flip)
            spheres = limb_spheres(me, side, posed, palm, hand)
            gaps = other.body.gaps(theirs, spheres, shape)
            m = min(range(len(gaps)), key=lambda i, gaps=gaps: gaps[i][0])
            # Within the acceptance limit counts as clear: an embracing forearm lies on the
            # partner (17.6, ARM_INTO at most 0.5 cm).
            depth = max(0.0, -gaps[m][0] - CLEAR_FAIL_DEPTH)
            if depth > 0:
                part = (ARM_PARTS + ("wrist",) + tuple(f"{f} knuckle" for f in FINGERS))[m]
                TABLE_PARTS[who][f"{part} in {gaps[m][1]}"] += 1
            part_ = (ARM_PARTS + ("wrist",) + tuple(f"{f} knuckle" for f in FINGERS))[m]
            said = f"his {part_} {depth * 100:.1f} in {gaps[m][1]}" if depth > 0 else "his clear"
            if hers is not None:  # 17.10: her arm at home in every cell of his
                her_gaps = me.body.gaps(posed, limb_spheres(other, "left", theirs, *hers))
                hers_in = -min(g for g, _ in her_gaps) - CLEAR_FAIL_DEPTH
                depth = max(depth, hers_in)
                under = arm_under(other, theirs, me, posed)
                said += f", her arm at home {max(hers_in, 0.0) * 100:.1f} in him" + (
                    ", under his" if under else ""
                )
            else:
                under = role == "follower" and arm_under(me, posed, other, theirs)
            whys[-1].append(said)
            row.append((depth, under))
            if wish is per_t[CLEAR_TS.index(0.0)] and phi == 0.0:
                part = (ARM_PARTS + ("wrist",) + tuple(f"{f} knuckle" for f in FINGERS))[m]
                HOME_CELL.update(depth=-gaps[m][0], part=f"{part} in {gaps[m][1]}")
        rows.append(row)
    if steep is not None:
        steep.append(steeps)
    if why is not None:
        why.append(whys)
    if turns is not None:
        turns.append(flips)
    return rows


def clear_path(
    tables: list,
    wish: list[float],
    phis: tuple = CLEAR_PHIS,
    steep: list | None = None,
    ts: tuple = CLEAR_TS,
    up_cost: float = 1.0,
    high: list | None = None,
    hold: list | None = None,
    rises: list | None = None,
    shut: list | None = None,
    out: list | None = None,
    phi_wish: list[int] | None = None,
) -> list[tuple[int, int]]:
    """The path through a clip's table, a cell (t, phi) per table sample, by dynamic
    programming (17.3): least total of the distance from the wish plus the change from the
    sample before, at most one cell of t and two of phi a step; a cell not clear costs its
    depth, or the layering broken, so much that it is entered only when nothing clear can be
    reached in time. ``steep`` (17.16): per table sample and cell, the degrees the forearm is
    over WRIST_FLAT, each costing CLEAR_STEEP_COST. ``ts`` (17.17): the rows searched, the
    first of the table's (his: HIS_TS); a cell's t is ``ts[i]``. A cell of t costs CLEAR_T_COST
    of phi: the elbow turns before the hand moves. ``up_cost`` (20.13 item 23, hers): a cell of
    phi above the wish (her elbow turned up) costs that many, so that her hand moves along its
    track before her elbow turns up; turned down it costs as before. ``high`` (item 23): per
    table sample and cell, her elbow high, costing HER_MARK_COST. ``hold``
    (item 23, step 6): per table sample, True where the path keeps to the row of t 0 (her kept
    place) and only phi answers: another row costs HER_HOLD_COST. ``rises`` (step 7, ruling 2):
    per table sample and cell, her elbow over her shoulder joint (m); a cell over HER_LAST_HIGH
    is out (HER_OUT_COST). ``shut`` (step 7b, ruling 3): per table sample, True where no cell
    of the table is clear; there a cell costs its depth plus HER_HIGH_COST a cm of elbow over
    HER_PATH_HIGH. ``out`` (step 8): per table sample, None or per row and cell True where the
    cell is out (HER_OUT_COST). ``phi_wish`` (step 8): per table sample, the column of phi
    taken as wished in place of the middle one."""
    nt, nphi = len(ts), len(phis)
    dt = ts[1] - ts[0]

    def cell(m: int, i: int, j: int) -> float:
        depth, under = tables[m][i][j]
        mid = phi_wish[m] if phi_wish is not None else len(phis) // 2
        inside = depth * 100 + (CLEAR_UNDER_CM if under else 0.0)
        rise = rises[m][i][j] if rises is not None else 0.0
        if shut is not None and shut[m]:
            inside += HER_HIGH_COST * max(rise - HER_PATH_HIGH, 0.0) * 100
        return (
            CLEAR_T_COST * abs(ts[i] - wish[m]) / dt
            + (up_cost if j > mid else 1.0) * abs(j - mid)
            + (CLEAR_INSIDE_COST * inside)
            + (CLEAR_STEEP_COST * steep[m][i][j] if steep is not None else 0.0)
            + (HER_MARK_COST if high is not None and high[m][i][j] else 0.0)
            + (HER_HOLD_COST if hold is not None and hold[m] and abs(ts[i]) > 1e-9 else 0.0)
            + (HER_OUT_COST if rise > HER_LAST_HIGH + 1e-9 else 0.0)
            + (HER_OUT_COST if out is not None and out[m] is not None and out[m][i][j] else 0.0)
        )

    cost = [[cell(0, i, j) for j in range(nphi)] for i in range(nt)]
    back = []
    for m in range(1, len(tables)):
        new = [[0.0] * nphi for _ in range(nt)]
        ptr = [[(0, 0)] * nphi for _ in range(nt)]
        for i in range(nt):
            for j in range(nphi):
                best, arg = math.inf, (i, j)
                for i0 in range(max(0, i - 1), min(nt, i + 2)):
                    for j0 in range(max(0, j - 2), min(nphi, j + 3)):
                        c = cost[i0][j0] + CLEAR_T_COST * abs(i - i0) + abs(j - j0)
                        if c < best:
                            best, arg = c, (i0, j0)
                new[i][j] = best + cell(m, i, j)
                ptr[i][j] = arg
        cost = new
        back.append(ptr)
    i, j = min(((i, j) for i in range(nt) for j in range(nphi)), key=lambda c: cost[c[0]][c[1]])
    path = [(i, j)]
    for ptr in reversed(back):
        i, j = ptr[i][j]
        path.append((i, j))
    return path[::-1]


def high_marks(rises: list, lines: list[float]) -> list:
    """SOLVER 20.13, item 23: per table sample, row and cell, her elbow's rise over her shoulder
    joint above that sample's line (HER_PATH_HIGH, or HER_LAST_HIGH at step 6's last resort)."""
    return [[[r > lines[m] for r in row] for row in rs] for m, rs in enumerate(rises)]


def clear_low(row: list, marks: list) -> bool:
    """A row of her table with a clear cell (not inside him, her arm not under his) whose elbow
    is not high."""
    return any(d <= 0.0 and not u and not h for (d, u), h in zip(row, marks, strict=True))


def pivot_need(
    tables: list, marks: list, bases: list[float], ts: tuple = CLEAR_TS
) -> list[float | None]:
    """SOLVER 20.13, item 23, step 6: per table sample, the place on her track nearest his back,
    no nearer than the table's own (t 0), whose row has a clear low cell; None where none has."""
    out: list[float | None] = []
    for rows, mk, base in zip(tables, marks, bases, strict=True):
        place = None
        for t, row, row_marks in zip(ts, rows, mk, strict=True):
            if t >= 0 and clear_low(row, row_marks):
                place = base + t * (1.0 - base)
                break
        out.append(place)
    return out


def place_failures(
    tables: list, marks: list, lo: int, hi: int, ts: tuple = CLEAR_TS
) -> list[tuple[float, int]]:
    """Step 6, when one place does not do it: for each row of t from 0 out to the arm end, the
    count of table samples ``lo`` to ``hi`` without a clear low cell in that row."""
    return [
        (t, sum(1 for m in range(lo, hi + 1) if not clear_low(tables[m][i], marks[m][i])))
        for i, t in enumerate(ts)
        if t >= 0
    ]


def held_changes(path: list[tuple[int, int]], lo: int, hi: int) -> int:
    """Step 6: how often the path's row of t changes within table samples ``lo`` to ``hi``."""
    rows = [i for i, _ in path[lo : hi + 1]]
    return sum(1 for a, b in zip(rows[:-1], rows[1:], strict=True) if a != b)


def her_high_note(tables: list, highs: list, path: list, ks: list[int], spc: float) -> str:
    """SOLVER 20.13, item 23: the table samples where her path takes a cell with her elbow over
    HER_ELBOW_HIGH, and whether a clear cell without that was in the table there."""
    taken = [m for m, (i, j) in enumerate(path) if highs[m][i][j]]
    if not taken:
        return (
            f"NOTE her elbow on her path (20.13, item 23): no more than its line "
            f"({HER_PATH_HIGH * 100:.0f} cm above her shoulder joint) in any of {len(path)} "
            f"table samples"
        )
    other = [
        m
        for m in taken
        if any(
            d <= 0.0 and not u and not h
            for row, tall in zip(tables[m], highs[m], strict=True)
            for (d, u), h in zip(row, tall, strict=True)
        )
    ]
    spans = ", ".join(
        f"{U0[0] + ks[a] / spc:.2f}" + ("" if a == b else f" to {U0[0] + ks[b] / spc:.2f}")
        for a, b in index_runs(taken)
    )
    return (
        f"NOTE her elbow on her path (20.13, item 23): over its line ({HER_PATH_HIGH * 100:.0f} "
        f"cm above her shoulder joint) in {len(taken)} of {len(path)} table samples ({spans}); "
        f"a clear cell without that in the table at {len(other)} of them"
    )


def index_runs(ms: list[int]) -> list[tuple[int, int]]:
    """Sorted indices as runs of consecutive ones: (first, last) each."""
    runs: list[tuple[int, int]] = []
    for m in ms:
        if runs and runs[-1][1] == m - 1:
            runs[-1] = (runs[-1][0], m)
        else:
            runs.append((m, m))
    return runs


def no_clear_spans(
    tables: list,
    path: list[tuple[int, int]],
    wish: list[float],
    ks: list[int],
    ts: tuple,
    mid: int,
    pad: int,
) -> list[tuple[int, int, int, int, float, float]]:
    """SOLVER 20.11, item 19: the stretches of a clip where no cell of a resting hand's table
    (its first ``len(ts)`` rows) is clear, each (first and last sample of it, the samples its
    movement is explained over, the best cell's depth past the limit at its least and most, m;
    inf where every cell is under). The explained stretch is the path's excursion off the cell
    nearest its wish that holds the span, widened by ``pad`` samples either side (the path's
    resampling and easing)."""

    def clear(row) -> bool:
        return any(d <= 0.0 and not u for d, u in row)

    def best(m: int) -> float:
        return min((d for row in tables[m][: len(ts)] for d, u in row if not u), default=math.inf)

    def off(m: int) -> bool:
        i, j = path[m]
        home = min(range(len(ts)), key=lambda r: abs(ts[r] - wish[m]))
        return i != home or j != mid

    shut = [not any(clear(row) for row in t[: len(ts)]) for t in tables]
    spans = []
    m = 0
    while m < len(tables):
        if not shut[m]:
            m += 1
            continue
        m1 = m
        while m1 + 1 < len(tables) and shut[m1 + 1]:
            m1 += 1
        a, b = m, m1
        while a > 0 and off(a - 1):
            a -= 1
        while b + 1 < len(tables) and off(b + 1):
            b += 1
        depths = [best(i) for i in range(m, m1 + 1)]
        spans.append(
            (ks[m], ks[m1], max(ks[a] - pad, 0), min(ks[b] + pad, ks[-1]), min(depths), max(depths))
        )
        m = m1 + 1
    return spans


def explain_spans(path: list[tuple[float, Vector]], spans: list[tuple[float, float]]) -> list:
    """SOLVER 20.11, item 19: a hand's path (count, place) with its movement inside each span
    (counts, from and to) taken as explained: there it goes straight from the place before the
    span to the place after it."""
    out = list(path)
    for a, b in spans:
        inside = [i for i, (c, _) in enumerate(out) if a - 1e-9 <= c <= b + 1e-9]
        before = out[inside[0] - 1] if inside[0] > 0 else None
        after = out[inside[-1] + 1] if inside[-1] + 1 < len(out) else None
        if before is None and after is None:
            continue
        (c0, p0) = before if before is not None else after
        (c1, p1) = after if after is not None else before
        for i in inside:  # at a clip's end, held at the place on the other side
            c = out[i][0]
            out[i] = (c, p0 + (p1 - p0) * ((c - c0) / (c1 - c0) if c1 > c0 else 0.0))
    return out


def resample(ks: list[int], values: list[float], n: int) -> list[float]:
    """Values at the samples ``ks``, to every sample, linearly."""
    out = []
    for k in range(n):
        m = max(0, min(len(ks) - 2, next((i for i in range(len(ks)) if ks[i] > k), len(ks)) - 1))
        a, b = ks[m], ks[min(m + 1, len(ks) - 1)]
        u = 0.0 if b == a else min(max((k - a) / (b - a), 0.0), 1.0)
        out.append(values[m] + (values[min(m + 1, len(ks) - 1)] - values[m]) * u)
    return out


def running_mean(values: list[float], w: int) -> list[float]:
    n = len(values)
    return [
        sum(values[max(0, i - w) : i + w + 1]) / len(values[max(0, i - w) : i + w + 1])
        for i in range(n)
    ]


def his_t(gives: list, k: int) -> float:
    """His wished place on his track at sample ``k``: the give of 13.2 about his home (17.10),
    held within the back end and HIS_T_MOST (17.17)."""
    return min(max(gives[k]["his"] - gives[0]["his"] + HIS_HOME["t"], -1.0), HIS_T_MOST)


def clear_paths(
    lead: Dancer,
    foll: Dancer,
    n: int,
    spc: float,
    gives: list,
    her_left,
    give_cfg,
    her_cfg: dict,
    trace: bool = False,
    opening: list[float] | None = None,
    mean: list[float] | None = None,
) -> tuple[dict[str, tuple[list[float], list[float]]], dict]:
    """SOLVER 17.3: each resting arm's place on its track (t) and its elbow's swing (phi) per
    sample. His arm first against her body with her left arm at its home (17.8, found here on
    the map at the first sample), then hers about that home against his body with his arm as
    solved (17.9). ``opening`` (20.13, items 4 and 7): per sample, `open` and `hips_out` in
    force where her hand keeps one place (poses.json's ``keep_place``: the stretches opened in a
    figure of ``embrace.keep_place``); there her place on her track is one value a stretch
    (kept_places). ``mean`` (item 10): per sample, the same over the stretches kept at the
    mean alone (``embrace.keep_place_mean``), where item 5's need is not asked."""
    dancers = {"leader": lead, "follower": foll}
    ks = list(range(0, n, CLEAR_EVERY))
    if ks[-1] != n - 1:
        ks.append(n - 1)
    dummy = {"leader": 0.0, "follower": 0.0}
    cache = []
    for k in ks:
        lp, lf = lead.pose_body(k)
        fp, ff = foll.pose_body(k)
        look_past(lead, lp, foll, fp)
        joined = Vector(lead.data["hands"]["left"][k])

        def wish_at(give: dict, tracks=None, lp=lp, fp=fp, joined=joined) -> tuple:
            return embrace(
                lead,
                lp,
                foll,
                fp,
                dict(dummy),
                joined,
                None,
                her_left,
                give,
                tracks,
                give_cfg,
                clear=True,
                hand_up=HIS_HOME.get("up"),
            )

        if not HER_HOME:  # the maps, at the square pose that starts every clip
            tracks0: dict = {}
            wish0 = wish_at({"his": gives[k]["his"], "her": 0.0}, tracks0)
            mine = dict(lp)
            lead.pose_arm("right", mine, lf, wish0[0]["right"], wish0[1]["right"])
            find_her_home(lead, mine, foll, fp, ff, her_line(tracks0), her_cfg, trace)

            def wish_his(t, up, tracks=None, lp=lp, fp=fp, joined=joined):
                return embrace(
                    lead,
                    lp,
                    foll,
                    fp,
                    dict(dummy),
                    joined,
                    None,
                    her_left,
                    {"his": t, "her": 0.0},
                    tracks,
                    give_cfg,
                    clear=True,
                    hand_up=up,
                )

            find_his_home(lead, lp, lf, foll, fp, ff, wish_his, her_cfg, gives[k]["his"], trace)
        shoulder = lead.shoulder("right", lp)

        def at_home(answer: tuple, shoulder=shoulder) -> tuple:
            """embrace()'s answer with his elbow at his home's turn (17.10)."""
            answer[1]["right"] = swing(
                answer[1]["right"], shoulder, answer[0]["right"], HIS_HOME["phi"]
            )
            return answer

        per_t = [at_home(wish_at({"his": t, "her": 0.0})) for t in HIS_TS]
        tracks: dict = {}
        wish = at_home(wish_at({"his": his_t(gives, k), "her": 0.0}, tracks))
        line = her_line(tracks)
        cache.append((lp, lf, fp, ff, wish, per_t, line))
    wished = {"his": [his_t(gives, k) for k in ks], "her": [0.0] * len(ks)}
    # 20.11, item 11: her give. Her home's place on her track as one smooth function of how far
    # her shoulder joint is from his: the reach rule's place (her_base) over the clip, fitted on
    # that distance (give_line), eased over HER_EASE; the same in his table, hers and her hand.
    dists = [
        (foll.shoulder("left", fp) - lead.shoulder("right", lp)).length for lp, _, fp, *_ in cache
    ]
    bases = [her_base(foll, fp, line, her_cfg) for _, _, fp, _, _, _, line in cache]
    a, b = give_line(dists, bases)
    places = [min(max(a + b * d, 0.0), 1.0) for d in dists]
    on = [bool(opening) and opening[k] > 0.0 for k in ks]
    if any(on):
        # 20.13, item 4: while the embrace is open her hand keeps one place, the mean of the
        # reach rule's over the stretch; HER_EASE joins it to the line on either side.
        # Item 5: no nearer his shoulder than her arm fits at every sample of the stretch.
        fit = give_cfg["reach"]["hi"]
        at_mean = [bool(mean) and mean[k] > 0.0 for k in ks]  # item 10
        needs = [
            her_wish_place(foll, fp, line, fit) if o and not m else 0.0
            for o, m, (_, _, fp, *_, line) in zip(on, at_mean, cache, strict=True)
        ]
        places = kept_places(places, bases, on, needs)
        print(
            "NOTE her place kept while the embrace is open (20.13, items 4, 5 and 10): "
            + "; ".join(
                f"{U0[0] + ks[lo] / spc:.2f} to {U0[0] + ks[hi] / spc:.2f} at {places[lo]:.3f} "
                f"(the reach rule's {min(bases[lo : hi + 1]):.3f} to "
                f"{max(bases[lo : hi + 1]):.3f}, mean "
                f"{sum(bases[lo : hi + 1]) / (hi - lo + 1):.3f}; "
                + (
                    "the mean alone, item 10)"
                    if at_mean[lo]
                    else f"her arm at most {fit:.2f} of its length from "
                    f"{max(needs[lo : hi + 1]):.3f})"
                )
                for lo, hi in true_runs(on)
            )
        )
    off = [abs(p - s) for p, s in zip(places, bases, strict=True)]
    print(
        f"NOTE her give (20.11, item 11): her place on her track {a:.3f} + {b:.3f} x the "
        f"shoulders' distance ({min(dists) * 100:.1f} to {max(dists) * 100:.1f} cm), places "
        f"{min(places):.3f} to {max(places):.3f}; the reach rule's own place off it by up to "
        f"{max(off):.3f}, {sum(off) / len(off):.3f} in the mean"
    )
    runs = true_runs(on)
    if runs:
        # 20.13 item 23, step 6: never nearer his back than home, in the open stretch and on
        # either side of it: nearer his neck step 9's lie finds no flat place and her hand turns
        # on its edge (back_ochos, from count 8.5 to the end).
        below = sum(x < HER_HOME["t"] for x in places)
        places = [max(x, HER_HOME["t"]) for x in places]
        print(f"NOTE her place never under home {HER_HOME['t']:.3f}: raised in {below} samples")
    home_row = CLEAR_TS.index(0.0)
    lines_ = [HER_PATH_HIGH] * len(ks)
    for pass_ in range(2):
        early = early_kept(places, ks, runs, spc, HER_EARLY)  # step 7e
        HER_BASE[:] = eased(resample(ks, early, n), spc, HER_EASE if not runs else HER_KEPT_EASE)
        paths: dict[str, list[tuple[int, int]]] = {}
        tables = []
        steep: list = []  # 17.16: his forearm's degrees over WRIST_FLAT, cell by cell
        HIS_TABLE_WHY.clear()
        for m, (lp, lf, fp, ff, wish, per_t, line) in enumerate(cache):
            theirs = dict(fp)
            mine = dict(lp)  # her hand is laid on him with his arm at its wish
            lead.pose_arm("right", mine, lf, wish[0]["right"], wish[1]["right"])
            wrist, elbow, palm, fingers = her_pose(
                lead, mine, foll, fp, line, her_cfg, 0.0, lead.body.shape(mine), HER_BASE[ks[m]]
            )
            foll.pose_arm("left", theirs, ff, wrist, elbow)
            # 20.13 item 23, step 7 (ruling 3, "his arm does not answer her arm"): his table
            # reads her body, not her arm at home (17.10); her table is laid against his arm.
            hers_ = (palm, fingers) if HIS_TABLE_READS_HER_ARM else None
            tables.append(
                arm_table("his", dancers, lp, lf, theirs, per_t, hers_, steep, HIS_TABLE_WHY)
            )
            if len(tables) % 15 == 1:
                print(
                    f"NOTE clear table his, sample {ks[len(tables) - 1]}: home "
                    f"{HOME_CELL['depth'] * 100:.1f} cm in ({HOME_CELL['part']})"
                )
        if trace:  # his table at the square pose, as her map: '.' clear, else cm beyond the limit
            print(
                "NOTE his table at the square pose: rows t -1 (her back, toward her spine's far "
                f"side) to {HIS_T_MOST:+.1f} (17.17), columns phi -60 to 60 by 10 deg"
            )
            for t, row in zip(HIS_TS, tables[0], strict=True):
                print(
                    f"NOTE his table t {t:+.1f}:"
                    + "".join(f"{'.' if d <= 0 else f'{min(d * 100, 99):.0f}':>3}" for d, _ in row)
                )
        paths["his"] = clear_path(tables, wished["his"], steep=steep, ts=HIS_TS)
        over = [steep[m][i][j] for m, (i, j) in enumerate(paths["his"])]
        print(
            f"NOTE clear table, his (17.16): the path's forearm over "
            f"{math.degrees(WRIST_FLAT):.0f} deg of elevation in "
            f"{sum(1 for d in over if d > 0)} of {len(over)} table samples, by "
            f"up to {max(over, default=0.0):.0f} deg; at t 0 in "
            f"{sum(1 for row in steep for d in row[len(CLEAR_TS) // 2] if d > 0)} cells of "
            f"{len(steep) * len(CLEAR_PHIS)}"
        )
        stats = {"his": tables}
        tables = []
        highs: list = []  # 20.13, item 23: her elbow over HER_ELBOW_HIGH, per sample and cell
        posed_his = []
        for m, ((lp, lf, fp, ff, _, per_t, line), (i, j)) in enumerate(
            zip(cache, paths["his"], strict=True)
        ):
            theirs = dict(lp)
            target, elbow = per_t[i][0]["right"], per_t[i][1]["right"]
            shoulder = lead.shoulder("right", lp)
            lead.pose_arm(
                "right", theirs, lf, target, swing(elbow, shoulder, target, CLEAR_PHIS[j])
            )
            posed_his.append(theirs)
            highs.append([])
            tables.append(
                her_table(lead, theirs, foll, fp, ff, line, her_cfg, HER_BASE[ks[m]], highs[-1])
            )
            if len(tables) % 15 == 1:
                home = tables[-1][len(CLEAR_TS) // 2][len(HER_PHIS) // 2]
                print(
                    f"NOTE clear table her, sample {ks[len(tables) - 1]}: home "
                    f"{home[0] * 100:.1f} cm in beyond the limit, under {home[1]}"
                )
        if not runs or pass_ == 1:
            break
        # 20.13, item 23, step 6: the kept place is the one the pivots need, the place furthest
        # down his arm that any sample of the stretch needs for a clear cell with her elbow low,
        # where every sample has one there; where no single place does it, the place with the
        # fewest samples without one (nearest his back of equals), the count of each printed;
        # at those samples alone her elbow's line is HER_LAST_HIGH (below).
        marks = high_marks(highs, lines_)
        need = pivot_need(tables, marks, [HER_BASE[k] for k in ks])
        moved = False
        for lo, hi in runs:
            kept = places[lo]
            span = f"{U0[0] + ks[lo] / spc:.2f} to {U0[0] + ks[hi] / spc:.2f}"
            want = max((x for x in need[lo : hi + 1] if x is not None), default=kept)
            fails = place_failures(tables, marks, lo, hi)
            at = {round(kept + ft * (1.0 - kept), 4): c for ft, c in fails}
            whole = at.get(round(want, 4), 1) == 0
            best_t, best = min(fails, key=lambda f: (f[1], f[0]))
            place = want if whole else kept + best_t * (1.0 - kept)
            print(
                f"NOTE her place at the pivots (20.13, item 23, step 6): {span}, kept at "
                f"{place:.3f} (was {kept:.3f}); the furthest any sample needs for a clear low "
                f"cell {want:.3f}"
                + (
                    ", clear and low there at every sample"
                    if whole
                    else "; no single place clear and low at every sample, samples without a "
                    "clear low cell by place: "
                    + ", ".join(f"{kept + ft * (1.0 - kept):.3f} {c}" for ft, c in fails)
                    + f"; the best kept ({best})"
                )
            )
            if place > kept + 1e-4:
                places[lo : hi + 1] = [min(place, 1.0)] * (hi - lo + 1)
                moved = True
        if not moved:
            break
    HER_KEPT[:] = [(U0[0] + ks[lo] / spc, U0[0] + ks[hi] / spc, places[lo]) for lo, hi in runs]
    # 20.11, item 14 (ruled): her hand's place is her give's line held no nearer his back than
    # the least place her clear table allows, that floor eased over HER_EASE (raised ahead of a
    # close pivot and let down after it); her table again where that moved her place.
    # The floor is eased as its rise over the line, so that the place leaves the line ahead of a
    # close pivot and comes back to it after, never under the floor.
    given = list(HER_BASE)
    floors = [floor_place(rows, given[ks[m]]) for m, rows in enumerate(tables)]
    # 20.13 item 23, step 6: in an open stretch the kept place is held; the floor stays out.
    held = {m for lo, hi in runs for m in range(lo, hi + 1)}
    rise = [0.0 if m in held else max(f - given[ks[m]], 0.0) for m, f in enumerate(floors)]
    floor = eased_floor(resample(ks, rise, n), spc, HER_EASE)
    HER_BASE[:] = [min(b + f, 1.0) for b, f in zip(given, floor, strict=True)]
    raised = [HER_BASE[k] - given[k] for k in range(n)]
    again = 0
    for m, (_, _, fp, ff, _, _, line) in enumerate(cache):
        if raised[ks[m]] > 1e-4:
            tables[m] = her_table(
                lead, posed_his[m], foll, fp, ff, line, her_cfg, HER_BASE[ks[m]], highs[m]
            )
            again += 1
    # 20.13, item 23: her hand moves along her track before her elbow turns, and her elbow
    # rises over HER_ELBOW_HIGH only where nothing clear without that is at hand.
    hold = [False] * len(ks)
    rested: list[int] = []  # step 7: table samples laid again with her arm resting on his
    lifted_spans: list[tuple[int, int]] = []  # step 7a: the raised line's spans
    if runs:
        marks = high_marks(highs, lines_)
        last_ = [False] * len(ks)
        for lo, hi in runs:
            for m in range(lo, hi + 1):
                if not clear_low(tables[m][home_row], marks[m][home_row]):
                    last_[m] = True
        # Step 7a: the raised line an envelope, up and down over HER_RAISE_EASE.
        lines_, lifted_spans = raised_lines(last_, ks, spc, HER_PATH_HIGH, HER_LAST_HIGH)
        marks = high_marks(highs, lines_)
        # Step 7c (ruling 2): where the kept place has no clear cell with her elbow at
        # HER_LAST_HIGH or under, her arm may rest on his arm up to HER_REST, there only.
        tops = high_marks(highs, [HER_LAST_HIGH] * len(ks))
        short_ = [
            m
            for lo, hi in runs
            for m in range(lo, hi + 1)
            if not clear_low(tables[m][home_row], tops[m][home_row])
        ]
        for m in short_:
            lp, lf, fp, ff, *_, line = cache[m]
            tables[m] = her_table(
                lead, posed_his[m], foll, fp, ff, line, her_cfg, HER_BASE[ks[m]], highs[m], HER_REST
            )
            rested.append(m)
        if short_:
            tops = high_marks(highs, [HER_LAST_HIGH] * len(ks))
            still = [m for m in short_ if not clear_low(tables[m][home_row], tops[m][home_row])]
            print(
                f"NOTE her arm on his at the kept place (20.13, item 23, step 7c, ruling 2): "
                f"{len(short_)} table samples without a clear cell with her elbow at "
                f"{HER_LAST_HIGH * 100:.0f} cm or under ("
                + ", ".join(f"{U0[0] + ks[m] / spc:.2f}" for m in short_)
                + f"); with her arm resting on his up to {HER_REST * 100:.1f} cm (point 1) "
                + (
                    "every one has one"
                    if not still
                    else f"{len(still)} still have none ("
                    + ", ".join(f"{U0[0] + ks[m] / spc:.2f}" for m in still)
                    + "): point 3, the elbow at 10 cm and the least deep cell, her wrist out"
                )
            )
        marks = high_marks(highs, lines_)
        loose = []  # no clear cell at the kept place at all: the path is not held there
        for lo, hi in runs:
            for m in range(lo, hi + 1):
                hold[m] = any(d <= 0.0 and not u for d, u in tables[m][home_row])
                if not hold[m]:
                    loose.append(m)
        last = [m for m, f in enumerate(last_) if f]
        if last:
            print(
                f"NOTE her elbow's line raised to {HER_LAST_HIGH * 100:.0f} cm (20.13, item 23, "
                f"step 6's last resort) at {len(last)} table samples: "
                + ", ".join(f"{U0[0] + ks[m] / spc:.2f}" for m in last)
                + f"; an envelope (step 7a) over {HER_RAISE_EASE:.1f} counts either side of "
                + ", ".join(
                    f"{U0[0] + a / spc:.2f} to {U0[0] + b / spc:.2f}" for a, b in lifted_spans
                )
            )
        if loose:
            print(
                f"NOTE her path not held at the kept place (20.13, item 23, step 6: no clear "
                f"cell there at all) at {len(loose)} table samples: "
                + ", ".join(f"{U0[0] + ks[m] / spc:.2f}" for m in loose)
            )
    # Step 7b (ruling 3): where no cell of her table is clear at any t or phi, her arm may rest
    # on his up to HER_REST, and the depth is weighed against her elbow's height.
    shut = [not any(d <= 0.0 and not u for row in t for d, u in row) for t in tables]
    for m, s in enumerate(shut):
        if s and m not in rested:
            lp, lf, fp, ff, *_, line = cache[m]
            tables[m] = her_table(
                lead, posed_his[m], foll, fp, ff, line, her_cfg, HER_BASE[ks[m]], highs[m], HER_REST
            )
            rested.append(m)
    marks = high_marks(highs, lines_)
    # Step 7b: where no cell is clear her hand keeps its place on the track (turns1's hand went
    # from t +0.77 to +0.11 in eight samples out of 7.60 to 7.80, her hand turning 105 degrees
    # in one sample); her elbow and wrist take the depth (17.9).
    hold = [h or s for h, s in zip(hold, shut, strict=True)]
    paths["her"] = clear_path(
        tables,
        wished["her"],
        HER_PHIS,
        up_cost=HER_UP_COST,
        high=marks,
        hold=hold,
        rises=highs,
        shut=shut,
    )
    print(her_high_note(tables, marks, paths["her"], ks, spc))
    # Steps 7a and 7b: where his arm does not answer hers, his laying is taken at one sample and
    # held: over each raised span (with her elbow at its highest there) and over each span with
    # no clear cell (at its first sample).
    taken = [highs[m][i][j] for m, (i, j) in enumerate(paths["her"])]
    ease = int(round(HER_RAISE_EASE * spc))
    spans_: list = []
    for a, b in lifted_spans:
        core = [m for m, k in enumerate(ks) if a <= k <= b]
        top = max(core, key=lambda m: taken[m])
        spans_.append((a, b, ks[top], ease, "7a, her elbow raised"))
    for a, b in index_runs([m for m, s in enumerate(shut) if s]):
        spans_.append((ks[a], ks[b], ks[a], ease, "7b, no clear cell"))
    HIS_HELD[:] = spans_ if HIS_HOLDS else []
    for a, b, kh, _, why in spans_:
        over = [m for m, k in enumerate(ks) if a <= k <= b and taken[m] > HER_ELBOW_HIGH]
        print(
            f"NOTE her span (20.13, item 23, step {why}): {U0[0] + a / spc:.2f} to "
            f"{U0[0] + b / spc:.2f}; "
            + (
                f"his path and lift taken at {U0[0] + kh / spc:.2f}, eased over "
                f"{HER_RAISE_EASE:.1f} counts, and his layings not reading her arm"
                if HIS_HOLDS
                else "his arm not held (HIS_HOLDS off)"
            )
            + f" (her elbow {taken[ks.index(kh)] * 100:+.1f} cm at {U0[0] + kh / spc:.2f}); "
            f"her elbow over {HER_ELBOW_HIGH * 100:.0f} cm at {len(over)} table samples of it, "
            f"at the most {max((taken[m] for m in over), default=0.0) * 100:.1f}"
        )
    if rested:
        print(
            f"NOTE her arm resting on his up to {HER_REST * 100:.1f} cm (20.13, item 23, step 7, "
            f"ruling 2 point 1 and ruling 3) at {len(rested)} table samples: "
            + ", ".join(f"{U0[0] + ks[m] / spc:.2f}" for m in sorted(rested))
        )
    for lo, hi in runs:
        print(
            f"NOTE her path in the open stretch {U0[0] + ks[lo] / spc:.2f} to "
            f"{U0[0] + ks[hi] / spc:.2f} (20.13, item 23, step 6): its row of t changes "
            f"{held_changes(paths['her'], lo, hi)} times"
        )
    if trace and "path" in MAP_FILE:  # her table and path, to look at outside Blender (item 16)
        MAP_FILE["path"].with_name(
            MAP_FILE["path"].name.replace(".maps.txt", ".her_table.json")
        ).write_text(
            json.dumps(
                {
                    "ks": ks,
                    "spc": spc,
                    "wish": wished["her"],
                    "path": paths["her"],
                    "tables": [[[[round(d, 4), u] for d, u in row] for row in t] for t in tables],
                    "high": highs,  # 20.13, item 23: her elbow over her shoulder, m, per cell
                }
            ),
            encoding="utf-8",
        )
    # 20.11, item 19: where no cell of a table is clear, for the notes and the hands' warning.
    pad = int(round(CLEAR_SMOOTH * spc / 2)) + CLEAR_EVERY
    NO_CLEAR["his"] = no_clear_spans(
        stats["his"], paths["his"], wished["his"], ks, HIS_TS, len(CLEAR_PHIS) // 2, pad
    )
    NO_CLEAR["her"] = no_clear_spans(
        tables, paths["her"], wished["her"], ks, CLEAR_TS, len(HER_PHIS) // 2, pad
    )
    out_ = sum(1 for i, _ in paths["her"] if CLEAR_TS[i] > 0)
    print(
        f"NOTE her floor (20.11, item 14): the clear table's least place above her give in "
        f"{sum(1 for r in rise if r > 1e-4)} of {len(ks)} table samples; her place raised in "
        f"{sum(1 for r in raised if r > 1e-4)} of {n} samples, by up to {max(raised):.3f}; her "
        f"table laid again at {again}; the path still out toward the arm end at {out_}"
    )
    stats["her"] = tables
    out = {}
    w = max(int(round(CLEAR_SMOOTH * spc / 2)), 0)
    for who, path in paths.items():
        out[who] = path_out(path, wished[who], ks, n, w, HER_PHIS if who == "her" else CLEAR_PHIS)
        clear = sum(1 for m, (i, j) in enumerate(path) if stats[who][m][i][j] == (0.0, False))
        stats[f"{who} clear"] = clear / len(path)
        best = [min(d for row in rows for d, _ in row) for rows in stats[who]]
        cells = sum(len(row) for row in stats[who][0])
        print(
            f"NOTE clear table, {who}: the best cell {sum(best) / len(best) * 100:.1f} cm deep "
            f"on average, {max(best) * 100:.1f} cm at most; what is inside, in cells of "
            f"{cells * len(best)}: "
            + ", ".join(f"{k} {v}" for k, v in TABLE_PARTS[who].most_common(6))
        )
    # 20.13 item 23, steps 7a and 7b: his path too is taken at the held sample and held.
    out["his"] = tuple(held_over(v, HIS_HELD, mix_values) for v in out["his"])
    # Step 8: what his room needs later (his_room), once item 3's first laying is in.
    CLEAR_STATE.clear()
    CLEAR_STATE.update(
        cache=cache,
        ks=ks,
        n=n,
        spc=spc,
        w=w,
        pad=pad,
        dancers=dancers,
        wished=wished,
        his_cells=paths["his"],
        his_tables=stats["his"],
        his_steep=steep,
        her_cells=paths["her"],
        tables=tables,
        highs=highs,
        hold=hold,
        shut=shut,
        lines=lines_,
        her_cfg=her_cfg,
        trace=trace,
    )
    return out, stats


def path_out(
    path: list[tuple[int, int]], wish: list[float], ks: list[int], n: int, w: int, phis: tuple
) -> tuple[list[float], list[float]]:
    """A table path's cells as (t, phi) at every sample, eased over ``w`` samples each side.
    Where the path keeps to the cell nearest the wish, the wish itself: the table's grid is no
    reason to move a hand."""
    mid = len(phis) // 2
    t = [
        wish[m] if abs(CLEAR_TS[i] - wish[m]) <= 0.1 else CLEAR_TS[i]
        for m, (i, _) in enumerate(path)
    ]
    phi = [0.0 if j == mid else phis[j] for _, j in path]
    return running_mean(resample(ks, t, n), w), running_mean(resample(ks, phi, n), w)


def room_spans(samples: list[int], gap: int, widen: int, n: int) -> tuple[list, list]:
    """SOLVER 20.13 item 23, step 8: samples where her arm is what turns his wrist, as runs
    (first, last; runs ``gap`` or fewer samples apart are one), and those runs widened by
    ``widen`` samples each side within the clip, joined where they meet: his room."""
    runs = [(r[0], r[-1]) for r in sample_runs(sorted(samples), gap)]
    rooms: list[tuple[int, int]] = []
    for lo, hi in runs:
        a, b = max(lo - widen, 0), min(hi + widen, n - 1)
        if rooms and a <= rooms[-1][1] + 1:
            rooms[-1] = (rooms[-1][0], max(rooms[-1][1], b))
        else:
            rooms.append((a, b))
    return runs, rooms


def blend_in(base: list[float], other: list[float], runs: list, ease: int) -> list[float]:
    """Step 8: ``other`` within each run (first, last), ``base`` beyond ``ease`` samples of
    every run, and between them the two mixed in a straight line."""
    out = list(base)
    for k in range(len(base)):
        u = 0.0
        for lo, hi in runs:
            d = lo - k if k < lo else k - hi if k > hi else 0
            u = max(u, 1.0 if d == 0 else 1.0 - d / (ease + 1) if d <= ease else 0.0)
        out[k] = base[k] + (other[k] - base[k]) * u
    return out


def his_bare(st: dict) -> tuple:
    """SOLVER 20.13 item 23, step 8: his table without her left arm (once a clip, kept in
    CLEAR_STATE): (the tables, 17.16's turn per cell, the forearm's degrees over WRIST_FLAT)."""
    if "bare" not in st:
        parts = collections.Counter(TABLE_PARTS["his"])
        bare: list = []
        steep: list = []
        turns: list = []
        for lp, lf, fp, _, _, per_t, _ in st["cache"]:
            bare.append(
                arm_table(
                    "his", st["dancers"], lp, lf, dict(fp), per_t, None, steep, None, turns, True
                )
            )
        TABLE_PARTS["his"] = parts
        st["bare"] = (bare, turns, steep)
    return st["bare"]


HER_BLOCKS = 0.001  # m: step 8 (e), a cell her arm blocks is this much deeper with her arm


def her_arm_blocks(usual: list, bare: list, j: int) -> bool:
    """Step 8 (e): in one row of his table, whether her arm blocks a cell within his elbow's
    scan toward lower phi (any column below ``j``, his own): at least HER_BLOCKS deeper with her
    arm than without it (or her arm under his there), and without her arm no deeper than his own
    cell. ``usual``: (depth, under) cells; ``bare``: the same row without her arm."""
    own = max(bare[j][0], 0.0) + HER_BLOCKS - 1e-9  # as deep as his own, to HER_BLOCKS
    for c in range(j - 1, -1, -1):  # down from his own turn, as far as the room's scan goes
        if bare[c][0] > own:
            return False  # his own depth stops the scan here, her arm or not
        if usual[c][0] >= bare[c][0] + HER_BLOCKS - 1e-9 or (usual[c][1] and not bare[c][1]):
            return True
    return False


def room_runs(
    turned: list[int], qualify: set, gap: int, cured: set | None = None
) -> list[list[int]]:
    """Step 8 (e): the runs of turned samples (``gap`` apart or less) that are his room: more
    than half of their samples qualify (``qualify``), and (i) not a run item 14's own swing,
    on the table with her arm, lays at every sample (``cured``: the samples whose scan reached
    WRIST_REST): she gives way only where he cannot cure it himself."""
    return [
        r
        for r in sample_runs(turned, gap)
        if 2 * sum(1 for k in r if k in qualify) > len(r)
        and not (cured is not None and all(k in cured for k in r))
    ]


def his_room(
    turned: list[int], his_t: list[float], his_phi: list[float], cured: set | None = None
) -> dict | None:
    """SOLVER 20.13 item 23, step 8 (as built, the scan's way), once, after item 3's first
    laying (``turned``: the samples where his wrist is turned as keyed; ``his_t``, ``his_phi``:
    his path). His table is read again without her left arm. A turned sample whose elbow's scan
    coming down is stopped by her arm on his table (her_arm_stops) is her arm turning his wrist;
    those runs (a count apart or less are one) widened by half a count are his room. There, on
    the next laying, his elbow's scan reads the table without her arm and leaves her arm's points
    out of her mesh (HIS_ROOM_SCAN); the swing it finds is given to his path, and her path is
    read again against it (her_room). None where no sample qualifies; else the runs and rooms."""
    st = CLEAR_STATE
    if not st or not turned:
        return None
    ks, n, spc = st["ks"], st["n"], st["spc"]
    u0 = U0[0]
    bare, _, _ = his_bare(st)
    usual = st["his_tables"]

    def at(k: int) -> int:
        return min(range(len(ks)), key=lambda m: abs(ks[m] - k))

    def column(phi: float) -> int:
        return min(range(len(CLEAR_PHIS)), key=lambda j: abs(CLEAR_PHIS[j] - phi))

    def row(t: float) -> int:
        return min(range(len(HIS_TS)), key=lambda r: abs(HIS_TS[r] - t))

    qualify = set()
    for k in turned:
        m, i, j = at(k), row(his_t[k]), column(his_phi[k])
        if her_arm_blocks(usual[m][i], bare[m][i], j):
            qualify.add(k)
    half = int(round(spc / 2))
    mine_ = room_runs(turned, qualify, half, cured)
    picked = [k for r in mine_ for k in r]
    runs, rooms = room_spans(picked, int(round(spc)), half, n)
    said = []
    for r in sample_runs(turned, half):
        q = sum(1 for k in r if k in qualify)
        m, i, j = at(r[0]), row(his_t[r[0]]), column(his_phi[r[0]])
        said.append(
            f"{u0 + r[0] / spc:.2f} to {u0 + r[-1] / spc:.2f}, {len(r)} turned, her arm blocking "
            f"his scan at {q}, his own swing laying {sum(1 for k in r if k in (cured or ()))}: "
            + ("his room" if r in mine_ else "not his room")
            + f" (at {u0 + r[0] / spc:.2f}, t {HIS_TS[i]:+.1f}, his turn "
            f"{math.degrees(CLEAR_PHIS[j]):+.0f}: with her arm "
            + " ".join(f"{usual[m][i][c][0] * 100:.1f}" for c in range(j + 1))
            + ", without "
            + " ".join(f"{bare[m][i][c][0] * 100:.1f}" for c in range(j + 1))
            + " cm, phi -60 up)"
        )
    shown = PENDING_OUT[0] if PENDING_OUT else sys.stdout  # a try's own print is held back
    print("NOTE his room (20.13, item 23, step 8): " + "; ".join(said), file=shown)
    if not runs:
        return None
    return {"runs": runs, "rooms": rooms}


def her_room(rooms: list, runs: list, his_t: list[float], his_phi: list, before: list) -> tuple:
    """Step 8: her path read again in his room against his arm as his path now has it
    (``his_t``, ``his_phi``; ``before``: his phi before his room's swing, for the note): a cell
    clear of his arm with her elbow at most HER_ELBOW_HIGH over her shoulder (her arm resting on
    his up to HER_REST is clear), her usual cost among those; where there is none, the cell least
    deep in him at HER_LAST_HIGH or under, printed. Her path (t, phi) at every sample."""
    st = CLEAR_STATE
    ks, n, spc, w, cache = st["ks"], st["n"], st["spc"], st["w"], st["cache"]
    dancers, wished = st["dancers"], st["wished"]
    lead, foll = dancers["leader"], dancers["follower"]
    u0 = U0[0]
    half = int(round(spc / 2))
    new_t, new_phi, his_phi = his_t, his_phi, before
    shown = PENDING_OUT[0] if PENDING_OUT else sys.stdout
    tables, highs = list(st["tables"]), list(st["highs"])
    hold, shut, lines = list(st["hold"]), list(st["shut"]), list(st["lines"])
    inside = [m for m, k in enumerate(ks) if any(a <= k <= b for a, b in rooms)]
    outs: list = [None] * len(ks)
    short = []
    home_row = CLEAR_TS.index(0.0)
    for m in inside:
        lp, lf, fp, ff, _, per_t, line = cache[m]
        k = ks[m]
        i = min(range(len(HIS_TS)), key=lambda r: abs(HIS_TS[r] - new_t[k]))
        target, elbow = per_t[i][0]["right"], per_t[i][1]["right"]
        theirs = dict(lp)
        shoulder = lead.shoulder("right", lp)
        lead.pose_arm("right", theirs, lf, target, swing(elbow, shoulder, target, new_phi[k]))
        high: list = []
        tables[m] = her_table(
            lead, theirs, foll, fp, ff, line, st["her_cfg"], HER_BASE[k], high, HER_REST
        )
        highs[m] = high
        ok = [
            [
                d <= 0.0 and not u and h <= HER_ELBOW_HIGH + 1e-9
                for (d, u), h in zip(row, hr, strict=True)
            ]
            for row, hr in zip(tables[m], high, strict=True)
        ]
        if any(any(r) for r in ok):
            outs[m] = [[not x for x in r] for r in ok]
        else:
            cand = [
                (d + (CLEAR_UNDER_CM / 100 if u else 0.0), i_, j_)
                for i_, (row, hr) in enumerate(zip(tables[m], high, strict=True))
                for j_, ((d, u), h) in enumerate(zip(row, hr, strict=True))
                if h <= HER_LAST_HIGH + 1e-9
            ]
            best = min(cand) if cand else None
            if best is not None:
                outs[m] = [
                    [(i_, j_) != best[1:] for j_ in range(len(HER_PHIS))]
                    for i_ in range(len(CLEAR_TS))
                ]
            short.append((m, best))
        shut[m] = not any(d <= 0.0 and not u for row in tables[m] for d, u in row)
        if outs[m] is not None and all(outs[m][home_row]):
            hold[m] = False
        lines[m] = HER_PATH_HIGH
    marks = high_marks(highs, lines)
    got = clear_path(
        tables,
        wished["her"],
        HER_PHIS,
        up_cost=HER_UP_COST,
        high=marks,
        hold=hold,
        rises=highs,
        shut=shut,
        out=outs,
    )
    room_set = set(inside)
    her = [got[m] if m in room_set else c for m, c in enumerate(st["her_cells"])]
    her_t, her_phi = path_out(her, wished["her"], ks, n, w, HER_PHIS)
    taken = [highs[m][her[m][0]][her[m][1]] for m in inside]
    deep = [tables[m][her[m][0]][her[m][1]][0] for m in inside]
    print(
        "NOTE his room (20.13, item 23, step 8): his elbow swung as his scan found it without "
        "her arm over "
        + ", ".join(f"{u0 + a / spc:.2f} to {u0 + b / spc:.2f}" for a, b in runs)
        + f" (eased over {half} samples), his elbow's turn there "
        f"{math.degrees(min(new_phi[k] for a, b in runs for k in range(a, b + 1))):+.0f} to "
        f"{math.degrees(max(new_phi[k] for a, b in runs for k in range(a, b + 1))):+.0f} (was "
        f"{math.degrees(min(his_phi[k] for a, b in runs for k in range(a, b + 1))):+.0f} to "
        f"{math.degrees(max(his_phi[k] for a, b in runs for k in range(a, b + 1))):+.0f}); her "
        "path laid against it in "
        + ", ".join(f"{u0 + a / spc:.2f} to {u0 + b / spc:.2f}" for a, b in rooms)
        + f": {len(inside)} table samples, her elbow {min(taken) * 100:+.1f} to "
        f"{max(taken) * 100:+.1f} cm, her arm in him at most {max(deep) * 100:.1f} cm past the "
        f"limit; no clear cell with her elbow at {HER_ELBOW_HIGH * 100:.0f} cm or under at "
        f"{len(short)}"
        + (
            " ("
            + "; ".join(
                f"{u0 + ks[m] / spc:.2f}: his turn {math.degrees(new_phi[ks[m]]):+.0f}, her row "
                f"t 0 "
                + " ".join(
                    f"{d * 100:.1f}{'u' if u else ''}/{h * 100:.0f}"
                    for (d, u), h in zip(tables[m][home_row], highs[m][home_row], strict=True)
                )
                + (
                    f", taken t {CLEAR_TS[b[1]]:+.1f} phi "
                    f"{math.degrees(HER_PHIS[b[2]]):+.0f} {b[0] * 100:.1f} cm deep"
                    if b is not None
                    else ", nothing at 10 cm or under"
                )
                for m, b in short
            )
            + "); that comes back to Fable"
            if short
            else ""
        ),
        file=shown,
    )
    past = [(m, d) for m, d in zip(inside, deep, strict=True) if d > 0.0]
    if past:  # her arm ends more than the standing 0.5 cm in him: back to Fable
        print(
            "NOTE warn: his room (20.13, item 23, step 8): her arm in him past the limit at "
            + ", ".join(f"{u0 + ks[m] / spc:.2f} ({d * 100:.1f} cm)" for m, d in past)
            + "; that comes back to Fable",
            file=shown,
        )
    NO_CLEAR["her"] = no_clear_spans(
        tables, her, wished["her"], ks, CLEAR_TS, len(HER_PHIS) // 2, st["pad"]
    )
    if st["trace"] and "path" in MAP_FILE:
        MAP_FILE["path"].with_name(
            MAP_FILE["path"].name.replace(".maps.txt", ".her_table.json")
        ).write_text(
            json.dumps(
                {
                    "ks": ks,
                    "spc": spc,
                    "wish": wished["her"],
                    "path": her,
                    "tables": [[[[round(d, 4), u] for d, u in row] for row in t] for t in tables],
                    "high": highs,
                    "room": rooms,
                }
            ),
            encoding="utf-8",
        )
    return her_t, her_phi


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
    print(f"NOTE back depth leader {lead.back_depth:.3f} m, follower {foll.back_depth:.3f} m")
    short = {"leader": 0.0, "follower": 0.0}
    give_cfg = {**GIVE, **(poses.get("give") or {})}
    if give_cfg["on"]:
        gives, give_peak = embrace_gives(lead, foll, n, spc, her_left, give_cfg)
    else:
        gives = [{"his": 0.0, "her": 0.0}] * n
        give_peak = {"his": (0.0, 0, 0.0, 0), "her": (0.0, 0, 0.0, 0)}

    # SOLVER 17.3 (in trial: TANGO_CLEAR_SOLVE=1) or the passes before it.
    clear_solve = os.environ.get("TANGO_CLEAR_SOLVE") in ("1", "2")
    # "2": her arm at the home of 17.8 alone, with no table and no lift (the check 17.8 asks
    # for before 17.3 is run about it).
    wish_only = os.environ.get("TANGO_CLEAR_SOLVE") == "2"
    hold = {**HOLD, **(poses.get("hold") or {})}
    lift_speed = poses.get("lift_speed", LIFT_SPEED)  # embrace.lift_speed (17.15)
    paths: dict = {}
    lifts: dict = {}
    table: dict = {}
    her_cfg = {**HER_LEFT, **(her_left or {})}
    HER_HOME.clear()
    HIS_HOME.clear()
    LIFT_EXTRA.update(his=0.0, her=0.0)
    LIFT_WHY.clear()
    HER_LIE_REF.clear()  # 20.13 item 23, step 9
    HER_LIFT_CUT.clear()
    HER_TRACK_AT.clear()
    HER_HEADING.clear()
    ELBOW_EXTRA.update(his=0.0, her=0.0)
    RECHECKED.update(his=0, her=0)
    GRIP_APART_SHORT[0] = GRIP_PLANE_LEFT[0] = GRIP_EXCESS[0] = 0.0
    GRIP_KEPT.clear()
    if clear_solve:
        # SOLVER 17.3: each resting arm's place on its track (t) and its elbow's swing (phi),
        # solved over the whole clip so that nothing of it is inside the partner.
        if wish_only:
            paths = {who: ([0.0] * n, [0.0] * n) for who in RESTING}
            table = {"his clear": 0.0, "her clear": 0.0}
        else:
            U0[0] = poses["u0"]
            keep = poses.get("keep_place")  # 20.13, items 4 and 7
            mean = poses.get("keep_place_mean")  # item 10
            paths, table = clear_paths(
                lead, foll, n, spc, gives, her_left, give_cfg, her_cfg, trace, keep, mean
            )
        for who in RESTING:  # 20.11, item 19: where its arm has no clear place
            spans = NO_CLEAR[who] if not wish_only else []
            print(
                f"NOTE no clear cell (20.11, item 19), {HAND_NAMES[resting_hand(who)]}: "
                + (
                    "; ".join(
                        f"{poses['u0'] + k0 / spc:.2f} to {poses['u0'] + k1 / spc:.2f} (the best "
                        + (
                            f"cell {lo * 100:.1f} to {hi * 100:.1f} cm past the limit"
                            if math.isfinite(hi)
                            else "every cell with her arm under his"
                        )
                        + f"; explained {poses['u0'] + a / spc:.2f} to {poses['u0'] + b / spc:.2f})"
                        for k0, k1, a, b, lo, hi in spans
                    )
                    or "none"
                )
            )
        ON_FINGERS[0] = hand_stays(*paths["his"])
        print(
            "NOTE his right hand (17.23): "
            + (
                "one cell the whole clip, laid on its fingers"
                if ON_FINGERS[0]
                else "travels on her back, laid by its wrist (17.21)"
            )
        )

        def arms_at(k: int, steady: dict, lifts: dict | None) -> tuple:
            """Sample ``k`` posed: the bodies, the resting hands laid on the partner (17.4) and
            held steady (13.8), lifted by ``lifts``, and the arms solved; not yet the hands."""
            lp, lf = lead.pose_body(k)
            fp, ff = foll.pose_body(k)
            joined = Vector(lead.data["hands"]["left"][k])
            look_past(lead, lp, foll, fp)
            if wish_only and not HIS_HOME:
                # 17.8 and 17.10, at the square pose: her home, then his on a map with her
                # arm at hers.
                def wish_at(t, up, tracks=None, lp=lp, fp=fp, joined=joined):
                    return embrace(
                        lead,
                        lp,
                        foll,
                        fp,
                        {"leader": 0.0, "follower": 0.0},
                        joined,
                        None,
                        her_left,
                        {"his": t, "her": 0.0},
                        tracks,
                        give_cfg,
                        clear=True,
                        hand_up=up,
                    )

                if not HER_HOME:
                    first: dict = {}
                    lt0, le0, _, _ = wish_at(gives[k]["his"], LEAD_HAND_UP, first)
                    mine0 = dict(lp)
                    lead.pose_arm("right", mine0, lf, lt0["right"], le0["right"])
                    find_her_home(lead, mine0, foll, fp, ff, her_line(first), her_cfg, trace)
                find_his_home(lead, lp, lf, foll, fp, ff, wish_at, her_cfg, gives[k]["his"], trace)
            give = {"his": HIS_HOME["t"] if wish_only else paths["his"][0][k], "her": 0.0}
            tracks: dict = {}
            lt, le, ft, fe = embrace(
                lead,
                lp,
                foll,
                fp,
                short,
                joined,
                None,
                her_left,
                give,
                tracks,
                give_cfg,
                clear=True,
                hand_up=HIS_HOME.get("up"),
            )
            if HIS_HOME:  # his elbow at home's turn (17.10)
                le["right"] = swing(
                    le["right"], lead.shoulder("right", lp), lt["right"], HIS_HOME["phi"]
                )
            for who, me, mine, targets, elbows, other, theirs in (
                ("his", lead, lp, lt, le, foll, fp),
                ("her", foll, fp, ft, fe, lead, lp),
            ):
                side = RESTING[who][1]
                if who == "her":
                    # 17.8 and 17.9: her arm about the home found on the map at the square
                    # pose, at the table's t (the table's phi is swung below).
                    line = her_line(tracks)
                    if not HER_HOME:
                        find_her_home(lead, lp, foll, fp, ff, line, her_cfg, trace)
                    base = HER_BASE[k] if HER_BASE else None
                    wrist, elbows[side], palm, fingers = her_pose(
                        lead,
                        lp,
                        foll,
                        fp,
                        line,
                        her_cfg,
                        paths["her"][0][k],
                        lead.body.shape(lp),
                        base,
                    )
                    if base is not None:  # item 11: where her give alone lays her wrist
                        at = wrist
                        if abs(paths["her"][0][k]) > 1e-9:
                            at = her_hand_at(lead, lp, foll, line, base, lead.body.shape(lp))[0]
                        HER_EXPLAINED[k] = lp["spine_03"].inverted() @ at
                        if k in HER_EASED:  # eased over half a count in his frame, as ruled
                            wrist = wrist + (lp["spine_03"] @ HER_EASED[k] - at)
                    if HER_LIE:  # 20.13 item 23, step 9: the square pose's lie, held
                        at_, dir_ = arc_on(line, wrist)
                        HER_TRACK_AT[k] = (at_, lp["spine_03"].to_3x3().inverted() @ dir_)
                        normal, ref, _ = her_lie_frame(lead, lp, wrist)
                        if k == 0 or not HER_LIE_REF:
                            HER_LIE_REF[:] = lie_read(fingers, normal, ref)
                        fingers = lie_line(normal, ref, *HER_LIE_REF)
                    targets[side] = wrist
                    targets["hold"][side] = (palm, fingers, targets["hold"][side][2])
                palm, fingers, curl = targets["hold"][side]
                targets["wish"] = {**targets.get("wish", {}), side: fingers.copy()}  # 17.16
                shape = other.body.shape(theirs)

                def probe(p, other=other, theirs=theirs, shape=shape):
                    return other.body.gap(theirs, p, 0.0, shape)

                if who == "his" and ON_FINGERS[0]:  # 17.22: laid on its fingers
                    elbow_at = swing(
                        elbows[side], me.shoulder(side, mine), targets[side], paths[who][1][k]
                    )
                    wrist, palm, fingers = lay_on_fingers(
                        me, side, probe, mine, lf, elbow_at, targets[side], palm, fingers
                    )
                else:
                    wrist, palm, fingers = lay_hand(me, side, probe, targets[side], palm, fingers)
                lie_ = HER_LIE and who == "her"  # step 9: her slide and turn, at most
                (wrist, palm, fingers), steady[who] = steady_hold(
                    steady.get(who),
                    wrist,
                    palm,
                    fingers,
                    theirs["spine_03"],
                    (HER_LIE_SHIFT if lie_ else hold["shift"]) / spc,
                    math.radians(HER_LIE_TURN if lie_ else hold["turn"]) / spc,
                )
                if lifts is not None:
                    lift_ = lifts[who][k]
                    if lie_ and lift_.length > HER_LIFT_MOST:  # step 9: 1 cm at most
                        lift_ = lift_ * (HER_LIFT_MOST / lift_.length)
                    wrist = wrist + theirs["spine_03"].to_3x3() @ lift_
                if who == "her" and lifts is not None:  # for --trace: her wrist as solved
                    HER_SOLVED[k] = theirs["spine_03"].inverted() @ wrist
                targets[side] = wrist
                targets["hold"][side] = (palm, fingers, curl)
                # 17.16: the laid fingers are held as ever; the rule turns them only where the
                # hand is posed or measured, from the forearm as it then points.
                share = wish_share(targets["wish"][side], palm)
                targets["share"] = {**targets.get("share", {}), side: share}
                elbows[side] = swing(elbows[side], me.shoulder(side, mine), wrist, paths[who][1][k])
                if who == "his":  # hers lies on his arm as solved
                    lead.pose_arm("right", lp, lf, lt["right"], le["right"])
            lead.pose_arms(lp, lf, lt, le)
            foll.pose_arms(fp, ff, ft, fe)
            return lp, lf, fp, ff, lt, le, ft, fe

        def roles(who: str, lp, lf, fp, ff, lt, le, ft, fe) -> tuple:
            if RESTING[who][0] == "leader":
                return lead, lp, lf, lt, le, foll, fp
            return foll, fp, ff, ft, fe, lead, lp

    # 20.13, item 3: where his wrist is turned as keyed, his hand's place moves along his track
    # before it, and the arms are solved and the hands laid again from here. What a try that is
    # made again printed is not shown; the counts it added are taken back.
    his_t0 = list(paths["his"][0]) if clear_solve else []
    legs = sum(TRACK_LEGS.get("his", [])) or 1.0  # m: his whole track at the clip's start
    PLACE_RATES[:] = [hold["shift"] / spc / legs] * 2  # hold_shift as t a sample, at most
    place_need = [0.0] * n
    his_moves: list[str] = []
    counts_before = kept_counts(lead, foll, short)

    def arms_and_hands(place_moved=None) -> Contacts:
        """The arms solved and the hands laid over the clip (17.3 to 17.24), made again
        from here as 20.13, item 3 moves his hand's place along his track."""
        nonlocal found, g, h, her_cfg, kept, lifts, line, moved, name, roll, scene, side, who
        if clear_solve:
            HER_EASED.clear()  # 20.11, item 11: eased once every sample is laid
            HER_STAGES.clear()
            # The last step (17.3): where a limb is still inside, its wrist moves out of what it is
            # in, at most CLEAR_LIFTS times: his, then hers, then his once more if hers moved into
            # it.
            raw = {who: [Vector()] * n for who in RESTING}
            steady: dict[str, tuple] = {}
            for k in range(n):
                posed = arms_at(k, steady, None)
                for who in ("his", "her", "his"):
                    me, mine, fwd, targets, elbows, other, theirs = roles(who, *posed)
                    side = RESTING[who][1]
                    shape = other.body.shape(theirs)
                    palm, fingers, _ = targets["hold"][side]
                    lift = Vector()
                    for _ in range(0 if wish_only else CLEAR_LIFTS):
                        hand = fingers
                        if HAND_FROM_ARM[who]:  # 17.16: as the forearm lays the hand now
                            hand = arm_hand(me, side, mine, palm, fingers, targets["share"][side])[
                                0
                            ]
                        spheres = limb_spheres(me, side, mine, palm, hand)
                        gaps = other.body.gaps(theirs, spheres, shape)
                        m = min(range(len(gaps)), key=lambda i, gaps=gaps: gaps[i][0])
                        if gaps[m][0] >= -CLEAR_FAIL_DEPTH / 2:
                            break
                        g, out = other.body.gap(theirs, spheres[m][0], spheres[m][1], shape)
                        step = out * (max(-g, 0.0) + 0.002)
                        lift += step
                        targets[side] = targets[side] + step
                        pose_arm_capped(me, who, side, mine, fwd, targets[side], elbows[side])
                    if lift.length > 0:
                        raw[who][k] = raw[who][k] + theirs["spine_03"].to_3x3().inverted() @ lift
            # h over the clip: its upper envelope at the hold filter's speed, so that a hand lifts
            # and comes back smoothly and does not pop. 20.13 item 21: its direction the mean
            # over 17.24's hold, as the later layings' (the deepest sphere's normal alone turns
            # between samples, and the arm with it).
            # 20.13 item 23, steps 7a and 7b: his lift held where his arm does not answer hers.
            raw["his"] = held_over(raw["his"], HIS_HELD, lambda a, b, w: a.lerp(b, w))
            lifts = {who: first_lift(raw[who], hold["shift"] / spc, spc) for who in RESTING}
            # 20.11, item 11: from here her hand goes where her give puts it, eased over half a
            # count in his frame (his arm moves her track under it sample by sample).
            HER_EASED.update(eased_points(HER_EXPLAINED, spc, HER_EASE))
        else:
            her_cfg = {**HER_LEFT, **(her_left or {})}
            her_rest = her_cfg["rest"]
            lift_tries = min(CLEAR_TRIES, round(her_cfg["lift_max"] / CLEAR_STEP))
            keys = ("lift", "front", "out", "wrap")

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

            # Pass 0: the one place each resting hand keeps for the clip (her hand up, his hand
            # round her): the amount that keeps that arm least deep in the partner over the clip,
            # the least of those within HOLD_SLACK. Not the most any frame needs: further round her
            # is not always clearer, and it put his forearm into her flank in other frames.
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
                    next(i for i, c in enumerate(cost) if c <= best + HOLD_SLACK * len(sampled))
                    * step
                )
            # Pass 1: how far each frame must move her elbow and his elbow so that her forearm over
            # his shoulder and his arm round her flank stay out of the partner, the hands where pass
            # 0 put them.
            need = {key_: [0.0] * n for key_ in keys}
            for k in range(n):
                lp0, lf = lead.pose_body(k)
                fp0, ff = foll.pose_body(k)
                joined = Vector(lead.data["hands"]["left"][k])
                adjust = dict(held)
                # Every amount is tried, and the least that comes within CLEAR_SLACK of the best
                # is kept: the probe's last centimetres need not clear, and moving a hand or an
                # elbow further than that buys nothing but a strange hold. Her hand rises, then her
                # elbow comes forward over his shoulder; his hand goes round her back, then his
                # elbow goes out.
                for key_, arm, tries, step in (
                    ("front", "her", CLEAR_TRIES, CLEAR_STEP),
                    ("out", "his", CLEAR_TRIES, CLEAR_STEP),
                ):
                    tried = []
                    for i in range(tries + 1):
                        trial = {**adjust, key_: i * step}
                        lp, fp = dict(lp0), dict(fp0)
                        lt, le, ft, fe = embrace(
                            lead,
                            lp,
                            foll,
                            fp,
                            short,
                            joined,
                            trial,
                            her_left,
                            gives[k],
                            None,
                            give_cfg,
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
                    adjust[key_] = (
                        next(i for i, g in enumerate(tried) if g >= best - CLEAR_SLACK) * step
                    )
                for key_ in keys:
                    need[key_][k] = adjust[key_]
            # In time: never less than a frame needs, without steps (a 1 cm step a frame is a jump).
            # The elbows follow what each frame needs; a resting hand does not: it takes the one
            # place the whole clip needs and stays there. Moved frame by frame it strokes the
            # partner's back (the owner).
            smooth = {key_: settle(need[key_], int(CLEAR_SMOOTH * spc)) for key_ in keys}
            for key_ in HAND_KEYS:
                smooth[key_] = [held[key_]] * n
            moved = {key_: max(smooth[key_], default=0.0) for key_ in keys}

            def old_arms_at(k: int, steady: dict) -> tuple:
                """Sample ``k`` posed as before SOLVER 17: the hands where passes 0 and 1 put
                them."""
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
                return lp, lf, fp, ff, lt, le, ft, fe

        # The pose.
        contacts = Contacts(spc, poses["u0"], gate=clear_solve, keep_all=clear_solve)
        steady = {}
        stored: list[tuple] = []  # 17.13: each sample's poses, the hands laid after the loop
        began = time.monotonic()
        for k in range(n):
            posed = arms_at(k, steady, lifts) if clear_solve else old_arms_at(k, steady)
            lp, lf, fp, ff, lt, le, ft, fe = posed
            count = poses["u0"] + k / spc
            if trace and clear_solve and k % max(1, round(spc / 4)) == 0:
                her = clearance(foll.arm_points("l", fp), lead.probe, lp)
                his = clearance(lead.arm_points("r", lp), foll.probe, fp)
                spots = []
                # Each resting hand's target and where the arm put it, on the partner's upper back
                # (cm across, along the spine): a resting hand should stay put.
                for who, tgt, mine, theirs, posed_mine, s_ in (
                    ("his", lt["right"], lead, fp, lp, "r"),
                    ("her", ft["left"], foll, lp, fp, "l"),
                ):
                    frame = theirs["spine_03"].inverted()
                    a, b = frame @ tgt, frame @ mine.carried(f"hand_{s_}", posed_mine).translation
                    spots.append(
                        f"{who} t {paths[who][0][k]:+.2f} (wish {gives[k][who]:+.2f}) elbow "
                        f"{math.degrees(paths[who][1][k]):+.0f} deg lift "
                        f"{lifts[who][k].length * 100:.1f} cm target {a.x * 100:+.1f},"
                        f"{a.y * 100:+.1f} hand {b.x * 100:+.1f},{b.y * 100:+.1f}"
                    )
                    if who == "her" and k in HER_EXPLAINED:  # 20.11, item 11: what her give says
                        e = HER_EXPLAINED[k]
                        spots[-1] += (
                            f" given {HER_BASE[k]:.3f} at {e.x * 100:+.1f},{e.y * 100:+.1f}"
                        )
                facing = math.degrees(
                    math.acos(min(1.0, max(-1.0, lead.chest(lp)[1].dot(-foll.chest(fp)[1]))))
                )
                print(
                    f"NOTE trace count {count:6.2f}: facing {facing:4.1f} deg; gap her "
                    f"{her[0] * 100:5.1f} cm ({her[1]}), his {his[0] * 100:5.1f} cm ({his[1]}); "
                    + "; ".join(spots)
                )
                if k in REACH:
                    print(
                        "NOTE trace   reach (share of the arm) at home / back end / arm end: "
                        + "; ".join(
                            f"{who} " + " / ".join(f"{v:.2f}" for v in REACH[k][who])
                            for who in ("his", "her")
                        )
                    )
            if clear_solve:
                # 17.13: keyed with every hand open; they are laid on the posed meshes below.
                straight = (0.0, 0.0, 0.0)
                for side, dancer, posed_, hand in (
                    ("right", lead, lp, lt),
                    ("left", lead, lp, lt),
                    ("left", foll, fp, ft),
                    ("right", foll, fp, ft),
                ):
                    palm, fingers, _ = hand["hold"][side]
                    rests = [w for w, r in RESTING.items() if r == (dancer.role, side)]
                    if rests and HAND_FROM_ARM[rests[0]]:  # 17.16
                        fingers = arm_hand(
                            dancer, side, posed_, palm, fingers, hand["share"][side]
                        )[0]
                    dancer.pose_hand(side, posed_, palm, fingers, straight)
                stored.append(posed)
            else:
                # Her right hand before his left: his fingers close round it.
                for side, dancer, posed_, hand in (
                    ("right", lead, lp, lt),
                    ("left", foll, fp, ft),
                    ("right", foll, fp, ft),
                    ("left", lead, lp, lt),
                ):
                    palm, fingers, curl = hand["hold"][side]
                    against = (
                        foll.capsules("right", fp) if dancer is lead and side == "left" else None
                    )
                    dancer.pose_hand(side, posed_, palm, fingers, curl, against)
                contacts.add(k, dancers, {"leader": lp, "follower": fp})
            lead.key(lp, k)
            foll.key(fp, k)
            if not clear_solve and recorder is not None and k % ANIM_STEP == 0:
                recorder.add("leader", lead, lp)
                recorder.add("follower", foll, fp)
        if clear_solve:
            # SOLVER 17.13: per sample, one evaluation of the scene and from it each dancer's
            # surface; every hand laid against the partner's, which no trial changes: the palm's
            # plane, the fingers and thumb closing until they touch, the wrist moved out while
            # anything of the hand is in (the arm solved again, the surface not made again), then
            # the grip. 17.14: where that lift jumps between samples, it is smoothed over the clip
            # (17.3's envelope) and the hands are laid a second time at it.
            arms = time.monotonic() - began
            scene = bpy.context.scene

            def snapshot(posed: tuple) -> tuple:
                def copy(t: dict) -> dict:
                    return {key: v.copy() if isinstance(v, Vector) else v for key, v in t.items()}

                # lt, ft: the wrists as the arms put them; le, fe: the elbows' points
                return copy(posed[4]), copy(posed[6]), copy(posed[5]), copy(posed[7])

            originals = [snapshot(posed) for posed in stored]

            def recheck_arm(k: int, posed: tuple, who: str, held: dict | None = None) -> bool:
                """An arm looked at again on the partner's surface with both arms as laid. His:
                hers is laid after his, and her side's mesh moves with her arm (his forearm 0.7 cm
                in her in the forward ochos). Hers, after that: his shirt moves with his arm, whose
                elbow may have opened up to 19 cm (her upper arm 4.5 cm in his shirt at his right
                shoulder in back_ochos, clear of his surface as it was before his arm was laid)."""
                lead.key(posed[0], k)
                foll.key(posed[2], k)
                scene.frame_set(k)
                me, mine, fwd, targets, elbows, other, their_pose = roles(who, *posed)
                theirs = PosedSurface(other, bpy.context.evaluated_depsgraph_get())
                side = RESTING[who][1]
                moved = False
                read = TRACE12.get((who, k))  # 20.13, item 12: before and after this look
                if read is not None:
                    read.setdefault(f"before {who} look", me.hand_reading(side, mine, theirs))
                # 20.13 item 23, steps 7a and 7b: his arm does not answer hers there.
                keep_ = None
                if who == "his" and k in HIS_HELD_NOW:
                    keep_ = not_her_arm(other, their_pose)
                for _ in range(ELBOW_TRIES):
                    arm = arm_deepest(me, side, mine, theirs, keep_)
                    if arm is None or arm[2] < ELBOW_LEVER_LEAST:
                        break
                    depth, out, lever = arm
                    elbow = mine[f"lowerarm_{ARMS[side]}"].translation
                    elbows[side] = elbow + out * min((depth + 0.002) / lever, ELBOW_STEP_MOST)
                    pose_arm_capped(me, who, side, mine, fwd, targets[side], elbows[side])
                    me.reroll(side, mine)
                    moved = True
                # The hand is not laid again (that put his pinky 2.8 cm into her dress): where a
                # part of it is in, wrist and hand lift off together, unturned, along the surface
                # under the middle of the palm (his fingers 0.7 to 1.8 cm in her as her side turned
                # under them in the ochos; a finger in a crease has two faces pushing opposite
                # ways, and moving along its own only swapped which joint was in).
                radius = FINGER_RADIUS[me.role]

                def touches(head, tip, depth=0.0):
                    return theirs.gap(tip, radius)[0] < -depth

                for tries in range(CLEAR_LIFTS + 1):
                    hand = me.limb(side, mine)[len(ARM_PARTS) :]
                    gap, _ = min((theirs.gap(p, r) for p, r, _ in hand), key=lambda g: g[0])
                    if gap < -CLEAR_FAIL_DEPTH / 2 and tries == 0:
                        # First the fingers alone: curled again from straight until they touch
                        # the surface as it is now; with ``held`` (17.18) set to the curls kept
                        # and opened from them only as far as it takes.
                        me.curl_fingers(side, mine, FINGER_MOST, None, touches, held)
                        FINGERS_SHORT_KEPT[who, k] = list(me.short[ARMS[side]])  # item 12
                        hand = me.limb(side, mine)[len(ARM_PARTS) :]
                        gap, _ = min((theirs.gap(p, r) for p, r, _ in hand), key=lambda g: g[0])
                    palm_mid = next(p for p, _, part in hand if part == "palm (middle)")
                    _, out = theirs.gap(palm_mid)
                    if tries >= 2:
                        # Still in: a crease under the palm too. Straight away from her spine.
                        away = palm_mid - their_pose["spine_03"].translation
                        away.z = 0.0
                        out = away.normalized() if away.length > 1e-6 else out
                    if gap >= -CLEAR_FAIL_DEPTH / 2:
                        break
                    if tries == CLEAR_LIFTS:
                        print(f"NOTE second look: {who} hand {-gap * 100:.1f} cm in at sample {k}")
                        break
                    shift = out * (-gap + 0.002)
                    for name in hand_bones(mine, ARMS[side]):
                        mine[name] = Matrix.Translation(shift) @ mine[name]
                    targets[side] = targets[side] + shift
                    pose_arm_capped(me, who, side, mine, fwd, targets[side], elbows[side])
                    me.reroll(side, mine)
                    moved = True
                RECHECKED[who] += moved
                if read is not None:
                    read[f"after {who} look"] = me.hand_reading(side, mine, theirs)
                return moved

            def elbow_scan(
                k: int, me, side: str, mine: dict, fwd, wrist, elbow, palm, fingers, share, on, keep
            ):
                """20.13, item 14: his elbow swung about the line from his shoulder to his wrist as
                laid, ELBOW_SWING_STEP at a time each way from where it is, while his table's
                cell there is no deeper than his path's and his arm stays out of her mesh, until
                the forearm is no steeper than WRIST_REST or the swing reaches ELBOW_SWING_MOST:
                (the swing chosen, e as laid, e there, the path's phi, what stopped each way)."""
                shoulder = me.shoulder(side, mine)
                phi0 = paths["his"][1][k]
                e0 = HIS_TURNED[k][3]
                m_ = min(round(k / CLEAR_EVERY), len(table["his"]) - 1)
                rows = table["his"][m_]
                if k in HIS_ROOM_SCAN:  # 20.13 item 23, step 8: his room, her arm gives way
                    rows = CLEAR_STATE["bare"][0][m_]
                i = min(range(len(HIS_TS)), key=lambda r: abs(HIS_TS[r] - paths["his"][0][k]))

                def at_phi(phi: float) -> int:
                    return min(range(len(CLEAR_PHIS)), key=lambda j: abs(CLEAR_PHIS[j] - phi))

                def cell(phi: float) -> tuple:
                    return rows[i][at_phi(phi)]

                def why_(phi: float) -> str:  # 20.13 item 23: what makes that cell deep
                    if m_ >= len(HIS_TABLE_WHY):
                        return ""
                    return f": {HIS_TABLE_WHY[m_][i][at_phi(phi)]}"

                here = cell(phi0)
                scans, stops = [], []
                for way in (1, -1):
                    stop = "the 60 degrees"
                    for step in range(1, round(2 * ELBOW_SWING_MOST / ELBOW_SWING_STEP) + 1):
                        d = way * step * ELBOW_SWING_STEP
                        at = f"phi {math.degrees(phi0 + d):+.0f}"
                        if abs(phi0 + d) > ELBOW_SWING_MOST + 1e-9:
                            stop = f"the 60 degrees ({at})"
                            break
                        depth, under = cell(phi0 + d)
                        if depth > max(here[0], 0.0) or (under and not here[1]):
                            stop = f"the table ({at}{why_(phi0 + d)}; here {why_(phi0)[2:]})"
                            break
                        posed = dict(mine)
                        me.pose_arm(side, posed, fwd, wrist, swing(elbow, shoulder, wrist, d))
                        if arm_deepest(me, side, posed, on, keep) is not None:
                            stop = f"her mesh ({at})"
                            break
                        e = arm_hand(me, side, posed, palm, fingers, share)[2]
                        scans.append((d, e))
                        if e <= WRIST_REST:
                            stop = f"nothing: reached ({at})"
                            break
                    stops.append(stop)
                d, e = elbow_choice(scans, WRIST_REST, e0)
                return d, e0, e, phi0, stops

            def lay(
                given: dict | None,
                elbow_given: dict | None = None,
                held: dict | None = None,
                target_given: dict | None = None,
            ) -> tuple:
                """One laying pass; ``given``: who -> the lift per sample (partner's upper-spine
                frame) to lay at, or None to find it; ``elbow_given``: who -> the elbow's move per
                sample (own upper-spine frame); ``held`` (17.18): hand (role, "l"/"r") -> the curls
                per sample each finger is given, or None to search them. (lifts found, out most,
                jumps, elbow moves found, the hands: per hand the curls as keyed and CURL_EXTRA per
                sample, and per resting hand its held wrist in the partner's frame per sample)."""
                settled: dict[str, tuple] = {}
                hands: dict = {"curls": {h: [] for h in HANDS}, "extra": {h: [] for h in HANDS}}
                hands["home"] = {who: [] for who in RESTING}
                hands["nine"] = {who: [] for who in RESTING}
                hands["laid"] = {who: [] for who in RESTING}  # 17.19, 4d: before steady_hold
                hands["held"] = {who: [] for who in RESTING}  # and after it
                hands["roll"] = {who: [] for who in RESTING}  # pose_hand's roll, degrees
                hands["target"] = {who: [] for who in RESTING}  # steady_hold's, partner's frame
                hands["grip"] = [] if held is None else None  # 17.19 D, the first laying's
                HIS_WRIST.clear()  # the last laying's
                HIS_LAST.clear()
                HIS_TURNED.clear()
                ELBOW_NEED.clear()  # 20.13, item 14: the last laying's
                CLOSED.clear()  # 20.13, item 6: the last laying's
                CLOSE_COULD.clear()
                HOLD_DIAG.clear()
                TRACE12.clear()
                POLE_HELD.clear()
                turns: dict = {who: {} for who in RESTING}  # 17.16: past WRIST_POLE, the turn kept
                found = {who: [] for who in RESTING}
                elbow_found = {who: [] for who in RESTING}
                out_most = {who: 0.0 for who in RESTING}
                jumps, last = [], {}
                CAP_ACTED.clear()
                HIS_HELD_NOW.clear()  # 20.13 item 23, steps 7a and 7b
                HIS_HELD_NOW.update(held_samples(HIS_HELD, len(stored)))
                for k, posed in enumerate(stored):
                    CAP_K[:] = [k]
                    lp, lf, fp, ff, lt, le, ft, fe = posed
                    for target, original in zip((lt, ft, le, fe), originals[k], strict=True):
                        target.update(
                            {
                                key: v.copy() if isinstance(v, Vector) else v
                                for key, v in original.items()
                            }
                        )
                    scene.frame_set(k)
                    depsgraph = bpy.context.evaluated_depsgraph_get()
                    surface = {d.role: PosedSurface(d, depsgraph) for d in (lead, foll)}
                    for who in RESTING:
                        me, mine, fwd, targets, elbows, other, theirs = roles(who, *posed)
                        side = RESTING[who][1]
                        if who == "her":
                            # His shirt moves with his arm, as just laid (his elbow opens up to
                            # 19 cm in the ochos): she is laid on his surface as it is now.
                            lead.key(lp, k)
                            scene.frame_set(k)
                            surface["leader"] = PosedSurface(
                                lead, bpy.context.evaluated_depsgraph_get()
                            )
                        on = surface[other.role]
                        frame = theirs["spine_03"].to_3x3()
                        palm, fingers, _ = targets["hold"][side]
                        if target_given is not None:
                            # 17.19, 4d: the first laying's target, its mean over HOLD_AROUND, in
                            # the partner's frame as it is now; lay_hand is not called again.
                            settled[who] = target_given[who][k]
                            body = theirs["spine_03"]
                            rot_ = body.to_quaternion()
                            wrist = body @ Vector(settled[who][0])
                            palm = rot_ @ Vector(settled[who][1])
                            fingers = rot_ @ Vector(settled[who][2])
                        elif who == "his" and ON_FINGERS[0]:  # 17.22: laid on its fingers
                            wrist, palm, fingers = lay_on_fingers(
                                me,
                                side,
                                on.gap,
                                mine,
                                fwd,
                                elbows[side],
                                targets[side],
                                palm,
                                fingers,
                            )
                        else:
                            wrist, palm, fingers = lay_hand(
                                me, side, on.gap, targets[side], palm, fingers
                            )
                        stages = HER_STAGES.setdefault(k, {}) if who == "her" else {}
                        into = theirs["spine_03"].inverted()
                        if target_given is None:
                            if held is None:  # 17.19, 4d: the laid palm and fingers, partner's
                                rot_ = theirs["spine_03"].to_quaternion().inverted()
                                hands["laid"][who].append(
                                    (tuple(rot_ @ palm), tuple(rot_ @ fingers))
                                )
                                stages["laid"] = into @ wrist
                            lie_ = HER_LIE and who == "her"  # step 9
                            (wrist, palm, fingers), settled[who] = steady_hold(
                                settled.get(who),
                                wrist,
                                palm,
                                fingers,
                                theirs["spine_03"],
                                (HER_LIE_SHIFT if lie_ else hold["shift"]) / spc,
                                math.radians(HER_LIE_TURN if lie_ else hold["turn"]) / spc,
                            )
                            if held is None:
                                stages["held"] = into @ wrist
                        stages["target"] = into @ wrist
                        hands["home"][who].append(settled[who][0])
                        hands["target"][who].append(settled[who])
                        if held is None:
                            hands["held"][who].append(settled[who][1:])
                        if held is None:  # 17.19 C: the surface under the laid palm's nine points
                            hands["nine"][who].append(
                                [
                                    HAND_DEPTH - on.gap(p)[0]
                                    for p in nine_points(me, side, wrist, palm, fingers)
                                ]
                            )
                        radius = FINGER_RADIUS[me.role]
                        keep = None if held is None else held[(me.role, ARMS[side])][k]

                        def touches(head, tip, depth=0.0, on=on, radius=radius):
                            return on.gap(tip, radius)[0] < -depth

                        start = wrist
                        if given is not None:
                            lift_ = given[who][k]
                            if HER_LIE and who == "her" and lift_.length > HER_LIFT_MOST:
                                HER_LIFT_CUT[k] = lift_.length  # step 9: 1 cm at most
                                lift_ = lift_ * (HER_LIFT_MOST / lift_.length)
                            wrist = wrist + frame @ lift_
                        stages["lifted"] = into @ wrist
                        smooth_at = wrist
                        own = mine["spine_03"].to_3x3()
                        pose_arm_capped(me, who, side, mine, fwd, wrist, elbows[side])
                        elbow0 = mine[f"lowerarm_{ARMS[side]}"].translation.copy()
                        if elbow_given is not None:
                            elbows[side] = elbow0 + own @ elbow_given[who][k]
                        # 17.15: at the smoothed lift too, the last step goes on while anything of
                        # the hand is in; what it adds there is not smoothed, and is reported.
                        # The arm itself (the forearm in her side as she pivots): its elbow moves
                        # out of what it is in, or, near the wrist, the wrist does.
                        was = math.inf  # the arm's depth before the last elbow move
                        why: list[str] = LIFT_WHY.setdefault((who, k), [])
                        why.clear()  # 17.24: the last laying's, per hand and sample
                        share = wish_share(targets["wish"][side], palm)  # 17.16's m, unheld
                        for _ in range(CLEAR_LIFTS + 1 + ELBOW_TRIES):
                            pose_arm_capped(me, who, side, mine, fwd, wrist, elbows[side])
                            hand = fingers
                            if HAND_FROM_ARM[who]:
                                # 17.16: after every move of the wrist or the elbow, the laid
                                # fingers as the forearm now reaches them.
                                hand, pole, _ = arm_hand(
                                    me, side, mine, palm, fingers, share, turns[who]
                                )
                                if pole:
                                    POLE_HELD.add(k)
                            if who == "his":
                                s_ = ARMS[side]
                                axis = (
                                    me.carried(f"hand_{s_}", mine).translation
                                    - mine[f"lowerarm_{s_}"].translation
                                )
                                terms = wrist_terms(
                                    axis, -palm, fingers, targets["wish"][side], hand
                                )
                                if terms[0] >= HIS_WRIST.get(k, (-1.0,))[0]:
                                    HIS_WRIST[k] = (*terms, hand is not fingers)
                                # 20.13, item 3: the last try is as keyed
                                HIS_TURNED[k] = (
                                    hand is not fingers,
                                    terms[2],
                                    share,
                                    terms[1],
                                    axis.angle(fingers.normalized(), 0.0),
                                )
                            me.pose_hand(side, mine, palm, hand, FINGER_MOST, None, touches, keep)
                            CLOSED.pop((who, k), None)
                            closed_ = {}
                            if CLOSE_ONTO[who] and held is not None and CLOSE_MODE[0] == "given":
                                closed_, _ = me.close_onto(
                                    side, mine, on.gap, CLOSE_GIVEN.get((who, k), {})
                                )
                            elif (
                                CLOSE_ONTO[who]
                                and held is not None
                                and palm_on(me, side, mine, on.gap)
                            ):
                                closed_, could_ = me.close_onto(side, mine, on.gap)
                                CLOSE_COULD[who, k] = could_
                            if closed_:
                                CLOSED[who, k] = closed_
                            HOLD_DIAG.pop((who, k), None)
                            if held is not None:  # 20.13, item 11: the pose is left as it is
                                diag = me.hold_report(side, mine, on.gap, closed_)
                                if diag:
                                    HOLD_DIAG[who, k] = diag
                            if who == "his" and trace:
                                # As keyed (the last try): the fingers as pose_hand pointed them
                                # against the palm it was given, and the roll it chose.
                                a_, f_ = axis.normalized(), hand.normalized()
                                most_ = wrist_most(*RESTING_HIS)
                                if terms[0] > most_:
                                    f_ = a_.slerp(f_, most_ / terms[0])
                                HIS_LAST[k] = (*terms, hand is not fingers, f_.angle(palm, 0.0))
                                HIS_LAST[k] += (me.rolls.get(side, 0.0),)
                            # 20.13 item 23, steps 7a and 7b: his hand and arm do not answer
                            # her arm there; her body as ever.
                            keep_ = None
                            if who == "his" and k in HIS_HELD_NOW:
                                keep_ = not_her_arm(other, theirs)
                            deepest = min(
                                (
                                    (*on.gap(p, r), part, p)
                                    for p, r, part in me.limb(side, mine)[len(ARM_PARTS) :]
                                    if keep_ is None or keep_(p, r)
                                ),
                                key=lambda gap: gap[0],
                                default=(math.inf, Vector(), "-", Vector()),
                            )
                            lie_ = HER_LIE and who == "her"  # step 9: her lift, 1 cm at most
                            if lie_ and deepest[0] < -HER_LIE_DEPTH:
                                room_ = HER_LIFT_MOST - (wrist - start).length
                                if room_ <= 1e-4:
                                    HER_LIFT_CUT[k] = max(HER_LIFT_CUT.get(k, 0.0), -deepest[0])
                                    deepest = (math.inf, *deepest[1:])
                                else:
                                    step_ = min(-deepest[0] + 0.002, room_)
                                    wrist = wrist + deepest[1] * step_
                                    why.append(f"{deepest[2]} {-deepest[0] * 100:.1f} (step 9)")
                                    continue
                            elif lie_:
                                deepest = (math.inf, *deepest[1:])
                            if deepest[0] < -CLEAR_FAIL_DEPTH / 2:
                                wrist = wrist + deepest[1] * (-deepest[0] + 0.002)
                                # 17.24: what the last step lifted the hand out of, and how deep
                                mesh = on.nearest(deepest[3])[2]
                                why.append(
                                    f"{deepest[2]} in the partner's {mesh} {-deepest[0] * 100:.1f}"
                                )
                                continue
                            arm = arm_deepest(me, side, mine, on, keep_)
                            if arm is None:
                                break
                            depth, out, lever = arm
                            # Near the wrist, or where the elbow's last move did not take the arm
                            # out (it turns about the line from shoulder to wrist, and that line
                            # can point out of her): the wrist moves.
                            if lever < ELBOW_LEVER_LEAST or depth > was - ELBOW_GAIN_LEAST:
                                wrist = wrist + out * (depth + 0.002)
                                why.append(f"arm (lever {lever:.2f}) {depth * 100:.1f}")
                                was = math.inf
                                continue
                            was = depth
                            elbow = mine[f"lowerarm_{ARMS[side]}"].translation
                            step = min((depth + 0.002) / lever, ELBOW_STEP_MOST)
                            elbows[side] = elbow + out * step
                        FINGERS_SHORT_KEPT[who, k] = list(me.short[ARMS[side]])  # as keyed
                        if HER_LIE and who == "her" and k in HER_TRACK_AT:  # step 9 as baked
                            a_ = mine["hand_l"].translation
                            b_ = mine["middle_01_l"].translation
                            normal_ = on.gap((a_ + b_) / 2)[1]
                            dir_ = theirs["spine_03"].to_3x3() @ HER_TRACK_AT[k][1]
                            HER_HEADING[k] = signed_angle(dir_, b_ - a_, normal_)
                        if (
                            who == "his"
                            and "his" in table
                            and HIS_TURNED.get(k, (False,))[0]
                            and HIS_TURNED[k][3] > WRIST_REST
                        ):  # 20.13, item 14: how far his elbow would swing here
                            ELBOW_NEED[k] = elbow_scan(
                                k,
                                me,
                                side,
                                mine,
                                fwd,
                                wrist,
                                elbows[side],
                                palm,
                                fingers,
                                share,
                                on,
                                not_her_arm(other, theirs) if k in HIS_ROOM_SCAN else None,
                            )
                        stages["out"] = into @ wrist
                        if trace and held is not None:  # 20.13, item 12: as the search read it
                            TRACE12[who, k] = {"search": me.hand_reading(side, mine, on)}
                        if held is None:  # the first laying's: what its last step lifted
                            stages["out1"] = into @ wrist
                            stages["why1"] = ", ".join(why)
                        elbow = mine[f"lowerarm_{ARMS[side]}"].translation
                        elbow_found[who].append(own.inverted() @ (elbow - elbow0))
                        if elbow_given is not None:
                            ELBOW_EXTRA[who] = max(
                                ELBOW_EXTRA[who],
                                (elbow - elbow0 - own @ elbow_given[who][k]).length,
                            )
                        if given is not None:
                            LIFT_EXTRA[who] = max(LIFT_EXTRA[who], (wrist - smooth_at).length)
                        out_most[who] = max(out_most[who], (wrist - start).length)
                        lift = frame.inverted() @ (wrist - start)
                        found[who].append(lift)
                        if who in last and (lift - last[who]).length > LIFT_JUMP:
                            jumps.append((poses["u0"] + k / spc, who, (lift - last[who]).length))
                        last[who] = lift
                        targets[side] = wrist
                    grip_kept = None
                    if held is not None:
                        grip_kept = {r: held[(r, s)][k] for r, s in GRIP_HANDS}
                    join_hands(
                        lead,
                        lp,
                        lf,
                        lt,
                        le,
                        foll,
                        fp,
                        ff,
                        ft,
                        fe,
                        GRIP_KEPT["choice"],
                        grip_kept,
                        hands["grip"],
                        k,
                    )
                    # His, then hers, as long as either moves: each arm's second look moves the
                    # other's surface (his last look put his shirt 0.6 cm into her upper arm in
                    # molinete_right when the order was his, hers, his).
                    for _ in range(RECHECK_ROUNDS):
                        looks = [
                            recheck_arm(
                                k, posed, who, None if held is None else held[resting_hand(who)][k]
                            )
                            for who in ("his", "her")
                        ]
                        if not any(looks):
                            break
                    for who in RESTING:  # 17.19, 4d: the palm's roll pose_hand gave, as keyed
                        role, side = RESTING[who]
                        hands["roll"][who].append(math.degrees(dancers[role].rolls.get(side, 0.0)))
                    for role, s in HANDS:  # 17.18: the curls as keyed, and what a given one needed
                        hands["curls"][(role, s)].append(dict(dancers[role].curls[s]))
                        hands["extra"][(role, s)].append(dict(dancers[role].extra[s]))
                    if HER_LIE:  # 20.13 item 23, step 9: her fingers turn at most so fast
                        if k == 0:
                            HER_FINGER_PREV.clear()
                        finger_slew(fp, foll.parent, HER_FINGER_PREV, math.radians(HER_FINGER_STEP))
                    STEP10B[k] = step10b_at(lead, lp, foll, fp)  # 20.13 item 23, step 10b
                    contacts.add(k, dancers, {"leader": lp, "follower": fp})
                    lead.key(lp, k)
                    foll.key(fp, k)
                    if recorder is not None and k % ANIM_STEP == 0:
                        recorder.add("leader", lead, lp)
                        recorder.add("follower", foll, fp)
                return found, out_most, jumps, elbow_found, hands

            # 17.21 A2: the grip's candidate found per sample, one kept for the clip.
            excess = []
            for k, posed in enumerate(stored):
                lp, lf, fp, ff = posed[:4]
                lt, ft, le, fe = originals[k]
                excess.append(grip_excess(lead, lp, lf, lt, le, foll, fp, ff, ft, fe))
            kept, free, most, taken = grip_choice(excess)
            GRIP_KEPT.update(choice=kept, free=free, most=most, taken=taken, samples=len(excess))
            GRIP_EXCESS[0] = most
            laid_at = time.monotonic()
            found, out_most, jumps, elbow_found, hands = lay(None)
            LAYINGS.append((PLACE_TRY[0], "the first (17.18)", time.monotonic() - laid_at))
            for who in RESTING:  # 17.19 C and D, from the first laying
                print("NOTE " + nine_report(HAND_NAMES[resting_hand(who)], hands["nine"][who]))
                # 17.19, 4d's print: the laid palm's and fingers' turn, in the partner's frame,
                # before and after steady_hold; per bake sample and per anim sample.
                parts = []
                for when in ("laid", "held"):
                    for i, what in enumerate(("palm", "fingers")):
                        series = [v[i] for v in hands[when][who]]
                        big, _, _, _ = direction_moves(series, 1)
                        a_big, a_k, a_share, a_backs = direction_moves(series, ANIM_STEP)
                        parts.append(
                            f"{what} {'before' if when == 'laid' else 'after'} steady_hold "
                            f"{big:.1f} a sample, {a_big:.1f} an anim sample (@ "
                            f"{poses['u0'] + a_k / spc:.2f}), over 2 in {a_share * 100:.0f} %, "
                            f"there and back {a_backs}"
                        )
                roll = hands["roll"][who][::ANIM_STEP]
                d = [b - a for a, b in zip(roll, roll[1:], strict=False)]
                backs = sum(
                    1
                    for i in range(len(d) - 1)
                    if abs(d[i]) >= 2.0 and abs(roll[i + 2] - roll[i]) <= abs(d[i]) / 2
                )
                parts.append(
                    f"the palm's roll as keyed {min(roll, default=0):.0f} to "
                    f"{max(roll, default=0):.0f}"
                    f", up to {max((abs(x) for x in d), default=0):.1f} an anim sample, "
                    f"there and back {backs}"
                )
                name = HAND_NAMES[resting_hand(who)]
                print(f"NOTE laid target (17.19 4d) {name}: " + "; ".join(parts))
            for line in grip_report(hands["grip"]) if hands["grip"] else ():
                print("NOTE " + line)
            before = len(jumps)

            elbow_most = {
                who: max((v.length for v in moves), default=0.0)
                for who, moves in elbow_found.items()
            }
            smoothed = bool(jumps or any(elbow_most.values()))
            lift_given, elbow_given = found, elbow_found  # as the first laying left them
            # 17.24 item 5: a lift's size does not come down for less than LIFT_HOLD, and its
            # direction is the mean over the same span (17.15 had a quarter count either side).
            lift_hold = round(LIFT_HOLD * spc)
            lift_around = lift_hold // 2
            if smoothed:
                # 17.15: a vector, at its own speed.
                lift_given = {
                    who: lift_envelope(found[who], lift_speed / spc, lift_around, hold=lift_hold)
                    for who in RESTING
                }
                elbow_given = {
                    who: elbow_envelope(elbow_found[who], lift_speed / spc, round(spc / 4))
                    for who in RESTING
                }
            # SOLVER 17.18: the first laying's curls are a measurement; each hand keeps the least
            # over its window, and the clip is laid again with the fingers given (always: at the
            # smoothed lift and elbow where those moved, else where the first laying left them).
            # Where a finger had to open further, that is taken off what was found and the clip is
            # laid a third time, once. What the first laying keyed, recorded and measured is
            # replaced.
            curl_found = hands["curls"]
            first_found = {h: [dict(c) for c in curl_found[h]] for h in HANDS}
            # 20.13, item 6: the second laying finds how far the fingers close onto the partner
            # with the curls held; where any did, the clip is laid once more with that closing
            # kept within CURL_SPEED (closing_given), as 17.18 keeps the curls.
            CLOSE_GIVEN.clear()
            CLOSE_KNUCKLES.clear()
            CLOSE_LET.clear()
            CLOSE_MODE[0] = "search"
            windows = {}
            for h in HANDS:
                who = next((w for w in RESTING if resting_hand(w) == h), None)
                windows[h] = curl_window(None if who is None else hands["home"][who], spc)
            step = CURL_SPEED / spc
            # 17.19, 4d: the layings after the first are given the first's laid target, its mean
            # over HOLD_AROUND either side, and do not lay the palm again.
            around = round(HOLD_AROUND * spc)
            target_mean = {who: mean_targets(hands["target"][who], around) for who in RESTING}

            def keep_all(found_: dict) -> dict:
                return {h: keep_curls(found_[h], windows[h][0], step) for h in HANDS}

            held = keep_all(curl_found)
            extras: list[dict] = []
            # 17.24: where a hand's lift still steps more than LIFT_JUMP after a laying with the
            # lift given, the smooth lift is made again from the lifts that laying found (the smooth
            # lift plus what its last step added) and the clip is laid once more; LIFT_RELAYS times
            # at most. The fingers' third laying (17.18) is still once, after the second.
            relaid: list[tuple[int, list[str], int]] = []  # (laying, the hands, jumps before)
            seats: list = []  # 20.13 item 23, step 7d (seat_rows), with --trace
            curls_again = True
            # 20.13 item 23, step 9: with her lift held to 1 cm her fingers may press in again after
            # 17.18's curls are held; they are held once more from what that laying opened.
            curls_left = 2 if HER_LIE else 1
            laying = 2
            why = ["17.18's curls held", "item 6's closing searched"]  # 20.13, item 9
            while True:
                laid_at = time.monotonic()
                contacts = Contacts(spc, poses["u0"], gate=clear_solve, keep_all=clear_solve)
                if recorder is not None:
                    recorder.__init__()
                LIFT_EXTRA.update(his=0.0, her=0.0)
                ELBOW_EXTRA.update(his=0.0, her=0.0)
                RECHECKED.update(his=0, her=0)  # the last laying's
                given_now = lift_given
                laid_now = lay(lift_given, elbow_given, held, target_mean)
                lift_found, out_most, jumps, _, laid = laid_now
                LAYINGS.append((PLACE_TRY[0], " and ".join(why), time.monotonic() - laid_at))
                if trace:
                    seats.append(
                        (laying, given_now, lift_found, dict(LIFT_WHY), held, laid["extra"])
                    )
                if place_moved is not None and laying == 2:
                    DECIDED.append(place_moved(contacts))  # 20.13, item 9
                    if DECIDED[0]:
                        return contacts
                extras.append(laid["extra"])
                needed = curls_again and any(e for h in HANDS for e in laid["extra"][h])
                stepping = jumpy_hands(jumps)
                again = bool(stepping) and len(relaid) < LIFT_RELAYS
                close_next = CLOSE_MODE[0] == "search" and bool(CLOSED)
                if close_next:  # 20.13, item 6
                    CLOSE_NEED.clear()
                    CLOSE_NEED.update({key: dict(v) for key, v in CLOSED.items()})
                    CLOSE_BOUND.clear()
                    CLOSE_BOUND.update({key: dict(v) for key, v in CLOSE_COULD.items()})
                    CLOSE_MODE[0] = "given"
                elif CLOSE_MODE[0] == "given" and len(CLOSE_LET) < CLOSE_LETS:
                    # Item 8: a finger that opened back from a press is let off within CURL_SPEED.
                    let = let_off(CLOSE_GIVEN, CLOSED, CLOSE_NEED, CLOSE_BOUND)
                    if let:
                        CLOSE_LET.append(let)
                        close_next = True
                if not (needed or again or close_next):
                    break
                why = laying_why(needed, again, close_next, CLOSE_LET)
                if needed:
                    for h in HANDS:
                        for k, e in enumerate(laid["extra"][h]):
                            for joint, d in e.items():
                                curl_found[h][k][joint] = min(
                                    curl_found[h][k][joint], held[h][k][joint] - d
                                )
                    held = keep_all(curl_found)
                    curls_left -= 1
                    curls_again = curls_left > 0
                if CLOSE_MODE[0] == "given" and (close_next or needed):
                    # Items 6 and 8: the closing on the knuckles as now held, the two together
                    # within CURL_SPEED.
                    CLOSE_KNUCKLES.clear()
                    CLOSE_KNUCKLES.update(knuckle_curls(held))
                    CLOSE_GIVEN.clear()
                    CLOSE_GIVEN.update(
                        closing_given(CLOSE_NEED, CLOSE_BOUND, n, step, CLOSE_KNUCKLES)
                    )
                if again:
                    lift_given = relift(
                        lift_given, lift_found, stepping, lift_speed / spc, lift_around, lift_hold
                    )
                    relaid.append((laying, sorted(stepping), len(jumps)))
                laying += 1
            if relaid:
                print(
                    f"NOTE the lift made again from the last laying's (17.24): {len(relaid)} more "
                    "layings ("
                    + "; ".join(
                        f"after laying {at}, {' and '.join(w)}, {j} jumps" for at, w, j in relaid
                    )
                    + f"); {laying} layings in all, {len(jumps)} jumps left"
                )
            if jumps and relaid:
                # 17.24: back to Fable with the lifts per sample round the worst jump: the smooth
                # lift given and the lift found (cm), the step from the sample before (cm) and the
                # found lift's turn (deg), his track's t and swing, and what the last step lifted
                # the wrist out of (part, her mesh, cm deep).
                count, who, _ = max(jumps, key=lambda j: j[2])
                k0 = round((count - poses["u0"]) * spc)
                rows = []
                for k in range(max(1, k0 - 4), min(n, k0 + 4)):
                    a, b = lift_found[who][k - 1], lift_found[who][k]
                    turn = math.degrees(a.angle(b, 0.0)) if a.length and b.length else 0.0
                    rows.append(
                        f"{k} ({poses['u0'] + k / spc:.2f}) given "
                        f"{given_now[who][k].length * 100:.2f}"
                        f" found {b.length * 100:.2f} step {(b - a).length * 100:.2f} turn "
                        f"{turn:.0f}"
                        f" t {paths[who][0][k]:+.2f} phi {math.degrees(paths[who][1][k]):+.0f}"
                        f" [{', '.join(LIFT_WHY.get((who, k), [])) or '-'}]"
                    )
                print(f"NOTE the lift round the worst jump left (17.24), {who}: " + "; ".join(rows))
            for who in RESTING if trace else ():  # 20.13 item 23, step 7d
                seat = seat_rows(seats, who, resting_hand(who), poses["u0"], spc, n)
                if seat is not None:
                    joint, most, at, rows = seat
                    print(
                        f"NOTE trace, the seat of {HAND_NAMES[resting_hand(who)]} round the "
                        f"largest opening the last laying left (20.13 item 23, step 7d; {joint} "
                        f"{most:.0f} deg at {at:.2f}; item 3's try {PLACE_TRY[0]}): "
                        + " | ".join(
                            f"{k} ({c:.2f}) t {paths[who][0][k]:+.2f} phi "
                            f"{math.degrees(paths[who][1][k]):+.0f}: " + "; ".join(parts)
                            for k, c, parts in rows
                        )
                    )
            for h in HANDS:
                for line in curl_report(
                    HAND_NAMES[h],
                    first_found[h],
                    held[h],
                    [e[h] for e in extras],
                    windows[h],
                    spc,
                    poses["u0"],
                ):
                    print("NOTE " + line)
            if smoothed:
                print(
                    "NOTE the elbows moved out of the partner up to his "
                    f"{elbow_most['his'] * 100:.1f}"
                    f" cm, hers {elbow_most['her'] * 100:.1f} cm, smoothed over the clip and laid "
                    f"again; the last step added past that up to his "
                    f"{ELBOW_EXTRA['his'] * 100:.1f} cm, hers {ELBOW_EXTRA['her'] * 100:.1f} cm; "
                    f"at the second look his elbow moved in {RECHECKED['his']} samples, hers in "
                    f"{RECHECKED['her']}; the wrists were asked to bend up to his "
                    f"{math.degrees(lead.bend_most.get(RESTING['his'][1], 0.0)):.0f}, hers "
                    f"{math.degrees(foll.bend_most.get(RESTING['her'][1], 0.0)):.0f} degrees"
                )
            LIFT_JUMPS[:] = jumps
            if HIS_WRIST:
                # 17.16, item 0: what makes his wrist's largest asked bend, beside the square pose;
                # and where the rule turned his laid fingers.
                worst = max(HIS_WRIST, key=lambda k: HIS_WRIST[k][0])
                acted = sorted(k for k, terms in HIS_WRIST.items() if terms[5])

                def at(k: int) -> str:
                    return at_terms(k, HIS_WRIST[k])

                def at_terms(k: int, terms: tuple) -> str:
                    e, d, m, psi = terms[1:5]
                    return (
                        f"count {poses['u0'] + k / spc:.2f}, sample {k}: bend asked "
                        f"{math.degrees(terms[0]):.0f}, e {math.degrees(e):.0f}, D "
                        f"{math.degrees(d):+.0f}, psi {math.degrees(psi):+.0f}, m {m:.2f}, t "
                        f"{paths['his'][0][k]:+.2f}, phi {math.degrees(paths['his'][1][k]):+.0f} "
                        "deg"
                    )

                def longest(ks: set) -> tuple[int, int]:
                    """The longest run of consecutive samples in ``ks``: (its first, its length)."""
                    best, first = (0, 0), None
                    for k in range(n + 1):
                        if k in ks and first is None:
                            first = k
                        elif k not in ks and first is not None:
                            best = max(best, (k - first, first))
                            first = None
                    return best[1], best[0]

                his_most = wrist_most(*RESTING_HIS)
                steep = {k for k, terms in HIS_WRIST.items() if terms[1] > his_most}
                thin = {k for k, terms in HIS_WRIST.items() if terms[3] < WISH_FULL}
                steep_at, steep_run = longest(steep)
                thin_at, thin_run = longest(thin)
                print(
                    "NOTE his wrist (17.16): "
                    + "; ".join(
                        f"{what} ({at(k)})"
                        for what, k in (("square pose", 0), ("largest bend", worst))
                        if k in HIS_WRIST
                    )
                )
                for k in sorted(HIS_LAST):
                    off = tip_off(
                        [(row[4], row[3]) for row in contacts.keep.get(k, {}).get("his", [])],
                        FINGER_RADIUS["leader"],
                        ON_FINGERS[0],
                        PALM_ON,
                    )
                    print(
                        f"NOTE trace his wrist (17.16) {at_terms(k, HIS_LAST[k])}; "
                        f"{'turned' if HIS_LAST[k][5] else 'as laid'}, the fingers "
                        f"{math.degrees(HIS_LAST[k][6]):.0f} deg from the palm, roll "
                        f"{math.degrees(HIS_LAST[k][7]):+.0f} deg"
                        + ("" if off is None else f", fingertip off {off * 100:.1f} cm (20.13)")
                    )
                print(
                    f"NOTE his wrist (17.16): the rule turned his laid fingers in {len(acted)} "
                    f"samples" + (f" (the first: {at(acted[0])})" if acted else "") + "; his "
                    f"forearm's elevation up to "
                    f"{max(math.degrees(t[1]) for t in HIS_WRIST.values()):.0f} deg, over "
                    f"{math.degrees(his_most):.0f} in {len(steep)} samples (longest "
                    f"{steep_run / spc:.2f} counts"
                    + (f", from {at(steep_at)}" if steep_run else "")
                    + f"); m down to {min(t[3] for t in HIS_WRIST.values()):.2f}, under "
                    f"{WISH_FULL} in {len(thin)} samples (longest {thin_run / spc:.2f} counts"
                    + (f", from {at(thin_at)}" if thin_run else "")
                    + f"); past {math.degrees(WRIST_POLE):.0f} (the turn kept) in {len(POLE_HELD)} "
                    f"samples; the wrists asked to bend up to his "
                    f"{math.degrees(lead.bend_most.get(RESTING['his'][1], 0.0)):.0f}, hers "
                    f"{math.degrees(foll.bend_most.get(RESTING['her'][1], 0.0)):.0f} degrees"
                )
            print(
                "NOTE hands laid on the posed meshes (17.13): "
                f"{time.monotonic() - began - arms:.0f} s "
                f"(the bodies and arms {arms:.0f} s); the wrist moved out of the partner up to his "
                f"{out_most['his'] * 100:.1f} cm, hers {out_most['her'] * 100:.1f} cm"
                + (
                    f"; the lift jumped more than {LIFT_JUMP * 100:.0f} cm {before} times, "
                    "smoothed "
                    "over the clip and the hands laid again (17.15); the last step added past the "
                    f"smooth lift up to his {LIFT_EXTRA['his'] * 100:.1f} cm, hers "
                    f"{LIFT_EXTRA['her'] * 100:.1f} cm"
                    if before
                    else ""
                )
            )
        return contacts

    gap = round(spc / 2)  # samples: turned samples closer than this are one run
    runs: list[dict] = []
    room_now: list = [False]  # step 8: his room taken at the first try, and the room
    HIS_ROOM_SCAN.clear()
    LAYINGS.clear()
    line = ""  # arms_and_hands' nonlocal

    def place_moved(contacts: Contacts) -> bool:
        """20.13, items 3 and 17: scores this try's ways from ``contacts`` and moves each run to
        its next way or its best; whether any moved (another try is laid). A run his elbow would
        swing for on the first try is laid with his elbow first and item 3's places, then with
        item 3's places alone, and keeps the way that leaves fewer samples turned."""
        turned = sorted(k for k, v in HIS_TURNED.items() if v[0]) if clear_solve else []
        tips = {  # 20.13, item 3: his fingertip off her per sample, as Contacts reads it
            k: tip_off(
                [(row[4], row[3]) for row in v["his"]],
                FINGER_RADIUS["leader"],
                ON_FINGERS[0],
                PALM_ON,
            )
            for k, v in contacts.keep.items()
            if "his" in v
        }
        tips = {k: v for k, v in tips.items() if v is not None}
        if his_try == 0:
            ELBOW_FIRST.clear()
            if clear_solve:
                ELBOW_FIRST.update(ELBOW_NEED)  # item 17: at the table's places
                # 20.13 item 23, step 8: where her arm is what turns his wrist, his room; the
                # next laying's scan there finds his elbow's swing without her arm.
                cured = {k for k, v in ELBOW_NEED.items() if v[2] <= WRIST_REST}  # (i)
                room = his_room(turned, his_t0, his_phi0, cured)
                if room is not None:
                    room_now[:] = [True, room]
                    inside = {k for a, b in room["rooms"] for k in range(a, b + 1)}
                    HIS_ROOM_SCAN.update(inside)
                    turned = [k for k in turned if k not in inside]
            runs[:] = [
                {
                    "lo": run[0],
                    "hi": run[-1],
                    "at": 0,
                    "states": run_states(
                        bool(run_elbow(run[0], run[-1], gap, ELBOW_FIRST)), HIS_PLACE_TRIES
                    ),
                    "scores": {},
                    "places": place_candidates(
                        sum(his_t0[k] for k in run) / len(run), HIS_PLACE_STEP, -1.0, HIS_T_MOST
                    ),
                }
                for run in sample_runs(turned, gap)
            ]
        elif his_try == 1 and room_now[0]:
            # Step 8: the swing his scan found in his room, eased as item 17's, and her path
            # read again against his arm with it.
            room = room_now[1]
            need = [
                ELBOW_NEED[k][0] if k in HIS_ROOM_SCAN and k in ELBOW_NEED else 0.0
                for k in range(n)
            ]
            add = elbow_shift(need, max(int(round(CLEAR_SMOOTH * spc / 2)), 0))
            before = list(his_phi0)
            for k in range(n):
                if any(a - gap <= k <= b + gap for a, b in room["rooms"]):
                    his_phi0[k] += add[k]
            short_ = [
                k
                for k in sorted(HIS_ROOM_SCAN)
                if k in ELBOW_NEED and ELBOW_NEED[k][2] > WRIST_REST
            ]
            print(
                f"NOTE his room (20.13, item 23, step 8): his scan without her arm at "
                f"{sum(1 for k in HIS_ROOM_SCAN if k in ELBOW_NEED)} turned samples, swings "
                f"{math.degrees(min(need)):+.0f} to {math.degrees(max(need)):+.0f} deg; his "
                f"forearm still over WRIST_REST at {len(short_)}"
                + (
                    ": " + ", ".join(f"{poses['u0'] + k / spc:.2f}" for k in short_)
                    if short_
                    else ""
                ),
                file=PENDING_OUT[0] if PENDING_OUT else sys.stdout,
            )
            paths["her"] = her_room(room["rooms"], room["runs"], his_t0, his_phi0, before)
            turned = [k for k in turned if k not in HIS_ROOM_SCAN]
        outside = runs_scored(runs, turned, tips, gap, FINGER_OFF)
        scored = runs_text(runs, outside, spc, poses["u0"])
        settled = all(r.get("settled") for r in runs)
        moved = runs_next(runs, TIP_EQUAL) or (his_try < 2 and room_now[0])
        if moved and not settled and all(r.get("settled") for r in runs):
            his_moves.append(f"try {his_try + 1}: {scored}; each run at its best place")
        elif runs:
            his_moves.append(f"try {his_try + 1}: {scored}")
        return moved

    his_phi0 = list(paths["his"][1]) if clear_solve else []
    # item 17: the table's place, then each way twice with his elbow first, then item 3's places
    # alone twice, then the best
    for his_try in range(2 * HIS_PLACE_TRIES + 3):
        PLACE_TRY[0] = his_try + 1
        PENDING_OUT[:] = [sys.stdout, io.StringIO()]
        sys.stdout = PENDING_OUT[1]
        # 20.13, item 9: item 3's places are scored on the laying that searches item 6's closing;
        # a try that moves them ends there, and only the try that keeps them is laid on.
        DECIDED.clear()
        contacts = arms_and_hands(place_moved)
        sys.stdout, said = PENDING_OUT
        PENDING_OUT.clear()
        moved = DECIDED[0] if DECIDED else place_moved(contacts)
        if not moved:
            sys.stdout.write(said.getvalue())
            break
        put_back_counts(counts_before, lead, foll, short)
        for r in runs:
            i = r["states"][r["at"]][1]
            for k in range(r["lo"], r["hi"] + 1):
                place_need[k] = r["places"][i] - his_t0[k] if i >= 0 else 0.0
        shift = place_shift(place_need, *PLACE_RATES)
        places = [min(max(t + s, -1.0), HIS_T_MOST) for t, s in zip(his_t0, shift, strict=True)]
        need = elbow_needs(runs, gap, ELBOW_FIRST, n)  # item 17: his elbow first, where kept
        if any(need):
            add = elbow_shift(need, max(int(round(CLEAR_SMOOTH * spc / 2)), 0))
            paths["his"] = (places, [p + a for p, a in zip(his_phi0, add, strict=True)])
        else:
            paths["his"] = (places, list(his_phi0))
    if clear_solve:
        print(his_place_note(his_moves, his_t0, paths["his"][0], spc, poses["u0"]))
        print(
            elbow_note(
                elbow_kept(runs, gap, ELBOW_FIRST, spc, poses["u0"]),
                ELBOW_NEED,
                sorted(k for k, v in HIS_TURNED.items() if v[0]),
                spc,
                poses["u0"],
            )
        )
    print(closed_note(CLOSED, n, spc, poses["u0"], tuple(CLOSE_LET), CLOSE_KNUCKLES))
    print(layings_note(LAYINGS))
    if HER_LIE and HER_HEADING and HER_TRACK_AT:  # 20.13 item 23, step 9 as baked
        ks_ = sorted(set(HER_HEADING) & set(HER_TRACK_AT))
        r_ = lie_summary(
            [HER_HEADING[k] for k in ks_], [HER_TRACK_AT[k][0] for k in ks_], ANIM_STEP, HER_SWING
        )
        print(
            f"NOTE her lie as baked (20.13, item 23, step 9): her fingers' heading against her "
            f"track on his surface within {HER_HEADING_LINES[0]:.0f} deg of the square pose's "
            f"in {r_['within'] * 100:.0f} % of the samples, at most {r_['most']:.1f} deg (count "
            f"{poses['u0'] + ks_[r_['most_at']] / spc:.2f}), changing at most {r_['step']:.1f} "
            f"deg an anim sample; her slide along her track at most {r_['slide'] * 100:.1f} cm "
            f"from home, {r_['turns']} turns (a turn from {HER_SWING * 100:.1f} cm)"
        )
    if STEP10B:  # 20.13 item 23, step 10b
        b_ = step10b_lines([STEP10B[k] for k in sorted(STEP10B)], spc, HER_SWING)
        print(
            f"NOTE step 10b (20.13 item 23): her palm's centre {b_['home'] * 100:.1f} cm from the "
            f"top of his shoulder at the square pose (<= {S10B_HOME * 100:.0f}); her fingertips "
            f"behind it {b_['behind'] * 100:.1f} cm (>= {S10B_BEHIND * 100:.0f}), nearer his "
            f"spine {b_['spine'] * 100:.1f} (>= {S10B_SPINE * 100:.0f}), behind his shoulder "
            f"joint {b_['joint'] * 100:.1f} (>= {S10B_JOINT * 100:.0f}), off him "
            f"{b_['off'] * 100:.1f} (<= {FINGER_OFF * 100:.0f}); her elbow over her shoulder "
            f"{b_['elbow0'] * 100:+.1f} cm at the square pose (<= {S10B_ELBOW[0] * 100:.0f}), "
            f"{b_['elbow'] * 100:+.1f} at the most (<= {S10B_ELBOW[1] * 100:.0f}), her upper arm "
            f"{b_['upper0']:.0f} deg from straight down (<= {S10B_UPPER:.0f}), her forearm "
            f"falling {b_['fall']:+.0f} deg at the most (<= {S10B_FALL:.0f}); the slide "
            f"{b_['slide'] * 100:.1f} cm from home (<= {S10B_SLIDE[0] * 100:.0f}), "
            f"{b_['per_count'] * 100:.1f} a count, {b_['turns']} turns, toward his neck as the "
            f"chests close by {b_['follows']:+.2f} (correlation); her palm's centre "
            f"{b_['neck'] * 100:.1f} cm from the side of his neck at the least (>= "
            f"{S10B_NECK * 100:.0f}); "
            + ("all pass" if not b_["fail"] else "FAIL " + ", ".join(b_["fail"]))
        )
    if HER_LIE:  # 20.13 item 23, step 9
        cut = sorted(HER_LIFT_CUT)
        print(
            f"NOTE her lie (20.13, item 23, step 9): held at pitch "
            f"{math.degrees(HER_LIE_REF[0]) if HER_LIE_REF else 0.0:+.0f}, heading "
            f"{math.degrees(HER_LIE_REF[1]) if HER_LIE_REF else 0.0:+.0f} deg; her lift held "
            f"to {HER_LIFT_MOST * 100:.0f} cm at {len(cut)} samples"
            + (
                "; the most wanted at "
                + "; ".join(
                    f"{poses['u0'] + k / spc:.2f} {HER_LIFT_CUT[k] * 100:.1f} cm: the first "
                    f"laying lifted it out of {HER_STAGES.get(k, {}).get('why1') or '-'}"
                    for k in sorted(cut, key=lambda k: -HER_LIFT_CUT[k])[:3]
                )
                if cut
                else ""
            )
            + (
                " ("
                + ", ".join(
                    f"{poses['u0'] + k / spc:.2f} {HER_LIFT_CUT[k] * 100:.1f}" for k in cut[:12]
                )
                + "); that comes back to Fable"
                if cut
                else ""
            )
        )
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
    CONTACTS["now"] = contacts  # reported by main(), after the posed mesh is measured (17.12)
    if GRIP_KEPT:
        g = GRIP_KEPT
        yaw, tilt, shelf, roll = g["choice"]
        print(
            f"NOTE the grip (17.15, 17.21): kept plane {yaw:+d}, tilt {tilt}, shelf {shelf}, roll "
            f"{roll:+d} deg for the clip (the samples took {g['taken']} candidates); no excess "
            f"at its wrists in {g['free']} of {g['samples']} samples, the fingers past their "
            f"wrists' reach up to {math.degrees(g['most']):.1f} deg; her palm off the shared "
            f"plane up to {math.degrees(GRIP_PLANE_LEFT[0]):.0f} deg; palm in palm after parting "
            f"up to {GRIP_APART_SHORT[0] * 100:.2f} cm"
        )
    if FINGERS_OPEN_SHORT:
        # 20.11, item 12: the warning counts the hands as keyed; the tries the last step
        # lifted the wrist from, and the layings before the last, are only printed.
        kept = collections.Counter(j for joints in FINGERS_SHORT_KEPT.values() for j in joints)
        print(
            "NOTE finger joints still inside after opening 15 degrees in all the tries of every "
            "laying: " + ", ".join(f"{k} x{v}" for k, v in FINGERS_OPEN_SHORT.most_common(8))
        )
        if kept:
            print(
                "NOTE warn: finger joints still inside after opening 15 degrees as keyed (the "
                "palm laid wrong, 17.11): " + ", ".join(f"{k} x{v}" for k, v in kept.most_common(8))
            )
        else:
            print(
                "NOTE finger joints still inside after opening 15 degrees as keyed: none, in "
                f"{len(FINGERS_SHORT_KEPT)} hands laid"
            )
    if THUMB_SEEN:
        print(
            "NOTE thumbs laid toward the index: "
            + ", ".join(f"{k} x{v}" for k, v in THUMB_SEEN.most_common(8))
        )
    if not clear_solve:
        print(
            "NOTE the bake moved, up to: her hand up "
            f"{moved['lift']:.2f} m, her elbow forward {moved['front']:.2f} m, "
            f"his elbow out {moved['out']:.2f} m, his hand round her back "
            f"{math.degrees(moved['wrap']):.0f} deg"
        )
    for who, name in (("his", "his right"), ("her", "her left")) if clear_solve else ():
        t, phi = paths[who]
        off_wish = max((abs(a - g[who]) for a, g in zip(t, gives, strict=True)), default=0.0)
        h = max((v.length for v in lifts[who]), default=0.0)
        print(
            f"NOTE clear solve, {name} arm: the table clear at {table[f'{who} clear'] * 100:.0f} % "
            f"of its path; the hand off its wished place on the track by up to {off_wish:.2f}, "
            f"the elbow swung up to {max((abs(math.degrees(p)) for p in phi), default=0):.0f} "
            f"deg, the hand lifted up to {h * 100:.1f} cm"
        )
    print(
        f"NOTE his right hand goes on round her back toward her flank up to "
        f"{short.get('slide', 0):.3f} m (20.11, out of reach where wished); off her back up to "
        f"{max(short.get('off_back', 0), 0):.3f} m"
    )
    if short.get("off_back", 0) > ON_BACK:
        print(
            f"NOTE warn: his right hand leaves her back by up to {short['off_back']:.3f} m "
            f"(more than {ON_BACK:.2f}; out of reach even at her flank)"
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
SHOE_UNDER = 0.003  # m: SOLVER 18.4, 1: no shoe vertex lower than this under the floor
SHOE_FLOOR: dict = {}  # role -> the lowest shoe vertex, for the anim file


SHOE_TIPPED = math.radians(10)  # a foot this far heel-up is tipped
TOE_BEND_MOST = math.radians(70)  # the toes bend up at the ball no further than this
TOE_SOLE = 0.012  # m: at rest, shoe vertices this low in front of the ball are its sole


TOE_FLAT_BAND = 0.01  # m: the toes lie flat while the ball is this low, at most
TOE_EASE = 6  # samples: the toes go from flat to rigid with the foot over this many, at least
# The toes' pitch over the floor changes by at most this from one sample to the next (at 30 a
# count, 16 degrees an anim sample; the toes of a sound clip turn up to about 10 in nineteen
# anim samples of twenty): they are kept up instead.
TOE_PITCH_RATE = math.radians(8)


def toe_flat(zs: list[float], k: int, band: float = TOE_FLAT_BAND, ease: int = TOE_EASE) -> float:
    """How flat on the floor the toes lie at sample ``k`` (1 flat, 0 rigid with the foot), from
    the ball's heights ``zs``: flat while the ball is down, eased over ``ease`` samples either
    side. Read from the height alone, the toes went from flat to the foot's pitch in one or two
    samples as the ball left the floor at 34 degrees of pitch (her toes 49 degrees in one sample
    in molinete_right)."""

    def raw(j: int) -> float:
        return max(0.0, min(1.0, 1.0 - zs[j] / band))

    lo, hi = max(0, k - ease), min(len(zs) - 1, k + ease)
    return max(raw(j) * (1.0 - abs(k - j) / (ease + 1)) for j in range(lo, hi + 1))


def toe_lift(pitches: list[float], k: int, own: float, rate: float = TOE_PITCH_RATE) -> float:
    """The toes' pitch at sample ``k`` (``own``, as posed) raised so that from sample to sample
    it changes by no more than ``rate``: the upper envelope of every sample's pitch
    (``pitches``) less ``rate`` for each sample away. The toes are only ever kept up, never
    lowered toward the floor: they come down later and go up earlier. Where the pitch changes
    slower than that, ``own``."""
    reach = math.ceil(math.pi / rate)
    lo, hi = max(0, k - reach), min(len(pitches) - 1, k + reach)
    return max([own] + [pitches[j] - rate * abs(k - j) for j in range(lo, hi + 1) if j != k])


def toe_pitch(toes: Matrix, lateral: Vector) -> float:
    """How far the toe bone points above the floor, radians, in the plane across the foot's
    ``lateral`` axis: ``toes_bent`` adds its angle to it."""
    along = toes.to_3x3() @ Vector((0.0, 1.0, 0.0))  # a bone points along its Y
    fwd = lateral.cross(UP)
    return math.atan2(along.dot(UP), along.dot(fwd))


def toe_need(toes: Matrix, sole: list, lateral: Vector) -> float:
    """How far ``toes`` (the posed toe bone) must turn up about its head and the foot's
    ``lateral`` axis, the least, to put every point of ``sole`` (in the bone's rest frame: the
    shoe's sole in front of the ball) at or above the floor: 0 if they are, at most
    TOE_BEND_MOST."""

    def low(angle: float) -> float:
        m = toes_bent(toes, lateral, angle)
        return min((m @ p).z for p in sole)

    if low(0.0) >= 0.0:
        return 0.0
    lo, hi = 0.0, TOE_BEND_MOST
    if low(hi) < 0.0:
        return hi
    for _ in range(16):
        mid = (lo + hi) / 2
        if low(mid) >= 0.0:
            hi = mid
        else:
            lo = mid
    return hi


def toes_bent(toes: Matrix, lateral: Vector, angle: float) -> Matrix:
    """``toes`` turned up by ``angle`` about its head and ``lateral``. Up is always the same way
    about ``lateral`` (UP x the foot's forward): a negative turn takes the front of the foot
    toward the instep. Asked of the sole instead, the way flipped where the toes point at the
    floor (a foot pitched 62 degrees in the cruzada), from 70 degrees one way to the other: 125
    to 166 degrees in one sample (cruzada, the molinetes)."""
    if angle == 0.0:
        return toes
    m = Matrix.Rotation(-angle, 4, lateral) @ toes
    m.translation = toes.translation
    return m


def shoe_lows(co, feet: dict, k: int) -> dict:
    """The lowest z of a shoe mesh's vertices (both shoes are one mesh) at sample ``k``, each
    vertex given to the nearer ball in plan, by the foot's state: {"flat"|"tipped": m}."""
    import numpy as np

    balls = {f: np.array(feet[f]["ball"][k][:2]) for f in ("LF", "RF")}
    near_left = np.linalg.norm(co[:, :2] - balls["LF"], axis=1) < np.linalg.norm(
        co[:, :2] - balls["RF"], axis=1
    )
    out: dict = {}
    for f, mine in (("LF", near_left), ("RF", ~near_left)):
        if not mine.any():
            continue
        z = float(co[mine, 2].min())
        kind = "tipped" if -feet[f]["pitch"][k] > SHOE_TIPPED else "flat"
        out[kind] = min(out.get(kind, math.inf), z)
    return out


def is_shoe(name: str) -> bool:
    """The shoes among a dancer's clothes (dancers.json: the last item, oxfords or booties)."""
    low = name.lower()
    return "shoe" in low or "bootie" in low


ARM_INTO = 0.02  # an embracing arm deeper than this in the partner, m (warning)
HEAD_INTO = 0.01  # a head (or her hair) inside the partner's head or body deeper than this, m
HEAD_EVERY = 6  # every sixth vertex of a head or hair is measured
# SOLVER 20.11, items 13 and 17 (ruled): no head nearer the partner than this anywhere, m
HEAD_NEAR = 0.02


def step_at(steps: list[dict], count: float) -> str:
    """The step a count falls in: the first of her steps landing at or after it."""
    for s in steps:
        if s["land"] >= count - 1e-6:
            return s["what"]
    return "after her last step"


def head_floor(near: list[tuple[float, float]]) -> tuple:
    """SOLVER 20.11, items 13 and 17: ``near``, per measured frame (count, depth of the head in
    the partner, m; negative: that far away). The nearest, (depth, count) or None; and the
    fault, (count, gap m) or None, where that is nearer than HEAD_NEAR (one tier, as ruled)."""
    nearest = max(((d, c) for c, d in near), default=None)
    fault = None
    if nearest is not None and -nearest[0] < HEAD_NEAR:
        fault = (nearest[1], -nearest[0])
    return nearest, fault


GRIP_READ_COUNTS = (2.0,)  # 20.13 item 25 (readout): the square pose (sample 0) and these counts
GRIP_HAND = {"leader": "l", "follower": "r"}


def palm_centre(posed: dict, s: str) -> Vector:
    """The palm's centre: the mean of the wrist and the four knuckles (the fingers' 01 heads)."""
    pts = [posed[f"hand_{s}"].translation] + [posed[f"{f}_01_{s}"].translation for f in FINGERS]
    return sum(pts, Vector()) / len(pts)


def finger_tips(d, posed: dict, s: str) -> list[Vector]:
    """The thumb's and the four fingers' tips as posed (the last bone's tail)."""
    tips = []
    for f in ("thumb",) + FINGERS:
        last = f"{f}_03_{s}"
        length = (d.tail[last] - d.head_rest(last)).length
        tips.append(posed[last].translation + posed[last].to_3x3().col[1].normalized() * length)
    return tips


def finger_rows(d, posed: dict, s: str, joined: Vector) -> str:
    """Each finger's bend (its joints' angles summed from the hand, the thumb's from its first
    bone, degrees), its tip over the hand's highest knuckle and from ``joined`` (cm), as
    'index 45/+1.2/6.0'."""
    knuckle = max(posed[f"{f}_01_{s}"].translation.z for f in FINGERS)
    cells = []
    for f in ("thumb",) + FINGERS:
        names = [f"hand_{s}"] + [f"{f}_0{j}_{s}" for j in (1, 2, 3)]
        axes = [posed[n].to_3x3().col[1].normalized() for n in names]
        joints = list(zip(axes[:-1], axes[1:], strict=True))[1 if f == "thumb" else 0 :]
        bend = sum(math.degrees(a.angle(b, 0.0)) for a, b in joints)
        last = names[-1]
        length = (d.tail[last] - d.head_rest(last)).length
        tip = posed[last].translation + axes[-1] * length
        cells.append(
            f"{f} {bend:.0f}/{(tip.z - knuckle) * 100:+.1f}/{(tip - joined).length * 100:.1f}"
        )
    return ", ".join(cells)


def chin_of(d, posed: dict, co) -> Vector:
    """Her or his chin: of the skin points on the face's middle line between 8.5 and 15 cm under
    the eyes at rest, the one furthest forward, carried by the head as posed."""
    delta = posed["head"] @ d.rest["head"].inverted()
    back = delta.inverted()
    e = d.eyes_rest
    best, chin = -math.inf, None
    for q in co:
        p = back @ Vector(q)
        if abs(p.x - e.x) < 0.015 and e.z - 0.15 < p.z < e.z - 0.085 and -p.y > best:
            best, chin = -p.y, p
    return delta @ chin if chin is not None else delta @ (e - Vector((0.0, 0.0, 0.11)))


def chest_middle(d, posed: dict) -> Vector:
    """The middle of the chest: halfway along spine_03 as posed."""
    m = posed["spine_03"]
    length = (d.tail["spine_03"] - d.head_rest("spine_03")).length
    return m.translation + m.to_3x3().col[1].normalized() * (length / 2)


def chest_gaps(dancers: dict, posed: dict, step: float = 0.002) -> tuple[float, float]:
    """20.13 item 23, step 10 corrected (readout): the middles of the two chests apart, and the
    fronts apart along the line between them (where it leaves his surface to where it enters
    hers, by each probe), m."""
    lead, foll = dancers["leader"], dancers["follower"]
    a, b = chest_middle(lead, posed["leader"]), chest_middle(foll, posed["follower"])
    span = (b - a).length
    n = max(int(span / step), 1)
    pts = [a + (b - a) * (i / n) for i in range(n + 1)]
    out_his = next((i for i, p in enumerate(pts) if lead.probe.signed(posed["leader"], p) > 0), n)
    in_hers = next(
        (i for i in range(n, -1, -1) if foll.probe.signed(posed["follower"], pts[i]) > 0), 0
    )
    return span, max(in_hers - out_his, 0) * span / n


def chest_nearest(dancers: dict, posed: dict, step: float = 0.002) -> tuple[float, float, dict]:
    """20.13 item 26 (readout): the fronts of the chests apart on the floor at the height where
    they are nearest (every 2 cm from her chest's middle less 12 cm to his plus 12), along the
    line between the pelvises; returns (gap m, that height over the floor m, each front ahead of
    its own pelvis m)."""
    lead, foll = dancers["leader"], dancers["follower"]
    a = posed["leader"]["pelvis"].translation.xy
    b = posed["follower"]["pelvis"].translation.xy
    u = (b - a).normalized()
    span = (b - a).length
    lo = chest_middle(foll, posed["follower"]).z - 0.12
    hi = chest_middle(lead, posed["leader"]).z + 0.12
    best = (math.inf, 0.0, {})
    z = lo
    while z <= hi:
        n = max(int(span / step), 1)
        pts = [Vector((*(a + u * (span * i / n)), z)) for i in range(n + 1)]
        his = [lead.probe.signed(posed["leader"], p) <= 0 for p in pts]
        hers = [foll.probe.signed(posed["follower"], p) <= 0 for p in pts]
        if any(his) and any(hers):
            front_his = max(i for i, x in enumerate(his) if x)
            front_hers = min(i for i, x in enumerate(hers) if x)
            gap = (front_hers - front_his) * span / n
            if gap < best[0]:
                ahead = {"leader": front_his * span / n, "follower": (n - front_hers) * span / n}
                best = (gap, z, ahead)
        z += 0.02
    return best


def chest_trace(
    dancers: dict, posed: dict, poses: dict, k: int, count: float, mids: float, fronts: float
) -> str:
    """SOLVER 20.13 item 26 (trace), at sample ``k``: the pelvises apart on the floor, each
    dancer's lean as posed (degrees, from the poses file), each chest's middle ahead of its own
    pelvis toward the partner (cm, on the floor), and the chests' middles and fronts apart."""
    pel = {r: posed[r]["pelvis"].translation.xy for r in dancers}
    line = pel["follower"] - pel["leader"]
    apart = line.length
    u = line / apart if apart > 1e-9 else line
    ahead = {
        "leader": (chest_middle(dancers["leader"], posed["leader"]).xy - pel["leader"]).dot(u),
        "follower": (chest_middle(dancers["follower"], posed["follower"]).xy - pel["follower"]).dot(
            -u
        ),
    }
    lean = {r: math.degrees(poses[r]["lean"][k]) if "lean" in poses[r] else 0.0 for r in dancers}
    return (
        f"{count:6.2f}: pelvises {apart * 100:.1f}; lean his {lean['leader']:.1f} hers "
        f"{lean['follower']:.1f} deg; chest middle ahead of its pelvis his "
        f"{ahead['leader'] * 100:+.1f} hers {ahead['follower'] * 100:+.1f}; middles "
        f"{mids * 100:.1f}, fronts {fronts * 100:.1f} (meshes)"
    )


def grip_readout(dancers: dict, posed: dict, skin: dict, count: float) -> None:
    """20.13 item 25 (readout): the joined point (the two palms' centres' mean) against her chin
    and eyes, its distance from each face's skin and from each chin, his left and her right
    elbow under it and each forearm's rise, her elbow off her shoulder, and every finger."""
    import numpy as np

    lead, foll = dancers["leader"], dancers["follower"]
    lp, fp = posed["leader"], posed["follower"]
    joined = (palm_centre(lp, "l") + palm_centre(fp, "r")) / 2
    eyes = {role: dancers[role].gaze(posed[role])[0] for role in dancers}
    chins = {role: chin_of(dancers[role], posed[role], skin[role]) for role in dancers}
    face = {
        role: float(np.linalg.norm(skin[role] - np.array(joined), axis=1).min()) for role in dancers
    }
    o, f, r = lead.chest(lp)
    span = eyes["follower"] - eyes["leader"]
    mid = (joined - eyes["leader"]).dot(span) / span.length_squared
    parts = []
    for role, s in GRIP_HAND.items():
        p = posed[role]
        elbow, hand = p[f"lowerarm_{s}"].translation, p[f"hand_{s}"].translation
        fore = hand - elbow
        rise = math.degrees(math.atan2(fore.z, fore.xy.length))
        parts.append(
            f"{role} elbow {(joined.z - elbow.z) * 100:.1f} cm under, forearm {rise:.0f} deg"
        )
    shoulder = foll.shoulder("right", fp)
    off = (fp["lowerarm_r"].translation - shoulder).xy.length
    d = joined - o
    print(
        f"NOTE grip readout (20.13 item 25) count {count:.2f}: joined point "
        f"{(joined.z - chins['follower'].z) * 100:+.1f} cm on her chin, "
        f"{(joined.z - eyes['follower'].z) * 100:+.1f} on her eyes; from his face "
        f"{face['leader'] * 100:.1f} cm (chin {(joined - chins['leader']).length * 100:.1f}), "
        f"from hers {face['follower'] * 100:.1f} "
        f"(chin {(joined - chins['follower']).length * 100:.1f}); "
        f"{d.dot(r) * 100:+.0f} right {d.dot(f) * 100:+.0f} fwd of his chest, {mid:.2f} of the "
        f"way from his eyes to hers; {'; '.join(parts)}; her elbow {off * 100:.1f} cm off her "
        f"shoulder across, {(shoulder.z - fp['lowerarm_r'].translation.z) * 100:.1f} under it"
    )

    def c(v: Vector) -> str:
        w = v - o
        return f"({w.dot(f) * 100:+.0f} fwd {-w.dot(r) * 100:+.0f} left {w.z * 100:+.0f} up)"

    tips = {
        role: max((t - joined).length for t in finger_tips(dancers[role], posed[role], s))
        for role, s in GRIP_HAND.items()
    }
    print(
        f"NOTE grip readout where, his chest's frame: joined {c(joined)}, his eyes "
        f"{c(eyes['leader'])}, his chin {c(chins['leader'])}, her eyes {c(eyes['follower'])}, "
        f"her chin {c(chins['follower'])}, her right shoulder {c(shoulder)}; fingertips from "
        f"the joined point at the most: his {tips['leader'] * 100:.1f} cm, hers "
        f"{tips['follower'] * 100:.1f}"
    )
    for role, s in GRIP_HAND.items():
        print(
            f"NOTE grip readout fingers {role} ({s}), bend deg/tip over knuckle/from joined cm: "
            + finger_rows(dancers[role], posed[role], s, joined)
        )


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


# SOLVER 20.13 item 25, the cup (fable-2013-23, -24): the joined hands' shape, checked on the
# posed bones at every sample (``cup_checks``).
CUP_TOGETHER = 0.006  # m: neighbouring fingers' middle segments, surface to surface, at most
CUP_BEND = {"leader": 90.0, "follower": 80.0}  # degrees, knuckle to tip, at least
CUP_STRAIGHT = 20.0  # degrees: no middle joint within this of straight
CUP_OVER_OTHER = 0.01  # m: no tip higher than the other hand's highest knuckle by more
CUP_OVER_OWN = 0.03  # m: ... nor than its own hand's highest knuckle by more
CUP_ON = 0.01  # m: the four fingertips within this of the back of the other hand
CUP_THUMB_ON = 0.015  # m: each thumb's pad within this of the other hand
CUP_TIPS = 0.07  # m: the eight fingertips within this of the joined point
CUP_THUMB_TIPS = 0.095  # m: the thumbs' tips within this
CUP_TALL, CUP_WIDE = 0.12, 0.125  # m: the bundle from behind_leader, at most (-24: 12.5 wide)
CUP_PRINT_COUNTS = (2.0,)  # printed in full at the square pose and these counts


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _angle(a, b) -> float:
    """Degrees between two vectors (plain tuples)."""
    na, nb = math.sqrt(_dot(a, a)), math.sqrt(_dot(b, b))
    if na < 1e-12 or nb < 1e-12:
        return 0.0
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b) / (na * nb)))))


def seg_seg(a0, a1, b0, b1) -> float:
    """The least distance between two segments (plain tuples), sampled finely enough for
    finger bones (2 mm)."""

    def at(p, q, t):
        return (p[0] + (q[0] - p[0]) * t, p[1] + (q[1] - p[1]) * t, p[2] + (q[2] - p[2]) * t)

    def point_seg(p, a, b):
        ab = _sub(b, a)
        n = _dot(ab, ab)
        t = 0.0 if n < 1e-18 else max(0.0, min(1.0, _dot(_sub(p, a), ab) / n))
        d = _sub(p, at(a, b, t))
        return math.sqrt(_dot(d, d))

    steps = 24
    return min(
        min(point_seg(at(a0, a1, i / steps), b0, b1) for i in range(steps + 1)),
        min(point_seg(at(b0, b1, i / steps), a0, a1) for i in range(steps + 1)),
    )


def seg_crosses_tri(p, q, a, b, c) -> bool:
    """Whether the segment p-q passes through the triangle a, b, c (Moller-Trumbore)."""
    d, e1, e2 = _sub(q, p), _sub(b, a), _sub(c, a)
    h = _cross(d, e2)
    det = _dot(e1, h)
    if abs(det) < 1e-14:
        return False
    s = _sub(p, a)
    u = _dot(s, h) / det
    if u < 0.0 or u > 1.0:
        return False
    qv = _cross(s, e1)
    v = _dot(d, qv) / det
    if v < 0.0 or u + v > 1.0:
        return False
    t = _dot(e2, qv) / det
    return 0.0 <= t <= 1.0


def cup_laced(strip_hand: dict, other: dict, fingers=("index", "middle", "ring", "pinky")) -> int:
    """20.13 item 25, check 2: how many bones of ``other``'s fingers and thumb pass through the
    strip between two neighbouring fingers of ``strip_hand`` (the strip: between their axes,
    bone by bone). A hand: finger -> [knuckle, 2nd joint, 3rd joint, tip]."""
    count = 0
    for f in ("thumb",) + tuple(fingers):
        pts = other[f]
        for j in range(3):
            p, q = pts[j], pts[j + 1]
            for fa, fb in zip(fingers[:-1], fingers[1:], strict=True):
                a, b = strip_hand[fa], strip_hand[fb]
                if any(
                    seg_crosses_tri(p, q, a[i], a[i + 1], b[i + 1])
                    or seg_crosses_tri(p, q, a[i], b[i + 1], b[i])
                    for i in range(3)
                ):
                    count += 1
                    break
    return count


def cup_checks(hands: dict, radius: dict, up, right, palm_r: float) -> dict:
    """SOLVER 20.13 item 25 (fable-2013-23), the cup's checks 1 to 6 on the posed bones.
    ``hands``: role -> {"wrist": point, "thumb"/"index"/...: [knuckle, 2nd, 3rd joint, tip]};
    ``radius``: role -> a finger's radius; ``up`` and ``right``: unit, his right for the width
    from behind_leader; ``palm_r``: the palm's half thickness. Plain tuples. Returns the
    measures (m, degrees, counts) and the failed checks' names."""
    fingers = ("index", "middle", "ring", "pinky")
    other = {"leader": "follower", "follower": "leader"}
    out: dict = {"fail": []}

    def centre(h):
        pts = [h["wrist"]] + [h[f][0] for f in fingers]
        return tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))

    centres = {r: centre(h) for r, h in hands.items()}
    joined = tuple((centres["leader"][i] + centres["follower"][i]) / 2 for i in range(3))
    for role, h in hands.items():
        o = hands[other[role]]
        r = radius[role]
        gaps = [
            seg_seg(h[a][1], h[a][2], h[b][1], h[b][2]) - 2 * r
            for a, b in zip(fingers[:-1], fingers[1:], strict=True)
        ]
        out[f"{role}.together"] = max(gaps)
        bends, middles = [], []
        for f in fingers:
            k, p2, p3, tip = h[f]
            mcp = _angle(_sub(k, h["wrist"]), _sub(p2, k))
            pip = _angle(_sub(p2, k), _sub(p3, p2))
            dip = _angle(_sub(p3, p2), _sub(tip, p3))
            bends.append(mcp + pip + dip)
            middles.append(pip)
        out[f"{role}.bend"] = min(bends)
        out[f"{role}.middle"] = min(middles)
        own_top = max(_dot(h[f][0], up) for f in fingers)
        other_top = max(_dot(o[f][0], up) for f in fingers)
        tips = [h[f][3] for f in ("thumb",) + fingers]
        out[f"{role}.over_other"] = max(_dot(t, up) - other_top for t in tips)
        out[f"{role}.over_own"] = max(_dot(t, up) - own_top for t in tips)
        # Check 5: the tips on the back of the other hand. Its back's normal from its bones:
        # wrist to index knuckle across wrist to little finger knuckle is a right hand's palm
        # side and a left hand's back (his left, her right).
        away = _cross(_sub(o["index"][0], o["wrist"]), _sub(o["pinky"][0], o["wrist"]))
        if role == "leader":  # the other is her right hand: that product is her palm's side
            away = (-away[0], -away[1], -away[2])
        n = math.sqrt(_dot(away, away))
        away = tuple(x / n for x in away) if n > 1e-12 else (0.0, 0.0, 0.0)
        palm_segs = [(o["wrist"], o[f][0]) for f in fingers]
        offs = []
        for f in fingers:
            t = h[f][3]
            d = min(seg_seg(t, t, a, b) for a, b in palm_segs) - palm_r - r
            back = _dot(_sub(t, centres[other[role]]), away) > 0.0
            offs.append(max(d, 0.0) if back else max(d, 0.0) + 1.0)  # +1 m: not on its back
        out[f"{role}.on_back"] = max(offs)
        bones = palm_segs + [(o[f][j], o[f][j + 1]) for f in ("thumb",) + fingers for j in range(3)]
        t = h["thumb"][3]
        out[f"{role}.thumb_on"] = max(min(seg_seg(t, t, a, b) for a, b in bones) - r - r, 0.0)
        far = [math.sqrt(_dot(_sub(h[f][3], joined), _sub(h[f][3], joined))) for f in fingers]
        out[f"{role}.tips"] = max(far)
        th = _sub(h["thumb"][3], joined)
        out[f"{role}.thumb_tip"] = math.sqrt(_dot(th, th))
        out[f"{role}.laced"] = cup_laced(h, o)
    pts = [p for h in hands.values() for f in ("thumb",) + fingers for p in h[f]]
    out["tall"] = max(_dot(p, up) for p in pts) - min(_dot(p, up) for p in pts)
    out["wide"] = max(_dot(p, right) for p in pts) - min(_dot(p, right) for p in pts)
    out["laced"] = out["leader.laced"] + out["follower.laced"]
    for role in hands:
        rules = (
            ("together", out[f"{role}.together"] <= CUP_TOGETHER),
            ("bent", out[f"{role}.bend"] >= CUP_BEND[role]),
            ("bent", out[f"{role}.middle"] >= CUP_STRAIGHT),
            ("stands up", out[f"{role}.over_other"] <= CUP_OVER_OTHER),
            ("stands up", out[f"{role}.over_own"] <= CUP_OVER_OWN),
            ("on the other hand", out[f"{role}.on_back"] <= CUP_ON),
            ("on the other hand", out[f"{role}.thumb_on"] <= CUP_THUMB_ON),
            ("small", out[f"{role}.tips"] <= CUP_TIPS),
            ("small", out[f"{role}.thumb_tip"] <= CUP_THUMB_TIPS),
        )
        out["fail"] += [f"{role} {n}" for n, ok in rules if not ok]
    if out["laced"]:
        out["fail"].append("laced")
    if out["tall"] > CUP_TALL or out["wide"] > CUP_WIDE:
        out["fail"].append("small")
    out["fail"] = sorted(set(out["fail"]))
    return out


def cup_line(m: dict) -> str:
    """One line of ``cup_checks``' measures, cm and degrees, his/hers."""

    def two(key, scale=100.0, fmt="{:.1f}"):
        return "/".join(fmt.format(m[f"{r}.{key}"] * scale) for r in ("leader", "follower"))

    return (
        f"together {two('together')} cm (<= {CUP_TOGETHER * 100:.1f}); laced {m['laced']}; "
        f"bend {two('bend', 1, '{:.0f}')} deg (>= 90/80), middle joint "
        f"{two('middle', 1, '{:.0f}')} (>= {CUP_STRAIGHT:.0f}); over the other's knuckles "
        f"{two('over_other', 100, '{:+.1f}')} (<= +1), over its own "
        f"{two('over_own', 100, '{:+.1f}')} (<= +3); tips off the other's back "
        f"{two('on_back')} (<= 1), thumbs off the other hand "
        f"{two('thumb_on')} (<= 1.5); tips from the joined point {two('tips')} (<= 7), thumbs "
        f"{two('thumb_tip')} (<= 9.5); bundle {m['tall'] * 100:.1f} tall, {m['wide'] * 100:.1f} "
        f"wide (<= {CUP_TALL * 100:.1f}, {CUP_WIDE * 100:.1f}); "
        f"{'FAIL ' + ', '.join(m['fail']) if m['fail'] else 'all pass'}"
    )


def cup_hands(dancers: dict) -> dict:
    """The joined hands' points as posed now (world): role -> wrist and each finger's knuckle,
    joints and tip."""
    out = {}
    for role, d in dancers.items():
        s = GRIP_HAND[role]
        w, pbs = d.rig.matrix_world, d.rig.pose.bones
        h = {"wrist": tuple(w @ pbs[f"hand_{s}"].head)}
        for f in ("thumb",) + FINGERS:
            pts = [tuple(w @ pbs[f"{f}_0{j}_{s}"].head) for j in (1, 2, 3)]
            h[f] = pts + [tuple(w @ pbs[f"{f}_03_{s}"].tail)]
        out[role] = h
    return out


def cup_report(dancers: dict, poses: dict) -> None:
    """SOLVER 20.13 item 25: the cup's checks at every sample; the square pose and
    CUP_PRINT_COUNTS in full, then the clip's worst of each and the samples failing."""
    scene = bpy.context.scene
    spc = poses["samples_per_count"]
    lead = dancers["leader"]
    radius = {r: FINGER_RADIUS[r] for r in dancers}
    worst: dict = {}
    failing: collections.Counter = collections.Counter()
    printed = set()
    for k in range(poses["samples"]):
        scene.frame_set(k)
        count = poses["u0"] + k / spc
        w = lead.rig.matrix_world
        chest = w.to_3x3() @ lead.rig.pose.bones["spine_03"].matrix.to_3x3()
        right = Vector(chest.col[0]).normalized()
        right.z = 0.0
        right = right.normalized() if right.length > 1e-6 else Vector((1.0, 0.0, 0.0))
        m = cup_checks(cup_hands(dancers), radius, (0.0, 0.0, 1.0), tuple(right), PALM_RADIUS)
        for f in m["fail"]:
            failing[f] += 1
        for key, v in m.items():
            if key == "fail":
                continue
            low = key.endswith((".bend", ".middle"))
            if key not in worst or (v < worst[key][0] if low else v > worst[key][0]):
                worst[key] = (v, count)
        due = [c for c in CUP_PRINT_COUNTS if c not in printed and count >= c - 1e-9]
        if k == 0 or due:
            printed.update(due)
            print(f"NOTE cup (20.13 item 25) count {count:.2f}: {cup_line(m)}")
    flat = {key: v for key, (v, _) in worst.items()}
    flat["fail"] = sorted(failing)
    print(f"NOTE cup (20.13 item 25) the clip's worst: {cup_line(flat)}")
    print(
        "NOTE cup (20.13 item 25) samples failing: "
        + (", ".join(f"{f} {n} of {poses['samples']}" for f, n in failing.items()) or "none")
    )


def quality(dancers: dict, poses: dict, trace: bool = False) -> list[str]:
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
    cup_report(dancers, poses)
    cup_walk_report()
    return _quality_frames(dancers, poses, frames, body, rings, heads, trace)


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
            names = {g.index: g.name for g in obj.vertex_groups}
            bones = d.rig.data.bones
            idx = [v.index for v in mesh.vertices if main_bone(v, names, bones) == "head"]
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


def _quality_frames(dancers, poses, frames, body, rings, heads, trace=False) -> list[str]:
    import numpy as np

    scene = bpy.context.scene
    spc = poses["samples_per_count"]
    pinch = {role: {} for role in dancers}  # ring -> (share of rest, count)
    hand_path = {role: [] for role in dancers}  # (count, hand in the partner's spine_03 frame)
    unexplained: list = []  # 20.11, item 11: her hand less where her give puts it
    # 20.11, items 11 and 14: where her give and floor put her hand, laid on him, in his frame
    explained = HER_EASED
    pitch = {role: [math.inf, -math.inf] for role in dancers}
    chest = {role: (180.0, 0.0) for role in dancers}
    face = {role: (180.0, 0.0) for role in dancers}
    back_hand = {"leader": "r", "follower": "l"}
    partner = {"leader": "follower", "follower": "leader"}
    head_into = {role: (-math.inf, 0.0, "") for role in dancers}  # deepest, count, his bone
    head_near: dict = {role: [] for role in dancers}  # 20.11, item 13: (count, depth) a frame
    her_steps_ = poses.get("her_steps", [])
    upright = {role: (0.0, 0.0) for role in dancers}  # 20.11, item 10: the head most tilted, count
    # SOLVER 18.4, 1: per role, the lowest shoe vertex (m, count) under a flat foot and under a
    # tipped one (heel up more than SHOE_TIPPED), each vertex given to the nearer ball.
    floor = {role: {"flat": (math.inf, 0.0), "tipped": (math.inf, 0.0)} for role in dancers}
    prev_count = -math.inf
    chests: list = []  # 20.13 item 23, step 10 (readout): (count, middles apart, fronts apart)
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
            feet = poses[role]["feet"]
            for o in body[role]:
                if is_shoe(o.name):
                    for kind, z in shoe_lows(coords[o.name], feet, k).items():
                        if z < floor[role][kind][0]:
                            floor[role][kind] = (z, count)
            for name, bone, obj, idx, rest_r in rings[role]:
                co = coords[obj.name]
                centre = np.array(posed[role][bone].translation)
                share = float(np.linalg.norm(co[idx] - centre, axis=1).mean()) / rest_r
                if share < pinch[role].get(name, (math.inf,))[0]:
                    bend, twist = _bend_twist(d, posed[role], bone)
                    pinch[role][name] = (share, count, bend, twist)
            other = dancers[partner[role]]
            s = back_hand[role]
            back = posed[partner[role]]["spine_03"]
            hand = d.rig.matrix_world @ d.rig.pose.bones[f"hand_{s}"].head
            hand_path[role].append((count, back.inverted() @ hand))
            if role == "follower" and k in explained:  # 20.11, item 11
                unexplained.append((count, back.inverted() @ hand - explained[k]))
                KEYED_HERS[k] = back.inverted() @ hand
                shoulder = d.rig.matrix_world @ d.rig.pose.bones[f"upperarm_{s}"].head
                KEYED_ARM[k] = (hand - shoulder).length / sum(d.lengths[f"arm_{s}"])  # item 5
                if trace:  # where her wrist is keyed, solved and explained, cm across, along
                    at = [back.inverted() @ hand, HER_SOLVED.get(k, Vector()), explained[k]]
                    stages = HER_STAGES.get(k, {})  # item 18: the layings' stages
                    names = ("laid", "held", "out1", "target", "lifted", "out")
                    print(
                        f"NOTE trace her hand {count:6.2f}: "
                        + "; ".join(
                            f"{w} {p.x * 100:+.1f},{p.y * 100:+.1f}"
                            for w, p in zip(("keyed", "solved", "explained"), at, strict=True)
                        )
                        + "".join(
                            f"; {w} {stages[w].x * 100:+.1f},{stages[w].y * 100:+.1f},"
                            f"{stages[w].z * 100:+.1f}"
                            for w in names
                            if w in stages
                        )
                        + f"; the first laying lifted it out of: {stages.get('why1') or '-'}"
                    )
            theirs = posed[partner[role]]
            here = -math.inf  # 20.11, item 13: this frame's nearest
            for obj, idx in heads[role]:
                co = coords[obj.name] if obj.name in coords else _coords(obj, depsgraph)
                for q in co[idx]:
                    point = Vector(q)
                    depth = -other.probe.signed(theirs, point)
                    if depth > 0 and not other.probe.inside(theirs, point):
                        continue  # near a hole of the surface (the arms are left out)
                    here = max(here, depth)
                    if depth > head_into[role][0]:
                        head_into[role] = (depth, count, other.probe.nearest_bone(theirs, point))
            if math.isfinite(here):
                head_near[role].append((count, here))
            tilt_ = head_tilt(d, posed[role])
            if tilt_ > upright[role][0]:
                upright[role] = (tilt_, count)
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
        if k == frames[0] or any(prev_count < c <= count for c in GRIP_READ_COUNTS):
            skin = {  # the head's skin points (_heads), not its hair
                role: np.concatenate(
                    [
                        _coords(obj, depsgraph)[idx]
                        for obj, idx in heads[role]
                        if obj.get("MhObjectType") == "Basemesh"
                    ]
                )
                for role in dancers
            }
            grip_readout(dancers, posed, skin, count)
        prev_count = count
        mids, fronts = chest_gaps(dancers, posed)
        chests.append((count, mids, fronts))
        if trace or k % (3 * QUALITY_EVERY) == 0:  # item 26 (trace): where the lean puts the chests
            print("NOTE chest trace " + chest_trace(dancers, posed, poses, k, count, mids, fronts))
        if k == frames[0] or k % (15 * QUALITY_EVERY) == 0:
            gap, z, ahead = chest_nearest(dancers, posed)
            print(
                f"NOTE chests (20.13 item 26) at count {count:.2f}: middles {mids * 100:.1f} cm "
                f"apart, fronts {fronts * 100:.1f} on their line; nearest on the floor "
                f"{gap * 100:.1f} at {z:.2f} m, his front {ahead.get('leader', 0) * 100:.1f} "
                f"and hers {ahead.get('follower', 0) * 100:.1f} ahead of their pelvises"
            )
    if chests:
        lo = min(chests, key=lambda c: c[2])
        hi = max(chests, key=lambda c: c[2])
        print(
            f"NOTE chests through the clip: fronts {lo[2] * 100:.1f} cm (count {lo[0]:.2f}) to "
            f"{hi[2] * 100:.1f} (count {hi[0]:.2f}); middles "
            f"{min(c[1] for c in chests) * 100:.1f} to {max(c[1] for c in chests) * 100:.1f}"
        )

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
        along, across, swings = hand_moves(hand_path[role])
        print(
            f"NOTE {role} hand on the back moves: {along * 100:.1f} cm along the spine, "
            f"{across * 100:.1f} cm across; {len(swings)} swings over {HAND_SWING * 100:.0f} cm"
            + (f" (counts {', '.join(f'{x:.2f}' for x in swings[:8])})" if swings else "")
        )
        if role == "follower" and unexplained:
            # 20.11, items 11 and 14: her hand follows her give over her floor; only what
            # neither explains
            # is a fault.
            along, across, swings = hand_moves(unexplained)
            print(
                f"NOTE {role} hand on the back, what neither her give nor her floor explains: "
                f"{along * 100:.1f} cm along the spine, {across * 100:.1f} cm across; "
                f"{len(swings)} swings over {HAND_SWING * 100:.0f} cm"
                + (f" (counts {', '.join(f'{x:.2f}' for x in swings[:8])})" if swings else "")
            )
        # 20.11, item 19: where no cell of its table is clear, the path's movement and the
        # eased way into and out of it are explained.
        spans = [
            (poses["u0"] + a / spc, poses["u0"] + b / spc)
            for _, _, a, b, _, _ in NO_CLEAR["her" if role == "follower" else "his"]
        ]
        if spans:
            base = unexplained if role == "follower" and unexplained else hand_path[role]
            along, across, swings = hand_moves(explain_spans(base, spans))
            print(
                f"NOTE {role} hand on the back, the spans where no cell is clear explained "
                f"(20.11, item 19; {', '.join(f'{a:.2f} to {b:.2f}' for a, b in spans[:8])}): "
                f"{along * 100:.1f} cm along the spine, {across * 100:.1f} cm across; "
                f"{len(swings)} swings over {HAND_SWING * 100:.0f} cm"
                + (f" (counts {', '.join(f'{x:.2f}' for x in swings[:8])})" if swings else "")
            )
        if along > HAND_RANGE or len(swings) > HAND_SWINGS:
            if role == "follower" and unexplained:
                more = (
                    " beyond what her give and floor"
                    + (", and the spans where no cell is clear," if spans else "")
                    + " explain"
                )
            else:
                more = " outside the spans where no cell is clear" if spans else ""
            warnings.append(
                f"{role}: the hand on the partner's back moves {along * 100:.1f} cm along the "
                f"spine{more} with {len(swings)} swings (limits {HAND_RANGE * 100:.0f} cm, "
                f"{HAND_SWINGS} swings of {HAND_SWING * 100:.1f} cm)"
            )
        (zf, cf), (zt, ct) = floor[role]["flat"], floor[role]["tipped"]
        SHOE_FLOOR[role] = {
            "flat_cm": round(zf * 100, 2) if math.isfinite(zf) else None,
            "tipped_cm": round(zt * 100, 2) if math.isfinite(zt) else None,
            "tipped_at": round(ct, 2),
        }
        print(
            f"NOTE {role} shoes, lowest vertex: flat {zf * 100:.2f} cm (count {cf:.2f}), "
            f"tipped {zt * 100:.2f} cm (count {ct:.2f})"
        )
        if zt < -SHOE_UNDER:
            warnings.append(
                f"{role}: a tipped shoe {-zt * 100:.1f} cm under the floor at count {ct:.2f} "
                f"(over {SHOE_UNDER * 100:.1f} cm, SOLVER 18.4)"
            )
        depth, c, near = head_into[role]
        points = sum(len(idx) for _, idx in heads[role])
        print(
            f"NOTE {role} head: {abs(depth) * 100:.1f} cm {'into' if depth > 0 else 'from'} the "
            f"partner at its nearest (count {c:.2f}, by the partner's {near}; {points} points); "
            f"tilted from upright up to {upright[role][0]:.1f} deg (count {upright[role][1]:.2f})"
        )
        if depth > HEAD_INTO:
            warnings.append(
                f"{role}: head or hair {depth * 100:.1f} cm inside the partner at count {c:.2f} "
                f"(over {HEAD_INTO * 100:.0f} cm)"
            )
        if her_steps_:  # 20.11, items 13 and 17: the heads' nearness, printed and held
            nearest, fault = head_floor(head_near[role])
            if nearest is not None:
                gap = -nearest[0]
                print(
                    f"NOTE {role} head nearness (20.11, item 13): nearest {abs(gap) * 100:.1f} cm "
                    f"{'from' if gap >= 0 else 'into'} the partner at count {nearest[1]:.2f} "
                    f"({step_at(her_steps_, nearest[1])})"
                )
            if fault is not None:
                c_, gap = fault
                warnings.append(
                    f"{role}: head {abs(gap) * 100:.1f} cm {'from' if gap >= 0 else 'into'} the "
                    f"partner at count {c_:.2f} ({step_at(her_steps_, c_)}): nearer than "
                    f"{HEAD_NEAR * 100:.0f} cm (20.11, items 13 and 17)"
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
    if trace and "path" in MAP_FILE and HER_EASED:
        # 20.13 (--trace): her hand per sample in his spine_03 frame, m: the place her give
        # explains, the stages of the layings and, every measured frame, as keyed; and her place
        # on her track (HER_BASE). To read outside Blender (<name>.her_hand.json).
        def xyz(v) -> list[float]:
            return [round(v.x, 5), round(v.y, 5), round(v.z, 5)]

        rows = []
        now = CONTACTS.get("now")  # 20.13, item 5: her palm's gap per sample, as Contacts read it
        palm_gaps = (
            {}
            if now is None
            else {
                round((c - poses["u0"]) * spc): g
                for c, g in zip(now.palm_at["her"], now.palm["her"], strict=True)
            }
        )
        for k in sorted(HER_EASED):
            row = {
                "count": round(poses["u0"] + k / spc, 4),
                "place": round(HER_BASE[k], 5) if k < len(HER_BASE) else None,
                "explained": xyz(HER_EASED[k]),
            }
            if k in KEYED_HERS:
                row["keyed"] = xyz(KEYED_HERS[k])
                row["arm"] = round(KEYED_ARM[k], 4)
            if k in palm_gaps:
                row["palm"] = round(palm_gaps[k], 5)
            for stage_, v in HER_STAGES.get(k, {}).items():
                if isinstance(v, Vector):
                    row[stage_] = xyz(v)
                elif stage_ == "why1":  # why the first laying lifted her hand (Fable's trace)
                    row[stage_] = v
            rows.append(row)
        MAP_FILE["path"].with_name(
            MAP_FILE["path"].name.replace(".maps.txt", ".her_hand.json")
        ).write_text(json.dumps(rows, separators=(",", ":")), encoding="utf-8")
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


def stretches(flags: list[bool]) -> int:
    """The longest run of true flags."""
    longest = run = 0
    for f in flags:
        run = run + 1 if f else 0
        longest = max(longest, run)
    return longest


def arm_layer(hers: list[Vector], her_r: float, his: list[Vector], his_r: float) -> float | None:
    """Where her arm (shoulder, elbow, wrist) and his cross as seen from above, how far hers
    lies above his (SOLVER 17.3, the layering); None where they do not cross."""
    reach = her_r + his_r
    low = None
    for i in range(len(hers) - 1):
        for j in range(12):
            p = hers[i].lerp(hers[i + 1], (j + 0.5) / 12)
            flat = Vector((p.x, p.y, 0.0))
            for m in range(len(his) - 1):
                a, b = his[m], his[m + 1]
                fa, fb = Vector((a.x, a.y, 0.0)), Vector((b.x, b.y, 0.0))
                dist, near = point_segment(flat, fa, fb)
                if dist >= reach:
                    continue
                ab = fb - fa
                k = 0.0 if ab.length_squared < 1e-12 else (near - fa).dot(ab) / ab.length_squared
                dz = p.z - a.lerp(b, k).z
                low = dz if low is None else min(low, dz)
    return low


# SOLVER 20.13, item 23: her left elbow, read every keyed sample; warned (ELBOW_HIGH) where it
# stands more than HER_ELBOW_HIGH above her own shoulder joint (not in the release gate: Fable
# rules a gate number).


def elbow_reading(shoulder, elbow, wrist, his_shoulder) -> tuple[float, float, float, float]:
    """20.13 item 23: her left arm at one sample, from its joints (x, y, z; z up): the upper arm's
    angle from straight down (degrees: 0 hangs, 90 level, over 90 the elbow above the shoulder);
    the elbow's height over her own shoulder joint and over his right one (m); the forearm's
    angle from level toward the hand (degrees, rising positive)."""
    ux, uy, uz = (elbow[i] - shoulder[i] for i in range(3))
    upper = math.sqrt(ux * ux + uy * uy + uz * uz)
    down = math.degrees(math.acos(max(-1.0, min(1.0, -uz / upper)))) if upper > 1e-9 else 0.0
    fx, fy, fz = (wrist[i] - elbow[i] for i in range(3))
    fore = math.sqrt(fx * fx + fy * fy + fz * fz)
    rise = math.degrees(math.asin(max(-1.0, min(1.0, fz / fore)))) if fore > 1e-9 else 0.0
    return down, elbow[2] - shoulder[2], elbow[2] - his_shoulder[2], rise


ELBOW_KEYS = ("upper", "above_hers", "above_his", "forearm")


def elbow_summary(readings: list[tuple[float, tuple]]) -> dict:
    """20.13 item 23: (count, elbow_reading) per sample, as least, mean and most with the count
    of the most, per measure (heights in cm, angles in degrees, one decimal); and at the first
    sample, the square pose."""
    out: dict = {}
    if not readings:
        return out
    for i, key in enumerate(ELBOW_KEYS):
        scale = 100.0 if key.startswith("above") else 1.0
        vals = [(r[i] * scale, c) for c, r in readings]
        most = max(vals)
        out[key] = {
            "least": round(min(v for v, _ in vals), 1),
            "mean": round(sum(v for v, _ in vals) / len(vals), 1),
            "most": round(most[0], 1),
            "most_at": round(most[1], 2),
            "square": round(vals[0][0], 1),
        }
    return out


def elbow_text(summary: dict) -> str:
    """20.13 item 23's line: least / mean / most (count) per measure, and the square pose."""
    names = {
        "upper": ("her upper arm from straight down", "deg"),
        "above_hers": ("her elbow above her own shoulder joint", "cm"),
        "above_his": ("above his right one", "cm"),
        "forearm": ("her forearm from level toward the hand", "deg"),
    }
    return "; ".join(
        f"{names[k][0]} {v['least']:+.1f} / {v['mean']:+.1f} / {v['most']:+.1f} {names[k][1]} "
        f"(most at {v['most_at']:.2f}; square pose {v['square']:+.1f})"
        for k, v in summary.items()
    )


class Contacts:
    """SOLVER 17.2, what is reported: every keyed sample measured with the one measure, each
    embracing limb against the partner's Body and the joined hands against each other."""

    WHO = (("her", "her left", "follower", "left"), ("his", "his right", "leader", "right"))

    def __init__(self, spc: float, u0: float, gate: bool = True, keep_all: bool = False):
        self.spc, self.u0 = spc, u0
        self.keep_all = keep_all  # 17.13: every sample gets the second look, not only failing ones
        self.untrusted: list[tuple[float, str, str, float]] = []  # read inside, side in doubt
        self.arm_doubt: dict = {}  # who -> (depth, what, count): an arm's deepest such reading
        self.gate = gate  # CLEAR_FAIL fails the bake (17.3); off, the count is only reported
        self.arm = {w[0]: [] for w in self.WHO}  # depth of the deepest arm point, per sample
        self.worst_arm = {w[0]: (0.0, "-", 0.0) for w in self.WHO}
        self.hand = {w[0]: (0.0, "-", 0.0) for w in self.WHO}  # deepest hand sphere
        self.palm = {w[0]: [] for w in self.WHO}  # the palm's gap per sample
        self.palm_parts: dict = {w[0]: [] for w in self.WHO}  # each part's nearest, per sample
        self.palm_at = {w[0]: [] for w in self.WHO}  # ... and its count (20.13, item 5)
        self.heel: list[float] = []  # 17.22: his wrist sphere's gap per sample
        self.heel_her: list[float] = []  # step 9: her wrist sphere's gap per sample
        self.tip_off = {w[0]: (0.0, "-", 0.0) for w in self.WHO}  # while the palm is on
        self.grip = (0.0, "-", 0.0)
        self.crossed = 0.0  # 17.23: her fingers and his forefinger, into each other
        self.under: list[float] = []  # counts where her arm is under his
        self.layer = (math.inf, 0.0)  # her arm's least height over his where they cross
        self.fails: list[tuple[float, str, str, float]] = []  # CLEAR_FAIL: count, arm, part, m
        # SOLVER 17.12: the spheres of every failing sample and of each worst case, measured
        # again on the partner's posed mesh after the bake (posed_measure); sample -> who ->
        # [(point, radius, skin, part, the probe's gap)].
        self.keep: dict[int, dict[str, list]] = {}
        self.nearest_part: dict = {}  # 20.13, item 12: (sample, who) -> the probe's part per sphere
        self.posed_rows: dict = {}  # ... and posed_measure's rows, (sample, who) -> rows
        # 20.13, item 15: the resting hands' spheres every sample, (sample, who) -> [(point,
        # radius, part)], read on the partner's posed mesh by posed_measure into ``hand_posed``
        # ((sample, who) -> [(gap, part)]): the palm and the fingertip are read there, as the
        # hand's depth is; the probe's readings are kept beside them in ``hand_probe``.
        self.hand_spheres: dict = {}
        self.hand_posed: dict = {}
        self.hand_probe: dict = {}
        self.reader = "the probe"
        self.probe: dict[str, float] = {}  # the probe's worst numbers, beside the posed mesh's
        self.probe_off: dict[str, tuple[float, float, float]] = {}  # part: off, posed, count
        self.elbow: list[tuple[float, tuple]] = []  # 20.13, item 23: (count, elbow_reading)

    def add(self, k: int, dancers: dict, posed: dict) -> None:
        count = self.u0 + k / self.spc
        partner = {"leader": "follower", "follower": "leader"}
        for who, _, role, side in self.WHO:
            me, other = dancers[role], dancers[partner[role]]
            spheres = me.limb(side, posed[role])
            weighed = measured(role, spheres)
            gaps = other.body.gaps(posed[partner[role]], weighed)
            rows = [(g, part, what) for (g, what), (_, _, part) in zip(gaps, spheres, strict=True)]
            arm, hand = rows[: len(ARM_PARTS)], rows[len(ARM_PARTS) :]
            keep = False
            g, part, what = min(rows)
            if -g > CLEAR_FAIL_DEPTH:
                self.fails.append((count, who, f"{part} in the partner's {what}", -g))
                keep = True
            g, part, what = min(arm)
            self.arm[who].append(max(-g, 0.0))
            if -g > self.worst_arm[who][0]:
                self.worst_arm[who] = (-g, f"{part} in the partner's {what}", count)
                keep = True
            g, part, what = min(hand)
            if -g > self.hand[who][0]:
                self.hand[who] = (-g, f"{part} in the partner's {what}", count)
                keep = True
            if keep or self.keep_all:
                self.keep.setdefault(k, {})[who] = [
                    (p.copy(), r, 0.0 if on else skin, part, g)
                    for (p, r, skin, on), (_, _, part), (g, _) in zip(
                        weighed, spheres, gaps, strict=True
                    )
                ]
                self.nearest_part[k, who] = [what for _, what in gaps]  # 20.13, item 12
            self.hand_spheres[k, who] = [
                (p.copy(), r, part) for p, r, part in spheres[len(ARM_PARTS) :]
            ]
            self.take_hand(who, role, count, [(g, part) for g, part, _ in hand])
        lead, foll = dancers["leader"], dancers["follower"]
        lp, fp = posed["leader"], posed["follower"]
        hers, his = foll.capsules("right", fp), lead.capsules("left", lp)
        for i, (a0, a1, r1) in enumerate(hers):
            for j, (b0, b1, r2) in enumerate(his):
                if i < len(FINGERS) and j < len(FINGERS):
                    continue  # palm against palm: they touch
                depth = r1 + r2 - segment_gap(a0, a1, b0, b1)
                if grip_crossed(i, j):  # 17.23: reported, not GRIP_IN
                    self.crossed = max(self.crossed, depth)
                elif depth > self.grip[0]:
                    self.grip = (depth, f"her {grip_names(i)} in his {grip_names(j)}", count)
        arm = [fp["upperarm_l"].translation, fp["lowerarm_l"].translation, fp["hand_l"].translation]
        his_arm = [
            lp["upperarm_r"].translation,
            lp["lowerarm_r"].translation,
            lp["hand_r"].translation,
        ]
        her_r = sum(foll.arm_radii["l"]["upper"] + foll.arm_radii["l"]["fore"]) / 8
        his_r = sum(lead.arm_radii["r"]["upper"] + lead.arm_radii["r"]["fore"]) / 8
        self.elbow.append((count, elbow_reading(*arm, his_arm[0])))  # 20.13, item 23
        dz = arm_layer(arm, her_r, his_arm, his_r)
        if dz is not None:
            if dz < self.layer[0]:
                self.layer = (dz, count)
            if dz < 0:
                self.under.append(count)

    def take_hand(self, who: str, role: str, count: float, rows: list[tuple[float, str]]) -> None:
        """A resting hand's palm and fingertip in one sample (``hand_read``), into the palm's
        gaps per sample and the furthest fingertip while the palm is on (17.2, 20.13 item 5)."""
        palm, heel, tip = hand_read(rows, FINGER_RADIUS[role], who == "his" and ON_FINGERS[0])
        if heel is not None:  # 17.22: on its fingers, read at the knuckles
            self.heel.append(heel)
        if who == "her":  # 20.13 item 23, step 9: the heel of her hand
            wrists = [g for g, part in rows if part == "wrist"]
            if wrists:
                self.heel_her.append(min(wrists))
        self.palm[who].append(palm)
        self.palm_at[who].append(count)
        groups = {}  # 20.13 item 23 (Fable's trace): the nearest of each part of the palm
        for g, part in rows:
            for w in ("wrist", "palm", "knuckle"):
                if w in part and g < groups.get(w, (math.inf, ""))[0]:
                    groups[w] = (g, part)
        self.palm_parts[who].append((count, {w: (round(g, 4), p) for w, (g, p) in groups.items()}))
        if palm <= PALM_ON and tip is not None and tip[0] > self.tip_off[who][0]:
            self.tip_off[who] = (tip[0], tip[1], count)

    def posed_hands(self) -> None:
        """SOLVER 20.13, item 15: the palm and the fingertip read again on the partner's posed
        mesh (``hand_posed``), every sample, by the reader the hand's depth is read with; the
        probe's readings kept beside them (``hand_probe``)."""
        if not self.hand_posed:
            return
        self.hand_probe = {
            "palm": {w: list(v) for w, v in self.palm.items()},
            "tip_off": dict(self.tip_off),
            "heel": list(self.heel),
        }
        self.palm = {w[0]: [] for w in self.WHO}
        self.palm_at = {w[0]: [] for w in self.WHO}
        self.palm_parts = {w[0]: [] for w in self.WHO}
        self.heel = []
        self.heel_her = []
        self.tip_off = {w[0]: (0.0, "-", 0.0) for w in self.WHO}
        role = {w[0]: w[2] for w in self.WHO}
        for (k, who), rows in sorted(self.hand_posed.items()):
            self.take_hand(who, role[who], self.u0 + k / self.spc, rows)
        self.reader = "the posed mesh"

    def posed(self, found: dict[tuple[int, str], list[tuple[float, str]]]) -> None:
        """17.12: the posed mesh decides. ``found``: (sample, who) -> [(gap, part, mesh, the
        probe's gap)] for every
        kept sample, on the partner's skin and clothes as rendered. The worst arm and hand and
        the CLEAR_FAIL samples are taken from it; the probe's worst stay beside them."""
        for who, _, _, _ in self.WHO:
            self.probe[f"{who} arm"] = self.worst_arm[who][0]
            self.probe[f"{who} hand"] = self.hand[who][0]
            self.worst_arm[who] = (0.0, "-", 0.0)
            self.hand[who] = (0.0, "-", 0.0)
        self.probe["fails"] = len(self.fails)
        self.posed_rows = found  # 20.13, item 12
        self.fails = []
        for (k, who), rows in sorted(found.items()):
            count = self.u0 + k / self.spc

            def said(row: tuple) -> str:
                return f"{row[1]} in the partner's {row[2]} (posed)"

            doubt = [r for r in rows if not r[4]]
            if doubt:
                g, part, mesh, _, _ = min(doubt)
                self.untrusted.append((count, who, f"{part} in the partner's {mesh}", -g))
            for r in rows[: len(ARM_PARTS)]:
                if not r[4] and -r[0] > self.arm_doubt.get(who, (0.0,))[0]:
                    self.arm_doubt[who] = (-r[0], f"{r[1]} in the partner's {r[2]}", count)
            # Untrusted rows count neither way: as clear, with their gap left out, in the worst
            # arm and hand as well (20.11, item 15: back_ochos' one frame of his forearm "8.6 cm
            # in" her was such a reading, split off before it was left out).
            rows = [r if r[4] else (math.inf, *r[1:]) for r in rows]
            arm, hand = rows[: len(ARM_PARTS)], rows[len(ARM_PARTS) :]
            for g, part, _, probe, _ in rows:
                # How far the probe is off the posed mesh, where either finds the sphere in.
                if min(g, probe) < 0 and math.isfinite(g) and math.isfinite(probe):
                    key = f"{who} {part}"
                    if abs(g - probe) > self.probe_off.get(key, (0.0,))[0]:
                        self.probe_off[key] = (abs(g - probe), g, probe, count)
            g = min(rows)
            if -g[0] > CLEAR_FAIL_DEPTH:
                self.fails.append((count, who, said(g), -g[0]))
            g = min(arm)
            if -g[0] > self.worst_arm[who][0]:
                self.worst_arm[who] = (-g[0], said(g), count)
            g = min(hand)
            if -g[0] > self.hand[who][0]:
                self.hand[who] = (-g[0], said(g), count)
        self.posed_hands()  # 20.13, item 15

    def parting(self, who: str, name: str, tip: str, k: int) -> str:
        """SOLVER 20.13, item 12: one warned fingertip and its palm at sample ``k``, at each stage
        of the last laying (TRACE12), as keyed on the partner's posed mesh, and as Contacts
        reads it (the probe and the arm capsules, Body.gaps)."""
        role = next(w[2] for w in self.WHO if w[0] == who)
        finger = tip.split(" ")[0]
        parts = [p for _, _, _, p, _ in self.keep.get(k, {}).get(who, [])]
        probe_rows = self.keep.get(k, {}).get(who, [])
        posed = self.posed_rows.get((k, who), [])
        near = self.nearest_part.get((k, who), [])
        on_fingers = who == "his" and ON_FINGERS[0]
        palm_parts = ("knuckle",) if on_fingers else ("wrist", "palm", "knuckle")
        keyed = {}
        if parts:
            i = parts.index(tip)
            palm_i = [j for j, p in enumerate(parts) if any(w in p for w in palm_parts)]
            radius = FINGER_RADIUS[role]
            pi = min(palm_i, key=lambda j: posed[j][0]) if posed else None
            qi = min(palm_i, key=lambda j: probe_rows[j][4])
            keyed = {
                "posed": (
                    (posed[i][0] + radius, posed[i][2]) if posed else None,
                    (posed[pi][0], posed[pi][2]) if posed else None,
                ),
                "probe": (
                    (probe_rows[i][4] + radius, near[i] if near else "-"),
                    (probe_rows[qi][4], near[qi] if near else "-"),
                ),
            }
        return parting_line(name, tip, self.u0 + k / self.spc, TRACE12[who, k], finger, keyed)

    def same_tip(self, who: str, role: str, probe: tuple) -> str:
        """20.13, item 15: the probe's furthest fingertip and its palm, read on the posed mesh at
        the same sample."""
        rows = self.hand_posed.get((round((probe[2] - self.u0) * self.spc), who))
        if not rows:
            return ""
        tip = next((g for g, part in rows if part == probe[1]), None)
        palm = hand_read(rows, FINGER_RADIUS[role], who == "his" and ON_FINGERS[0])[0]
        if tip is None:
            return ""
        return (
            f"; there on the posed mesh {(tip + FINGER_RADIUS[role]) * 100:.1f} cm, the palm "
            f"{palm * 100:.1f} cm"
        )

    def report(self) -> list[str]:
        """Print the measures (NOTE lines and one `contact table` line of JSON for the
        table across clips); return the warnings."""
        spc = self.spc
        warn = []
        table: dict = {}
        for who, name, role, _ in self.WHO:
            depth, where, c = self.worst_arm[who]
            long_, held = arm_into(self.arm[who], spc)
            probe = self.probe.get(f"{who} arm")
            doubt = self.arm_doubt.get(who)
            print(
                f"NOTE contact {name} arm: deepest {depth * 100:.1f} cm ({where}, count {c:.2f}"
                + ("" if probe is None else f"; the probe {probe * 100:.1f} cm")
                + f"); {long_:.2f} counts over {ARM_INTO * 100:.0f} cm, held {ARM_HELD:g} counts "
                f"{held * 100:.1f} cm"
                + (
                    ""
                    if doubt is None
                    else f"; left out, read inside over {POSED_TRUST * 100:.0f} cm from the "
                    f"nearest face, the side not trusted (17.13; 20.11, item 15): "
                    f"{doubt[0] * 100:.1f} cm ({doubt[1]}, count {doubt[2]:.2f})"
                )
            )
            if depth > ARM_INTO:
                warn.append(
                    f"ARM_INTO {name} arm {depth * 100:.1f} cm into the partner ({where}, count "
                    f"{c:.2f}; over {ARM_INTO * 100:.0f} cm)"
                )
            hd, hwhere, hc = self.hand[who]
            probe = self.probe.get(f"{who} hand")
            print(
                f"NOTE contact {name} hand: deepest {hd * 100:.1f} cm ({hwhere}, count {hc:.2f}"
                + ("" if probe is None else f"; the probe {probe * 100:.1f} cm")
                + ")"
            )
            if hd > FINGER_IN:
                warn.append(
                    f"FINGER_IN {name} hand {hd * 100:.1f} cm into the partner ({hwhere}, count "
                    f"{hc:.2f}; over {FINGER_IN * 100:.1f} cm)"
                )
            off, tip, tc = self.tip_off[who]
            probe = self.hand_probe.get("tip_off", {}).get(who)  # 20.13, item 15
            print(
                f"NOTE contact {name} hand: fingertip furthest off while the palm is on "
                f"{off * 100:.1f} cm ({tip}, count {tc:.2f}"
                + ("" if probe is None else f"; the probe {probe_text(probe)}")
                + ("" if probe is None else self.same_tip(who, role, probe))
                + f"; read on {self.reader})"
            )
            if probe is not None and off > probe[0] + PROBE_FURTHER:
                print(
                    f"NOTE contact {name} hand, read further on the posed mesh than on the probe "
                    f"(20.13, item 15): fingertip {off * 100:.1f} cm ({tip}, count {tc:.2f}) "
                    f"against {probe_text(probe)}"
                )
            if off > FINGER_OFF:
                warn.append(
                    f"FINGER_OFF {name} {tip} {off * 100:.1f} cm off the partner at count {tc:.2f} "
                    f"(over {FINGER_OFF * 100:.0f} cm)"
                )
                print("NOTE " + hold_line(who, name, tip, off, tc, self.u0, spc))
                k = round((tc - self.u0) * spc)
                if (who, k) in TRACE12:  # 20.13, item 12, with --trace
                    print("NOTE " + self.parting(who, name, tip, k))
            palm = self.palm[who]
            flags = [g > PALM_ON for g in palm]
            share, longest, most = palm_summary(palm, spc)
            was = self.hand_probe.get("palm", {}).get(who)  # 20.13, item 15
            was = None if was is None else palm_summary(was, spc)
            print(
                f"NOTE contact {name} palm: on the partner {share * 100:.0f} % of the counts, "
                f"longest off {longest:.2f} counts, furthest off {most * 100:.1f} cm"
                + (" (read at the knuckles, 17.22)" if who == "his" and ON_FINGERS[0] else "")
                + f"; read on {self.reader}"
                + (
                    ""
                    if was is None
                    else f"; the probe {was[0] * 100:.0f} %, {was[1]:.2f} counts, "
                    f"{was[2] * 100:.1f} cm"
                )
            )
            if was is not None and round(share * 100) <= round(was[0] * 100) - 1:
                print(
                    f"NOTE contact {name} palm, read lower on the posed mesh than on the probe "
                    f"(20.13, item 15): on {share * 100:.0f} % against {was[0] * 100:.0f} %"
                )
            if any(flags):  # 20.13, item 5: where, and how far off at most in each stretch
                at = self.palm_at[who]
                print(
                    f"NOTE contact {name} palm off: "
                    + "; ".join(
                        f"{at[lo]:.2f} to {at[hi]:.2f}, up to {max(palm[lo : hi + 1]) * 100:.1f} cm"
                        for lo, hi in true_runs(flags)
                    )
                )
            if who == "her" and self.heel_her:  # 20.13 item 23, step 9
                heel = self.heel_her
                print(
                    f"NOTE contact her left hand's heel (step 9): off him at most "
                    f"{max(heel) * 100:.1f} cm, over {HER_HEEL_MOST * 100:.0f} cm in "
                    f"{sum(g > HER_HEEL_MOST for g in heel)} of {len(heel)} samples"
                )
            if who == "his" and self.heel:
                heel = sorted(self.heel)
                probe = sorted(self.hand_probe.get("heel", []))
                print(
                    f"NOTE contact his right hand's heel (17.22): off her {heel[0] * 100:.1f} / "
                    f"{sum(heel) / len(heel) * 100:.1f} / {heel[-1] * 100:.1f} cm (least / mean "
                    f"/ most), over {HEEL_OFF_MOST * 100:.0f} cm in "
                    f"{sum(g > HEEL_OFF_MOST for g in heel)} samples; read on {self.reader}"
                    + (
                        f"; the probe {probe[0] * 100:.1f} / {sum(probe) / len(probe) * 100:.1f} "
                        f"/ {probe[-1] * 100:.1f} cm"
                        if probe
                        else ""
                    )
                )
            if share < HAND_ON_SHARE or longest > HAND_OFF_LONGEST or most > HAND_OFF_MOST:
                warn.append(
                    f"HAND_OFF {name} palm on the partner {share * 100:.0f} % of the counts, off "
                    f"for up to {longest:.2f} counts and up to {most * 100:.1f} cm (limits "
                    f"{HAND_ON_SHARE * 100:.0f} %, {HAND_OFF_LONGEST:g} count, "
                    f"{HAND_OFF_MOST * 100:.0f} cm)"
                )
            table[who] = {
                "probe_arm": round(self.probe.get(f"{who} arm", depth) * 100, 1),
                "probe_hand": round(self.probe.get(f"{who} hand", hd) * 100, 1),
                "arm": round(depth * 100, 1),
                "arm_at": round(c, 2),
                "hand": round(hd * 100, 1),
                "hand_at": round(hc, 2),
                "hand_part": hwhere,
                "tip_off": round(off * 100, 1),
                "palm_on": round(share * 100),
                "off_longest": round(longest, 2),
                "off_most": round(most * 100, 1),
                "reader": self.reader,  # 20.13, item 15: the palm's and the fingertip's
            }
            if was is not None:
                table[who]["probe_tip_off"] = round(self.hand_probe["tip_off"][who][0] * 100, 1)
                table[who]["probe_palm_on"] = round(was[0] * 100)
        depth, where, c = self.grip
        print(
            f"NOTE contact joined hands: deepest {depth * 100:.1f} cm into each other ({where}, "
            f"count {c:.2f}); her fingers and his forefinger, closed past each other (17.23), "
            f"{self.crossed * 100:.1f} cm"
        )
        if depth > GRIP_IN:
            warn.append(
                f"GRIP_IN the joined hands {depth * 100:.1f} cm into each other at count {c:.2f} "
                f"(over {GRIP_IN * 100:.1f} cm)"
            )
        low, lc = self.layer
        under = len(self.under) / spc
        print(
            f"NOTE contact layering: her left arm under his right for {under:.2f} counts"
            + (f" (first at count {self.under[0]:.2f})" if self.under else "")
            + ("" if low == math.inf else f"; least height over it {low * 100:.1f} cm at {lc:.2f}")
        )
        if self.under:
            warn.append(
                f"ARM_UNDER her left arm under his right arm for {under:.2f} counts, from count "
                f"{self.under[0]:.2f}"
            )
        elbow = elbow_summary(self.elbow)  # 20.13, item 23
        if "path" in MAP_FILE:  # with --trace: her elbow per sample, (count, reading)
            MAP_FILE["path"].with_name(
                MAP_FILE["path"].name.replace(".maps.txt", ".elbow.json")
            ).write_text(json.dumps(self.elbow), encoding="utf-8")
            MAP_FILE["path"].with_name(  # Fable's trace: her palm's parts, where the cap acted
                MAP_FILE["path"].name.replace(".maps.txt", ".trace23.json")
            ).write_text(
                json.dumps({"palm_parts": self.palm_parts.get("her", []), "cap": CAP_ACTED}),
                encoding="utf-8",
            )
        if elbow:
            print(
                "NOTE contact her left elbow (20.13, item 23; least / mean / most): "
                + elbow_text(elbow)
            )
            high = elbow["above_hers"]
            if high["most"] > HER_ELBOW_HIGH * 100:
                # Step 6 ruling 1: the warning names the kept place and the count of samples.
                over = sum(1 for _, r in self.elbow if r[1] > HER_ELBOW_HIGH)
                kept = "; ".join(f"{a:.2f} to {b:.2f} kept at {p:.3f}" for a, b, p in HER_KEPT)
                warn.append(
                    f"ELBOW_HIGH her left elbow {high['most']:.1f} cm above her shoulder joint at "
                    f"count {high['most_at']:.2f} (over {HER_ELBOW_HIGH * 100:.0f} cm in {over} "
                    f"samples" + (f"; her place {kept}" if kept else "") + ")"
                )
            table["her_elbow"] = elbow
        if self.fails and not self.gate:
            print(
                f"NOTE contact: {len(self.fails)} samples have a limb more than "
                f"{CLEAR_FAIL_DEPTH * 100:.1f} cm inside the partner (CLEAR_FAIL once 17.3 is "
                "in use)"
            )
        if self.fails and self.gate:
            worst = max(self.fails, key=lambda f: f[3])
            first = self.fails[0]
            warn.append(
                f"CLEAR_FAIL {len(self.fails)} samples with a limb more than "
                f"{CLEAR_FAIL_DEPTH * 100:.1f} cm inside the partner, from count {first[0]:.2f}; "
                f"deepest {worst[3] * 100:.1f} cm ({worst[1]}: {worst[2]}, count {worst[0]:.2f})"
            )
            print(f"NOTE fail: {warn[-1]}")
            CLEAR_FAIL.update(
                samples=len(self.fails),
                deepest_cm=round(worst[3] * 100, 1),
                where=f"{worst[1]}: {worst[2]}, count {worst[0]:.2f}",
            )
        table["clear_fail"] = len(self.fails)
        table["probe_fails"] = self.probe.get("fails", len(self.fails))
        if self.untrusted:
            worst = max(self.untrusted, key=lambda u: u[3])
            print(
                f"NOTE warn: {len(self.untrusted)} samples with a part read inside the partner "
                f"over {POSED_TRUST * 100:.0f} cm from the nearest face: the side not trusted, "
                f"not counted (17.13); deepest {worst[3] * 100:.1f} cm ({worst[1]}: {worst[2]}, "
                f"count {worst[0]:.2f})"
            )
        table["untrusted"] = len(self.untrusted)
        table["lift_jumps"] = len(LIFT_JUMPS)
        if LIFT_JUMPS:
            worst = sorted(LIFT_JUMPS, key=lambda j: -j[2])[:6]
            print(
                f"NOTE warn: a hand's lift jumps more than {LIFT_JUMP * 100:.0f} cm between "
                f"samples {len(LIFT_JUMPS)} times (17.14); largest: "
                + ", ".join(f"{w} {m * 100:.1f} cm at {c:.2f}" for c, w, m in worst)
            )
        off = sorted(self.probe_off.items(), key=lambda kv: -kv[1][0])

        def inout(gap: float) -> str:
            return f"{abs(gap) * 100:.1f} {'in' if gap < 0 else 'out'}"

        if off:
            print(
                "NOTE contact: the probe off the posed mesh (where either finds a part in), "
                "worst: "
                + "; ".join(
                    f"{key} {d * 100:.1f} cm (posed {inout(g)}, probe {inout(pr)}, count {c:.2f})"
                    for key, (d, g, pr, c) in off[:10]
                )
            )
            table["probe_off"] = round(off[0][1][0] * 100, 1)
        if "fails" in self.probe:
            print(
                f"NOTE contact: on the posed mesh {len(self.fails)} samples over "
                f"{CLEAR_FAIL_DEPTH * 100:.1f} cm, the probe {self.probe['fails']} (17.12)"
            )
        table["grip"] = round(depth * 100, 1)
        table["under"] = round(under, 2)
        print("NOTE contact table " + json.dumps(table, separators=(",", ":")))
        CONTACT_TABLE.update(table)
        # The still for --worst-still: the deepest of the three, with the view that shows it.
        kinds = [
            (self.hand["her"][0], self.hand["her"][2], "her left hand", "behind_leader"),
            (self.worst_arm["her"][0], self.worst_arm["her"][2], "her left arm", "behind_leader"),
            (self.hand["his"][0], self.hand["his"][2], "his right hand", "hand"),
            (self.worst_arm["his"][0], self.worst_arm["his"][2], "his right arm", "hand"),
            (self.grip[0], self.grip[2], "the joined hands", "grip"),
        ]
        d, c, what, view = max(kinds)
        if d > 0:
            WORST.update(depth=d, count=c, what=f"{what} {d * 100:.1f} cm in", view=view)
        for w in warn:
            print(f"NOTE warn: {w}")
        return warn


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


def held_sizes(sizes: list[float], span: int) -> list[float]:
    """SOLVER 17.24 item 5: a lift's size closed over ``span`` samples (LIFT_HOLD) before its
    speed is limited: the largest within half the span either side, then the smallest of that
    within the same. Where the size falls and rises again within the span it stays at the
    lower of the two heights it falls from and rises to; never below ``sizes``; a fall that
    lasts longer than the span is kept."""
    half = span // 2
    if half <= 0:
        return list(sizes)
    n = len(sizes)
    top = [max(sizes[max(0, k - half) : k + half + 1]) for k in range(n)]
    return [min(top[max(0, k - half) : k + half + 1]) for k in range(n)]


def lift_envelope(
    raw: list[Vector], speed: float, around: int = 0, most: float | None = None, hold: int = 0
) -> list[Vector]:
    """A wrist's lift over the clip (SOLVER 17.3): its length's upper envelope at ``speed`` a
    sample, at most ``most`` (CLEAR_LIFT_MOST); its direction the nearest lift's, or with
    ``around`` (17.15) the mean of the lifts' directions that many samples either side, each
    weighed by its length. With ``hold`` (17.24 item 5) the length is first closed over that
    many samples (held_sizes), so it does not come down and go up again within them. A hand
    lifts and comes back smoothly and does not pop. The same for an elbow's move out of the
    partner (elbow_envelope)."""
    n = len(raw)
    most = CLEAR_LIFT_MOST if most is None else most
    sizes = held_sizes([min(v.length, most) for v in raw], hold)
    env = slew_envelope(sizes, [speed] * n)
    if around:
        raw = [sum(raw[max(0, k - around) : k + around + 1], Vector()) for k in range(n)]
    ways: list[Vector | None] = [v.normalized() if v.length > 1e-6 else None for v in raw]
    last = None
    for k in range(n):
        ways[k] = last = ways[k] or last
    last = None
    for k in reversed(range(n)):
        ways[k] = last = ways[k] or last
    return [(w or Vector()) * min(e, most) for w, e in zip(ways, env, strict=True)]


def first_lift(raw: list[Vector], speed: float, spc: float) -> list[Vector]:
    """SOLVER 20.13 item 21: the first pass's lift (17.3) as the later layings' (17.15, 17.24
    item 5): held over LIFT_HOLD, its direction the mean over the same span, so that it does
    not point one way on one sample and another on the next."""
    hold = round(LIFT_HOLD * spc)
    return lift_envelope(raw, speed, hold // 2, hold=hold)


def jumpy_hands(jumps: list) -> set[str]:
    """SOLVER 17.24: the resting hands ("his", "her") whose lift steps more than LIFT_JUMP
    between two samples somewhere, from a laying's jumps (count, who, m)."""
    return {who for _, who, _ in jumps}


def relift(given: dict, found: dict, hands: set, speed: float, around: int, hold: int = 0) -> dict:
    """SOLVER 17.24: the lift to lay at once more. For each of ``hands`` the envelope of 17.15
    made again from the lifts the last laying found (the smooth lift given plus what its last
    step added), held over ``hold`` samples (item 5); every other hand keeps the lift it was
    given."""
    return {
        who: lift_envelope(found[who], speed, around, hold=hold) if who in hands else given[who]
        for who in given
    }


def elbow_envelope(raw: list[Vector], speed: float, around: int = 0) -> list[Vector]:
    """An elbow's move out of the partner over the clip, smoothed as a wrist's lift is, at
    most ELBOW_MOST: the elbow opens and closes again over her pivot, it does not pop."""
    return lift_envelope(raw, speed, around, ELBOW_MOST)


def mean_targets(targets: list, around: int) -> list:
    """SOLVER 17.19, 4d: a resting hand's laid target per sample, (wrist, palm, fingers) in the
    partner's frame, as the mean over ``around`` samples either side: the wrist's mean, the
    palm's mean made unit, the fingers' mean made square to that palm and unit."""

    def unit(v):
        n = math.sqrt(sum(x * x for x in v))
        return tuple(x / n for x in v) if n > 1e-12 else None

    out = []
    n = len(targets)
    for k in range(n):
        win = targets[max(0, k - around) : k + around + 1]
        wrist = tuple(sum(t[0][i] for t in win) / len(win) for i in range(3))
        palm = unit(tuple(sum(t[1][i] for t in win) for i in range(3))) or tuple(targets[k][1])
        f = tuple(sum(t[2][i] for t in win) for i in range(3))
        d = sum(a * b for a, b in zip(f, palm, strict=True))
        fingers = unit(tuple(a - d * b for a, b in zip(f, palm, strict=True)))
        out.append((wrist, palm, fingers or tuple(targets[k][2])))
    return out


def direction_moves(
    vectors: list, step: int = 1, share_deg: float = 2.0
) -> tuple[float, int, float, int]:
    """SOLVER 17.19, 4d: how a direction (x, y, z per sample) turns from one sample to the
    next ``step`` samples on: the largest turn (degrees) and the sample it arrives at, the
    share of turns over ``share_deg``, and the there-and-backs (17.18's twitch: a turn of 2
    degrees or more with the direction, the step after, back within half of it)."""

    def angle(a, b) -> float:
        la = math.sqrt(sum(x * x for x in a))
        lb = math.sqrt(sum(x * x for x in b))
        if la < 1e-12 or lb < 1e-12:
            return 0.0
        c = sum(x * y for x, y in zip(a, b, strict=True)) / (la * lb)
        return math.degrees(math.acos(max(-1.0, min(1.0, c))))

    v = vectors[::step]
    turns = [angle(a, b) for a, b in zip(v, v[1:], strict=False)]
    if not turns:
        return 0.0, 0, 0.0, 0
    k = max(range(len(turns)), key=turns.__getitem__)
    backs = sum(
        1
        for i in range(len(turns) - 1)
        if turns[i] >= 2.0 and angle(v[i], v[i + 2]) <= turns[i] / 2
    )
    share = sum(1 for t in turns if t > share_deg) / len(turns)
    return turns[k], (k + 1) * step, share, backs


def slew_envelope(values: list[float], steps: list[float]) -> list[float]:
    """The least curve never below ``values`` whose change from a sample to the next is at most
    ``steps``: a running maximum that falls (and rises, looking ahead) at that rate."""
    out = list(values)
    for k in range(1, len(out)):
        out[k] = max(out[k], out[k - 1] - steps[k])
    for k in range(len(out) - 2, -1, -1):
        out[k] = max(out[k], out[k + 1] - steps[k])
    return out


def held_curls(found: list[float], window: int | None, step: float) -> list[float]:
    """SOLVER 17.18, 17.19 A: a joint's curl as keyed, from the curls ``found`` per sample
    (degrees, under 0 where 17.11 opened it). The rest at a sample is the least of ``found``,
    signed, within ``window`` samples either side (None: the whole clip): a joint closes only
    as far as it can stay closed for the whole window, and an opening is held like a curl.
    Kept is the greatest curve nowhere above ``min(found, rest)`` that changes at most
    ``step`` a sample: never above what was found, opening before the sample that needs it
    and closing after, at that speed."""
    n = len(found)
    if window is None:
        rest = [min(found, default=0.0)] * n
    else:
        rest = [min(found[max(0, k - window) : k + window + 1]) for k in range(n)]
    target = [min(f, r) for f, r in zip(found, rest, strict=True)]
    return [-v for v in slew_envelope([-t for t in target], [step] * n)]


def held_lays(found: list[float], window: int | None, step: float) -> list[float]:
    """SOLVER 17.18: a draped thumb's turn toward the index (degrees per sample, ``found``) as
    keyed, the sense of a curl reversed: the greatest within ``window`` samples either side
    (None: the whole clip), then changed at most ``step`` a sample and never less than found."""
    n = len(found)
    if window is None:
        most = [max(found, default=0.0)] * n
    else:
        most = [max(found[max(0, k - window) : k + window + 1]) for k in range(n)]
    return slew_envelope(most, [step] * n)


# SOLVER 17.18: the four hands, (role, side letter), and which hold each other.
HANDS = (("leader", "r"), ("leader", "l"), ("follower", "l"), ("follower", "r"))
GRIP_HANDS = (("leader", "l"), ("follower", "r"))
HAND_NAMES = {
    ("leader", "r"): "his right (her back)",
    ("leader", "l"): "his left (grip)",
    ("follower", "r"): "her right (grip)",
    ("follower", "l"): "her left (his shoulder)",
}


def resting_hand(who: str) -> tuple[str, str]:
    """A resting hand ("his", "her") as (role, side letter)."""
    role, side = RESTING[who]
    return role, ARMS[side]


def curl_window(home: list | None, spc: float) -> tuple[int | None, float | None]:
    """SOLVER 17.18: a hand's window in samples either side, None for the whole clip, and for a
    resting hand how far (m) its held wrist went, in the partner's frame, from the first
    sample's. The grip (``home`` None) and a resting hand within CURL_HOME: the clip."""
    if home is None:
        return None, None
    first = home[0]
    most = max(
        (math.sqrt(sum((a - b) ** 2 for a, b in zip(p, first, strict=True))) for p in home),
        default=0.0,
    )
    return (None if most <= CURL_HOME else round(CURL_WINDOW * spc)), most


def keep_curls(found: list[dict], window: int | None, step: float) -> list[dict]:
    """SOLVER 17.18: a hand's curls as keyed, per sample (joint -> degrees), from those
    ``found``: each joint by ``held_curls``, the thumb's lay (THUMB_LAY) by ``held_lays``."""
    out: list[dict] = [{} for _ in found]
    for joint in found[0] if found else ():
        series = [f.get(joint, 0.0) for f in found]
        keep = held_lays if joint == THUMB_LAY else held_curls
        for d, v in zip(out, keep(series, window, step), strict=True):
            d[joint] = v
    return out


def seat_rows(seats: list, who: str, hand, u0: float, spc: float, n: int, around: int = 2):
    """SOLVER 20.13 item 23, step 7d: the hand's seat round the largest opening the last laying
    left (CURL_EXTRA), per sample and laying: the lift given and found (cm), the found lift's
    step (cm) and turn (deg) from the sample before, that joint's held curl and how far it
    opened, and what the last step lifted the wrist out of. ``seats``: per laying (its number,
    the lifts given and found per hand, LIFT_WHY, the held curls and the extras); the lifts are
    vectors with ``length`` and ``angle``. None when the last laying opened nothing."""
    extra = seats[-1][5][hand] if seats else []
    worst = max(((d, k, j) for k, e in enumerate(extra) for j, d in e.items()), default=None)
    if worst is None:
        return None
    most, k0, joint = worst
    rows = []
    for k in range(max(1, k0 - around), min(n, k0 + around + 1)):
        parts = []
        for laying, given, found, why, held, extras in seats:
            a, b = found[who][k - 1], found[who][k]
            turn = math.degrees(a.angle(b, 0.0)) if a.length and b.length else 0.0
            parts.append(
                f"laying {laying} given {given[who][k].length * 100:.2f} found "
                f"{b.length * 100:.2f} step {(b - a).length * 100:.2f} turn {turn:.0f}, "
                f"held {held[hand][k][joint]:.0f} opened {extras[hand][k].get(joint, 0.0):.0f}"
                f" [{', '.join(why.get((who, k), [])) or '-'}]"
            )
        rows.append((k, u0 + k / spc, parts))
    return joint, most, u0 + k0 / spc, rows


def curl_report(
    name: str,
    found: list[dict],
    held: list[dict],
    extras: list[list[dict]],
    window: tuple,
    spc: float,
    u0: float,
) -> list[str]:
    """SOLVER 17.18's report for one hand: the window, the degrees given up against what the
    first laying found, the joints held under 0, CURL_EXTRA after each laying with the fingers
    given, and per joint the range kept and where its least was set."""
    w, most = window
    n = len(held)
    if not n:
        return []
    joints = [j for j in held[0] if j != THUMB_LAY]
    win = "the clip" if w is None else f"{CURL_WINDOW:g} counts either side"
    if most is not None:
        win += f" (the wrist up to {most * 100:.1f} cm from the first sample's)"

    def at(k: int) -> str:
        return f"{u0 + k / spc:.2f}"

    gaps = [(found[k][j] - held[k][j], j, k) for k in range(n) for j in joints]
    g, gj, gk = max(gaps)
    mean = sum(x for x, _, _ in gaps) / len(gaps)
    under = sum(1 for k in range(n) for j in joints if held[k][j] < -1e-9)
    run, longest, where = {}, 0, ""
    for k in range(n):
        for j in joints:
            run[j] = run.get(j, 0) + 1 if held[k][j] < -1e-9 else 0
            if run[j] > longest:
                longest, where = run[j], f"{j} to {at(k)}"
    parts = []
    for i, extra in enumerate(extras):
        needed = [k for k, e in enumerate(extra) if e]
        big = max(((d, j, k) for k, e in enumerate(extra) for j, d in e.items()), default=None)
        text = f"after the {('second', 'third')[i] if i < 2 else i + 2} laying {len(needed)}"
        text += f" samples ({len(needed) / n * 100:.1f} %)"
        if big:
            text += f", up to {big[0]:.0f} deg ({big[1]} @ {at(big[2])})"
        parts.append(text)
    lines = [
        f"fingers (17.18) {name}: window {win}; given up against found {mean:.1f} deg on "
        f"average, at most {g:.1f} ({gj} @ {at(gk)}); held under 0 in "
        f"{under / (n * len(joints)) * 100:.1f} % of joint-samples, longest "
        f"{longest / spc:.2f} counts"
        + (f" ({where})" if longest else "")
        + "; CURL_EXTRA "
        + "; ".join(parts)
    ]
    ranges = []
    for j in joints:
        values = [held[k][j] for k in range(n)]
        lo = min(range(n), key=lambda k, values=values: values[k])
        ranges.append(f"{j[:-2]} {values[lo]:.0f}..{max(values):.0f} ({at(lo)})")
    below = []  # 17.19 A: per joint, the share of samples held under 0
    for j in joints:
        share = sum(1 for k in range(n) if held[k][j] < -1e-9) / n
        if share:
            below.append(f"{j[:-2]} {share * 100:.0f} %")
    if below:
        lines.append(f"fingers (17.18) {name}: held under 0: " + ", ".join(below))
    opened = []  # 17.19: where the first laying found a joint under 0, and how far
    for j in joints:
        ks = [k for k in range(n) if found[k].get(j, 0.0) < -1e-9]
        if ks:
            lo = min(ks, key=lambda k, j=j: found[k][j])
            runs, first = [], ks[0]
            for a, b in zip(ks, [*ks[1:], None], strict=True):
                if b != a + 1:
                    runs.append(at(first) if first == a else f"{at(first)}-{at(a)}")
                    first = b
            more = f" +{len(runs) - 4} more" if len(runs) > 4 else ""
            opened.append(
                f"{j[:-2]} {len(ks)} samples, least {found[lo][j]:.0f} @ {at(lo)} "
                f"({', '.join(runs[:4])}{more})"
            )
    if opened:
        lines.append(f"fingers (17.18) {name}: found under 0: " + "; ".join(opened))
    lays = [held[k].get(THUMB_LAY, 0.0) for k in range(n)]
    if max(lays) > 0:
        ranges.append(f"thumb lay {min(lays):.0f}..{max(lays):.0f}")
    lines.append(
        f"fingers (17.18) {name}: kept, least..most (count of the least): " + ", ".join(ranges)
    )
    return lines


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
    best, part = math.inf, "fore"
    for (pt, radius), name in zip(points, ARM_PARTS, strict=True):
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


def first_in_reach(far: Callable[[float], float], lo: float, hi: float, reach: float) -> float:
    """SOLVER 20.11, item 2 (b): the first place from ``lo`` toward ``hi`` on a hand's track
    (``far(t)``: shoulder to wrist there, m) that the arm reaches; ``lo`` if it does, ``hi`` if
    none does. The track's way from ``lo`` to ``hi`` comes nearer the shoulder."""
    if far(lo) <= reach or hi <= lo:
        return lo
    if far(hi) > reach:
        return hi
    a, b = lo, hi
    for _ in range(14):
        mid = (a + b) / 2
        if far(mid) <= reach:
            b = mid
        else:
            a = mid
    return b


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
    clear: bool = False,
    hand_up: float | None = None,
) -> tuple[dict, dict, dict, dict]:
    """Wrist targets, elbow points and hand holds for both dancers at one sample. ``hand_up``:
    his hand's height on her back, LEAD_HAND_UP when not given (SOLVER 17.10's map).

    ``clear`` (SOLVER 17.3, 17.5): the resting hands' wishes only, for the solve that keeps
    the arms clear of the partner: no wrist pushed out of the partner (``onto_surface``) or
    pulled toward the elbow (``within``).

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
    hand_up = LEAD_HAND_UP if hand_up is None else hand_up
    guess = round_her(
        foll.on_body(
            fp,
            ro - rfwd * (foll.back_depth + HAND_DEPTH) - rright * LEAD_HAND_LEFT + UP * hand_up,
        )
    )
    spot = round_her(foll.on_body(fp, ro - rright * LEAD_HAND_LEFT + UP * hand_up))
    inward = wrap @ foll.turned(fp, rfwd)
    sideways = wrap @ foll.turned(fp, rright)
    wrist, palm, fingers = on_back(
        foll.probe, fp, spot, inward, guess, sideways + UP * LEAD_FINGERS_UP
    )
    le["right"] = round_her(
        fo - fright * (foll.half_width + LEAD_ELBOW_OUT + adjust["out"]) - UP * LEAD_ELBOW_DOWN
    )
    shoulder = lead.shoulder("right", lp)
    short["need_leader"] = max(short.get("need_leader", 0.0), (wrist - shoulder).length)
    short["chest_gap"] = max(short.get("chest_gap", 0.0), (fo - lo).length)
    # Out of reach: SOLVER 20.11, item 2 (b), his hand goes on along his track round to her left
    # flank (below), and only past it toward his elbow, off her back; it no longer slides off
    # her back toward her left (HAND_SLIDE).
    reach = lead.reach("right") + PROTRACT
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
    ends = ((back_palm, back_fingers), (far_palm, far_fingers))
    # 20.11, item 2 (b): where his arm does not reach the place wished, the first place on
    # toward her left flank (the end of test 16's places) that it reaches.
    flank = (side - wrist).length / max(track_length(track[1]), 1e-9)
    t_his = first_in_reach(
        lambda t: (along_track(track, t, (palm, fingers), ends)[0] - shoulder).length,
        give["his"],
        flank,
        reach,
    )
    wished = along_track(track, give["his"], (palm, fingers), ends)[0]
    wrist, palm, fingers = along_track(track, t_his, (palm, fingers), ends)
    short["slide"] = max(short.get("slide", 0.0), (wrist - wished).length)
    if not clear:
        wrist, palm, fingers = onto_surface(foll.probe, fp, wrist, palm, fingers)
    # His elbow goes out with his hand toward her arm, so that his forearm comes to it from
    # outside her (13.1); her track keeps his elbow where it was.
    elbow = le["right"].copy()
    le["right"] = le["right"] + lright * cfg["elbow_out"] * max(t_his, 0.0)
    lt["right"] = wrist if clear else within(wrist, shoulder, reach, le["right"])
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
    if not clear:
        wrist, palm, fingers = onto_surface(lead.probe, lp, wrist, palm, fingers)
    LAST["her push"] = (wrist - before).length
    shoulder = foll.shoulder("left", fp)
    reach = foll.reach("left") + PROTRACT
    ft["left"] = wrist if clear else within(wrist, shoulder, reach, fe["left"])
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


def grip_depth(lead: Dancer, lp: dict, foll: Dancer, fp: dict) -> float:
    """How far the joined hands are into each other, the palm-to-palm pairs left out
    (GRIP_IN)."""
    hers, his = foll.capsules("right", fp), lead.capsules("left", lp)
    depth = 0.0
    for i, (a0, a1, r1) in enumerate(hers):
        for j, (b0, b1, r2) in enumerate(his):
            if i < len(FINGERS) and j < len(FINGERS):
                continue  # palm against palm: they touch
            depth = max(depth, r1 + r2 - segment_gap(a0, a1, b0, b1))
    return depth


def hand_part_depth(lead: Dancer, lp: dict, foll: Dancer, fp: dict) -> float:
    """How far the joined hands' palms and first finger bones (the thumb's first bone, in the
    palm, among them) are into each other: palm against palm too, they may touch, not cross."""
    first = [len(FINGERS) + 3 * i for i in range(len(FINGERS) + 1)]  # each finger's 01, thumb's
    keep = list(range(len(FINGERS))) + first
    hers = [c for i, c in enumerate(foll.capsules("right", fp)) if i in keep]
    his = [c for i, c in enumerate(lead.capsules("left", lp)) if i in keep]
    return max(r1 + r2 - segment_gap(a0, a1, b0, b1) for a0, a1, r1 in hers for b0, b1, r2 in his)


def palm_plane(me: Dancer, side: str, posed: dict) -> tuple[Vector, Vector, Vector, Vector]:
    """A posed hand's palm read from its bones (SOLVER 17.14): (the palm's middle, the normal
    out of the palm, the fingers' direction in the plane, toward the thumb in the plane), from
    the wrist and the index and pinky knuckles."""
    s = ARMS[side]
    w = posed[f"hand_{s}"].translation
    i, p = posed[f"index_01_{s}"].translation, posed[f"pinky_01_{s}"].translation
    normal = (i - w).cross(p - w).normalized()
    if normal.dot(me.palm(side, posed)) < 0:
        normal = -normal
    fingers = (i + p) / 2 - w
    fingers = (fingers - normal * fingers.dot(normal)).normalized()
    thumb = posed[f"thumb_01_{s}"].translation - w
    thumb = thumb - normal * thumb.dot(normal) - fingers * thumb.dot(fingers)
    thumb = thumb.normalized() if thumb.length > 1e-6 else fingers.cross(normal)
    return (w + i + p) / 3, normal, fingers, thumb


def grip_names(i: int) -> str:
    """A hand capsule's name (Dancer.capsules' order)."""
    if i < len(FINGERS):
        return f"palm to the {FINGERS[i]} knuckle"
    k = i - len(FINGERS)
    return f"{(*FINGERS, 'thumb')[k // 3]} {k % 3 + 1}"


# SOLVER 17.19 D: the grip's fingers that start inside the other hand: her middle and little
# finger (every bone), his index and middle first joints.
GRIP_D = (
    ("her", "middle", (1, 2, 3)),
    ("her", "pinky", (1, 2, 3)),
    ("his", "index", (1,)),
    ("his", "middle", (1,)),
)


def grip_fingers_in(lead: Dancer, lp: dict, foll: Dancer, fp: dict) -> list[tuple[float, str]]:
    """17.19 D, at the grip's straight pose: for each of GRIP_D's fingers the capsule of the
    other hand it is deepest in (``grip_names``) and how deep (m; under 0: clear by that)."""
    out = []
    for who, finger, joints in GRIP_D:
        me, mp, side, other = (
            (foll, fp, "right", lead.capsules("left", lp))
            if who == "her"
            else (lead, lp, "left", foll.capsules("right", fp))
        )
        s = ARMS[side]
        r = FINGER_RADIUS[me.role]
        best = (-math.inf, "")
        for j in joints:
            name = f"{finger}_0{j}_{s}"
            m = mp[name]
            a = m.translation
            b = a + m.to_3x3() @ me.rest[name].to_3x3().inverted() @ (
                me.tail[name] - me.rest[name].translation
            )
            for i, (c, d, rr) in enumerate(other):
                depth = r + rr - segment_gap(a, b, c, d)
                if depth > best[0]:
                    best = (depth, grip_names(i))
        out.append(best)
    return out


def grip_report(rows: list[list[tuple[float, str]]]) -> list[str]:
    """17.19 D's table: per finger, the capsule it is most often deepest in and the depth (cm)
    least, mean and most over the clip."""
    lines = []
    for f, (who, finger, joints) in enumerate(GRIP_D):
        depths = [r[f][0] for r in rows]
        names = collections.Counter(r[f][1] for r in rows)
        which = ", ".join(f"{n} {c / len(rows) * 100:.0f} %" for n, c in names.most_common(3))
        bones = "all three joints" if len(joints) == 3 else "first joint"
        lines.append(
            f"grip (17.19 D) {who} {finger} ({bones}): in the other hand's {which}; deep "
            f"{min(depths) * 100:.2f} / {sum(depths) / len(depths) * 100:.2f} / "
            f"{max(depths) * 100:.2f} cm (least / mean / most)"
        )
    return lines


def nine_report(name: str, rows: list[list[float]]) -> str:
    """17.19 C's report for a resting hand: per point of NINE_NAMES, the surface's height into
    the laid palm (HAND_DEPTH less the gap, cm; under 0: away from it), least / mean / most."""
    parts = []
    for i, point in enumerate(NINE_NAMES):
        v = [r[i] * 100 for r in rows if math.isfinite(r[i])]
        if v:
            parts.append(f"{point} {min(v):.1f}/{sum(v) / len(v):.1f}/{max(v):.1f}")
    return f"nine points (17.19 C) {name}, into the laid palm, cm: " + ", ".join(parts)


def open_thumb(me: Dancer, s: str, posed: dict, axis: Vector, angle: float) -> None:
    """Turn a thumb's first bone about ``axis`` by ``angle``, the rest of it carried along."""
    name = f"thumb_01_{s}"
    posed[name] = rotate_about(posed[name], axis, angle)
    for j in (2, 3):
        posed[f"thumb_0{j}_{s}"] = me.carried(f"thumb_0{j}_{s}", posed)


def finger_gap(me: Dancer, s: str, finger: str, posed: dict, against: list) -> float:
    """How far a finger's bones are from the capsules ``against`` at their nearest (m)."""
    r = FINGER_RADIUS[me.role]
    gap = math.inf
    for j in (1, 2, 3):
        name = f"{finger}_0{j}_{s}"
        a, b = posed[name].translation, me.tip(name, posed)
        for c, d, rr in against:
            gap = min(gap, segment_gap(a, b, c, d) - r - rr)
    return gap


def thumb_back(
    me: Dancer, s: str, posed: dict, axis: Vector, against: list, given: dict | None = None
) -> None:
    """SOLVER 17.23: a grip thumb's opening (GRIP_THUMB_OPEN about ``axis``) taken back a degree
    at a time until the thumb touches ``against`` (no bone of it deeper than FINGER_PRESS) or
    is where it started; the degrees kept in the hand's curls (THUMB_BACK). With ``given``
    (17.18) taken back by that much."""
    key, name = f"{THUMB_BACK}_{s}", f"thumb_01_{s}"
    most = round(math.degrees(GRIP_THUMB_OPEN))
    start = posed[name]

    def at(degrees: float) -> None:
        posed[name] = start
        open_thumb(me, s, posed, axis, -math.radians(degrees))

    if given is not None:
        back = min(max(given.get(key, 0.0), 0.0), float(most))
    else:
        back = 0.0
        for d in range(1, most + 1):
            at(d)
            gap = finger_gap(me, s, "thumb", posed, against)
            if gap < -FINGER_PRESS:
                break
            back = float(d)
            if gap <= 0.0:
                break
    at(back)
    me.curls[s][key] = back


def not_in(me: Dancer, s: str, finger: str, posed: dict, against: list) -> list:
    """Of the capsules ``against``, those no bone of a finger as posed is deeper in than
    FINGER_PRESS."""
    r = FINGER_RADIUS[me.role] - FINGER_PRESS
    bones = [
        (posed[f"{finger}_0{j}_{s}"].translation, me.tip(f"{finger}_0{j}_{s}", posed))
        for j in (1, 2, 3)
    ]
    return [
        (c, d, rr)
        for c, d, rr in against
        if all(segment_gap(a, b, c, d) >= r + rr for a, b in bones)
    ]


def without_fingers(capsules: list, fingers: tuple) -> list:
    """A hand's capsules (``Dancer.capsules``) without the three bones of each of ``fingers``."""
    gone = {len(FINGERS) + 3 * FINGERS.index(f) + j for f in fingers for j in range(3)}
    return [c for i, c in enumerate(capsules) if i not in gone]


def grip_crossed(hers: int, his: int) -> bool:
    """SOLVER 17.23: whether a pair of the joined hands' capsules (``Dancer.capsules``' order)
    is one that closes past each other: a bone of her four fingers and a bone of his
    forefinger."""
    n = len(FINGERS)
    return n <= hers < n + 3 * n and n <= his < n + 3


def close_hand(
    me: Dancer,
    side: str,
    posed: dict,
    fingers: tuple,
    curl: tuple,
    against: list,
    given: dict[str, float] | None = None,
) -> None:
    """Close the named fingers (or "thumb", from where it is) toward the palm, each joint by
    the whole-finger rule against ``against``, at most ``curl`` degrees a joint; with ``given``
    (17.18) set to those curls and tested once (``Dancer.give_finger``)."""
    s = ARMS[side]
    palm = me.palm(side, posed)
    for f in fingers:
        first = f"{f}_01_{s}"
        opened = posed[first] if f == "thumb" else None  # a thumb from where it was opened
        hinge = me.hinge(first, posed, palm, opened)  # 17.18: one axis a finger
        if given is not None:
            me.give_finger(f, s, posed, hinge, given, against, None, opened)
            continue
        for j, angle in enumerate(curl, start=1):
            name = f"{f}_0{j}_{s}"
            start = opened if j == 1 else None
            me.curls[s][name] = me._curl(name, posed, palm, angle, against, None, start, hinge)


# His fingers drawn in toward each other at the knuckle, about the palm's normal (degrees):
# side by side, as fingers holding something are, not parallel at the rest spacing.
CUP_CONVERGE = {"index": ("middle", 38.0), "ring": ("middle", 10.0), "pinky": ("ring", 22.0)}


def converge_fingers(me: Dancer, s: str, posed: dict) -> None:
    """SOLVER 20.13 item 25: each finger of CUP_CONVERGE turned toward its neighbour at the
    knuckle, about the palm's normal, by its degrees."""
    n = me.palm("left" if s == "l" else "right", posed)
    for finger, (toward, degrees) in CUP_CONVERGE.items():
        if degrees <= 0.0:
            continue
        name = f"{finger}_01_{s}"
        m = posed[name]
        target = me.tip(f"{toward}_01_{s}", posed)  # the neighbour's second joint
        best = None
        for sign in (1.0, -1.0):
            turned = rotate_about(m, n, sign * math.radians(degrees))
            trial = {**posed, name: turned}
            tip = me.tip(name, trial)
            d = (tip - target).length
            if best is None or d < best[0]:
                best = (d, turned)
        posed[name] = best[1]
        for j in (2, 3):
            posed[f"{finger}_0{j}_{s}"] = me.carried(f"{finger}_0{j}_{s}", posed)


def close_together(
    me: Dancer,
    side: str,
    posed: dict,
    against: dict[str, list],
    curl: tuple,
    given: dict[str, float] | None = None,
) -> None:
    """SOLVER 20.13 item 25, the cup: the four fingers closed side by side, from where
    ``converge_fingers`` drew them. Each knuckle closes only as far as the one that stops
    first (``against``: finger -> the capsules it closes against), then each finger's other
    joints by the whole-finger rule, at most ``curl``. With ``given`` (17.18) set to those
    curls instead."""
    s = ARMS[side]
    palm = me.palm(side, posed)
    starts = {f: posed[f"{f}_01_{s}"] for f in against}
    hinges = {f: me.hinge(f"{f}_01_{s}", posed, palm, starts[f]) for f in against}
    if given is not None:
        for f, caps in against.items():
            me.give_finger(f, s, posed, hinges[f], given, caps, None, starts[f])
        return
    reached = []
    for f, caps in against.items():
        name = f"{f}_01_{s}"
        reached.append(me._curl(name, dict(posed), palm, curl[0], caps, None, starts[f], hinges[f]))
    angles = [max(min(reached), 0.0), *curl[1:]]
    for f, caps in against.items():
        for j, angle in enumerate(angles, start=1):
            name, st = f"{f}_0{j}_{s}", starts[f] if j == 1 else None
            me.curls[s][name] = me._curl(name, posed, palm, angle, caps, None, st, hinges[f])


def grip_candidates() -> list[tuple[int, int, int, int]]:
    """17.15 and 17.21 A1: the grip's candidates, (the plane turned, her tilt, his shelf, his
    roll), degrees."""
    return [
        (yaw, tilt, shelf, roll)
        for yaw in range(-GRIP_YAW_MOST, GRIP_YAW_MOST + 1, GRIP_YAW_STEP)
        for tilt in range(GRIP_TILT_LEAST, GRIP_TILT_MOST + 1, GRIP_TILT_STEP)
        for shelf in range(0, GRIP_SHELF_MOST + 1, GRIP_SHELF_STEP)
        for roll in range(-GRIP_ROLL_MOST, GRIP_ROLL_MOST + 1, GRIP_ROLL_STEP)
    ]


def grip_near(c: tuple) -> float:
    """How far a grip candidate is from the wish (plane 0, tilt 90, shelf 30, roll 0); shelf and
    roll weigh GRIP_HALF."""
    yaw, tilt, shelf, roll = c
    return (
        abs(yaw)
        + abs(tilt - GRIP_TILT_WISH)
        + GRIP_HALF * (abs(shelf - GRIP_SHELF_WISH) + abs(roll))
    )


def grip_dirs(across, wish, right, c: tuple) -> tuple:
    """17.15 and 17.21 A1: a grip candidate's directions. ``across``: from his hand toward hers,
    level; ``wish``: his fingers' wish (up); ``right``: his chest's right; ``c``: (the plane
    turned about the vertical, her tilt, his shelf, his roll), degrees. His palm's normal is
    ``across`` turned by the plane, then lifted from level by the shelf; his fingers the wish
    in that plane, turned about the normal by the roll; her fingers lean from his toward his
    thumb by the tilt. Returns unit (his palm's normal, his fingers, toward his thumb in the
    plane, her fingers). Plain tuples and math."""

    def unit(v):
        n = math.sqrt(sum(x * x for x in v))
        return tuple(x / n for x in v) if n > 1e-12 else (0.0, 0.0, 0.0)

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b, strict=True))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    def off(v, n):  # v less its part along the unit n
        k = dot(v, n)
        return tuple(x - k * y for x, y in zip(v, n, strict=True))

    yaw, tilt, shelf, roll = (math.radians(x) for x in c)
    a = unit((across[0], across[1], 0.0))
    level = (
        a[0] * math.cos(yaw) - a[1] * math.sin(yaw),
        a[0] * math.sin(yaw) + a[1] * math.cos(yaw),
        0.0,
    )
    normal = unit((level[0] * math.cos(shelf), level[1] * math.cos(shelf), math.sin(shelf)))
    his = unit(off(wish, normal))
    side = cross(normal, his)
    his = unit(
        tuple(h * math.cos(roll) + s * math.sin(roll) for h, s in zip(his, side, strict=True))
    )
    toward = off(off(right, normal), his)
    toward = unit(toward) if dot(toward, toward) > 1e-12 else cross(his, normal)
    hers = unit(
        tuple(h * math.cos(tilt) + t * math.sin(tilt) for h, t in zip(his, toward, strict=True))
    )
    return normal, his, toward, hers


def grip_choice(excess: list[dict]) -> tuple[tuple, int, float, int]:
    """17.21 A2: one grip candidate for the clip, from each sample's excess (the fingers past
    their wrists' reach, per candidate). Each sample takes the candidate nearest the wish with
    the least excess (``grip_near``); kept is the one taken most often among those with no
    excess at any sample, or, if there is none, the one with the least excess summed over the
    clip; ties to the nearest the wish. Returns (the candidate kept, the samples with no excess
    with it, its largest excess, how many candidates the samples took)."""
    taken = collections.Counter(min(s, key=lambda c: (s[c], grip_near(c))) for s in excess)
    every = list(excess[0])
    free = [c for c in every if all(s[c] <= 0.0 for s in excess)]
    if free:
        kept = max(free, key=lambda c: (taken[c], -grip_near(c)))
    else:
        kept = min(every, key=lambda c: (sum(s[c] for s in excess), grip_near(c)))
    return kept, sum(1 for s in excess if s[kept] <= 0.0), max(s[kept] for s in excess), len(taken)


def grip_excess(lead: Dancer, lp, lf, lt, le, foll: Dancer, fp, ff, ft, fe) -> dict:
    """17.21 A2: at one sample, per grip candidate, how far either hand's fingers bend past
    WRIST_BEND less GRIP_BEND_SPARE from their forearm (radians, 0 within it), with the arms
    posed as ``join_hands`` poses them; the poses given are not changed."""
    lp, fp = dict(lp), dict(fp)
    lead.pose_arm("left", lp, lf, lt["left"], le["left"])
    foll.pose_arm("right", fp, ff, ft["right"], fe["right"])
    his_fore = (lt["left"] - lp["lowerarm_l"].translation).normalized()
    her_fore = (ft["right"] - fp["lowerarm_r"].translation).normalized()
    across, wish = -ft["hold"]["right"][0], lt["hold"]["left"][1]
    right = lead.chest(lp)[2]
    limit = WRIST_BEND - GRIP_BEND_SPARE
    out = {}
    for c in grip_candidates():
        _, his, _, hers = grip_dirs(tuple(across), tuple(wish), tuple(right), c)
        out[c] = max(
            his_fore.angle(Vector(his), 0.0) - limit, her_fore.angle(Vector(hers), 0.0) - limit, 0.0
        )
    return out


def join_build(
    lead: Dancer,
    lp,
    lf,
    lt,
    le,
    foll: Dancer,
    fp,
    ff,
    ft,
    fe,
    choice: tuple,
    shift: float = 0.0,
) -> tuple[Vector, Vector, Vector]:
    """The joined hands built once, at the square pose (SOLVER 17.14, 17.15, 17.21; 20.13 item
    25: ``join_hands`` carries them through the clip as one rigid thing). ``shift``: her
    fingers this much further toward his forefinger in the web (item 25 (a)). Returns his
    thumb's opening axis and the two hands' fingers' directions (his, hers) that 17.21's wrist
    limit is read against; the thumbs are left to ``thumb_over``. The grip's plane, her tilt,
    his shelf and his roll: ``choice``, the clip's one candidate (``grip_choice``); his left
    hand open, its thumb opened in his palm's plane, the plane read from his bones; her palm on it,
    against his, her fingers turned toward his thumb, slid along them until her knuckles are
    GRIP_WEB short of the edge of his palm between index knuckle and thumb; her thumb lifted
    off his palm; parted along the shared normal by the depth of palm in palm;
    then closed in order: her four fingers over the web, his four round her hand's edge."""
    straight = (0.0, 0.0, 0.0)
    across = -ft["hold"]["right"][0]  # from his hand toward hers
    lead.pose_arm("left", lp, lf, lt["left"], le["left"])
    foll.pose_arm("right", fp, ff, ft["right"], fe["right"])

    # 1. 17.21 A2: the clip's one candidate (``grip_choice`` over ``grip_excess``): the plane,
    # her tilt, his shelf and his roll.
    normal, his, _, hers_dir = (
        Vector(v)
        for v in grip_dirs(
            tuple(across), tuple(lt["hold"]["left"][1]), tuple(lead.chest(lp)[2]), choice
        )
    )
    tilt = choice[1]
    his_dir = his  # (`his` is reused for his hand's capsules below)

    # 17.14, 1: his hand open, his thumb opened in his palm's plane away from his index.
    lead.pose_hand("left", lp, normal, his, straight)
    converge_fingers(lead, "l", lp)
    _, n, _, _ = palm_plane(lead, "left", lp)
    index = lp["index_01_l"].translation - lp["hand_l"].translation
    thumb = lp["thumb_01_l"].translation - lp["hand_l"].translation
    his_axis = n * (1 if n.dot(index.cross(thumb)) > 0 else -1)
    open_thumb(lead, "l", lp, his_axis, GRIP_THUMB_OPEN)
    middle, n, his_fingers, toward = palm_plane(lead, "left", lp)

    # 17.14, 2 and 17.15, 2: her palm on his plane, slid toward his thumb.
    rest = foll.palm_rest["r"]
    along, aside = (rest[0][0] + rest[-1][0]) / 3, (rest[0][1] + rest[-1][1]) / 3
    knuckle = ((rest[0][0] + rest[-1][0]) / 6, (rest[0][1] + rest[-1][1]) / 6)
    t = math.radians(tilt)
    hers = (his_fingers * math.cos(t) + toward * math.sin(t)).normalized()
    side_h = hers.cross(-n)
    mid = middle + n * (2 * PALM_RADIUS)
    k0 = mid + hers * knuckle[0] + side_h * knuckle[1]
    edge0 = lp["index_01_l"].translation
    edge = lp["thumb_01_l"].translation - edge0
    e1, e2 = his_fingers, n.cross(his_fingers)

    def flat(v: Vector) -> tuple[float, float]:
        return v.dot(e1), v.dot(e2)

    (a, c), (b, d), (x, y) = flat(hers), flat(-edge), flat(edge0 - k0)
    det = a * d - b * c
    slide = (x * d - b * y) / det - GRIP_WEB if abs(det) > 1e-9 else 0.0
    web = -(edge - n * edge.dot(n)).normalized()  # along his web, toward his forefinger
    mid = mid + hers * slide + web * shift

    def place_her(mid: Vector) -> Vector:
        wrist = mid - hers * along - side_h * aside
        foll.pose_arm("right", fp, ff, wrist, fe["right"])
        foll.pose_hand("right", fp, -n, hers, straight)
        back = foll.palm("right", fp)  # her thumb lifted off his palm: toward her hand's back
        th = fp["thumb_03_r"].translation - fp["thumb_01_r"].translation
        open_thumb(foll, "r", fp, th.cross(-back), GRIP_HER_THUMB_OPEN)
        return wrist

    wrist = place_her(mid)
    GRIP_PLANE_LEFT[0] = max(GRIP_PLANE_LEFT[0], foll.palm("right", fp).angle(-n, 0.0))

    # 17.14, 4: parted along the shared normal by the depth of palm in palm.
    mine = lt["left"]
    for _ in range(GRIP_APART_TRIES):
        depth = hand_part_depth(lead, lp, foll, fp)
        if depth <= GRIP_APART_DONE:
            break
        mine = mine - n * (depth / 2)
        mid = mid + n * (depth / 2)
        lead.pose_arm("left", lp, lf, mine, le["left"])
        lead.pose_hand("left", lp, normal, his, straight)
        converge_fingers(lead, "l", lp)
        his_axis = n * (1 if n.dot(index.cross(thumb)) > 0 else -1)
        open_thumb(lead, "l", lp, his_axis, GRIP_THUMB_OPEN)
        wrist = place_her(mid)
    GRIP_APART_SHORT[0] = max(GRIP_APART_SHORT[0], hand_part_depth(lead, lp, foll, fp))
    lt["left"], ft["right"] = mine, wrist
    CUP["measure"] = grip_fingers_in(lead, lp, foll, fp)
    # 17.15, 3: closed in order, each by the whole-finger rule.
    mine_c, hers_c = None, None
    # 17.23: her fingers lie across his forefinger, which held it straight up out of the hold
    # and bent hers back. The two close past each other: her four fingers on his hand less his
    # forefinger, his forefinger on her hand less her four fingers (``grip_crossed``).
    # 20.13 item 25: her fingers fold over the web, between his thumb and forefinger; his thumb's
    # two outer bones (the last two capsules) come onto them after, so they close past those.
    his = without_fingers(lead.capsules("left", lp), FINGERS[:1])[:-2]
    close_hand(foll, "right", fp, FINGERS, GRIP_HERS_OVER, his, hers_c)
    whole = foll.capsules("right", fp)
    hers = without_fingers(whole, FINGERS)
    close_together(
        lead,
        "left",
        lp,
        {f: hers if f == "index" else whole for f in FINGERS},
        CURL_GRIP_HIS,
        mine_c,
    )
    return his_axis, his_dir, hers_dir


CUP_THUMB_PAD = 0.015  # m: (a) his thumb's pad within this of the backs of her fingers
CUP_THUMB_IN = 0.003  # m: no part of his thumb deeper than this in her hand (GRIP_IN)
CUP_THUMB_OVER = 0.01  # m: its tip no higher than her highest knuckle by more
CUP_WIDE_SPARE = 0.001  # m: the bundle turned to this much inside CUP_WIDE
CUP_WEB_SHIFTS = tuple(i / 1000 for i in range(11))  # m: her fingers toward his forefinger
CUP_THUMB_TURNS = tuple(
    a / 2 for a in range(-100, 50, 5)
)  # degrees about his palm's normal, from opened
CUP_THUMB_FIRST = range(-40, 85, 5)  # degrees at its first joint


def posed_hands(lead: Dancer, lp: dict, foll: Dancer, fp: dict) -> dict:
    """The joined hands' points from the poses being laid, as ``cup_hands`` reads them from the
    keyed bones: role -> wrist and each finger's knuckle, joints and tip (plain tuples)."""
    out = {}
    for role, me, posed, s in (("leader", lead, lp, "l"), ("follower", foll, fp, "r")):
        h = {"wrist": tuple(posed[f"hand_{s}"].translation)}
        for f in ("thumb",) + FINGERS:
            pts = [tuple(posed[f"{f}_0{j}_{s}"].translation) for j in (1, 2, 3)]
            h[f] = pts + [tuple(me.tip(f"{f}_03_{s}", posed))]
        out[role] = h
    return out


def bundle_width(lead: Dancer, lp: dict, foll: Dancer, fp: dict, right: Vector) -> float:
    """The joined hands' width along ``right`` (level, unit), as ``cup_checks`` reads it: every
    finger's and thumb's joints and tips of both hands."""
    along = []
    for me, posed, s in ((lead, lp, "l"), (foll, fp, "r")):
        for f in ("thumb",) + FINGERS:
            for j in (1, 2, 3):
                along.append(posed[f"{f}_0{j}_{s}"].translation.dot(right))
            along.append(me.tip(f"{f}_03_{s}", posed).dot(right))
    return max(along) - min(along)


def thumb_over(
    lead: Dancer, lp: dict, foll: Dancer, fp: dict, axis: Vector, outer: bool
) -> tuple[float, float, float, float] | None:
    """SOLVER 20.13 item 25 (a): his thumb closed down over the backs of her fingers' first
    segments, outside her fold, never in her palm. Searched from where it was opened: turned in
    his palm's plane (``axis``, CUP_THUMB_TURNS) and at its first joint (CUP_THUMB_FIRST), its
    other two joints closing by the whole-finger rule against her hand, at most THUMB_HOLD.
    Kept: no bone deeper than CUP_THUMB_IN in her hand, its tip no higher than her highest
    knuckle by more than CUP_THUMB_OVER, its pad (the last bone) outside her fingers' first
    segments (farther from his palm) and within CUP_THUMB_PAD of them; the nearest. With
    ``outer`` the pad goes along the outer side of her forefinger instead (all its bones).
    The bundle no wider than CUP_WIDE with it (``bundle_width``, across his chest).
    Returns (the pad's gap, the depth, the tip over her knuckle, m; the turn kept, degrees),
    or None where no pose passes (the thumb is then left as it was)."""
    right = lead.chest(lp)[2].copy()
    right.z = 0.0
    right.normalize()
    hers = foll.capsules("right", fp)
    hand = hers[:-3]  # her thumb closes after, beside his
    base = len(hers) - 3 - 3 * len(FINGERS)  # the palm's capsules come first
    near = hers[base : base + 3] if outer else [hers[base + 3 * i] for i in range(len(FINGERS))]
    top = max(fp[f"{f}_01_r"].translation.z for f in FINGERS)
    r = FINGER_RADIUS[lead.role]
    palm = lead.palm("left", lp)
    centre = palm_centre(lp, "l")
    names = [f"thumb_0{j}_l" for j in (1, 2, 3)]
    start = lp[names[0]]
    best = None
    for a in CUP_THUMB_TURNS:
        for f1 in CUP_THUMB_FIRST:
            trial = dict(lp)
            trial[names[0]] = start
            open_thumb(lead, "l", trial, axis, math.radians(a))
            opened = trial[names[0]]
            hinge = lead.hinge(names[0], trial, palm, opened)
            if hinge is None:
                continue
            trial[names[0]] = rotate_about(opened, hinge, math.radians(f1))
            curls = [float(f1)]
            for name, most in zip(names[1:], THUMB_HOLD[1:], strict=True):
                curls.append(lead._curl(name, trial, palm, most, hers, None, None, hinge))
            bones = [(trial[n].translation, lead.tip(n, trial)) for n in names]
            deep = max(rr + r - segment_gap(b0, b1, c, d) for b0, b1 in bones for c, d, rr in hand)
            over = bones[-1][1].z - top
            if deep > CUP_THUMB_IN or over > CUP_THUMB_OVER:
                continue
            p0, p1 = bones[-1]
            pad = (p0 + p1) / 2
            gap, outside = math.inf, False
            for c, d, rr in near:
                g = segment_gap(p0, p1, c, d) - r - rr
                if g < gap:
                    cd = d - c
                    t = max(0.0, min(1.0, (pad - c).dot(cd) / max(cd.dot(cd), 1e-12)))
                    foot = c + cd * t
                    gap, outside = g, (pad - centre).length > (foot - centre).length
            if not outside or gap > CUP_THUMB_PAD:
                continue
            if bundle_width(lead, trial, foll, fp, right) > CUP_WIDE:
                continue
            key = (max(gap, 0.0), abs(a), f1)
            if best is None or key < best[0]:
                best = (key, {n: trial[n] for n in names}, curls, (gap, deep, over, float(a)))
    if best is None:
        return None
    lp.update(best[1])
    for name, c in zip(names, best[2], strict=True):
        lead.curls["l"][name] = c
    return best[3]


# 20.13 item 25 (c): the cup carried as one rigid thing through the clip (``join_hands``).
CUP: dict = {}
CUP_TURN_STEP = 3.0  # degrees a sample, at most, of the bundle's own turn
CUP_TURN_MOST = 60  # degrees either way the bundle may roll or tilt from as built
CUP_TURN_STAY = 0.1  # degrees of the wrists' room a degree of turn must win to be taken
CUP_UP_MOST, CUP_IN_MOST = 0.02, 0.03  # m: the joined point moved up or down, then inward
CUP_MOVE_STEP = 0.003  # m a sample, at most, of the joined point
CUP_BUILD = (0, 90, 15, -15)  # the grip candidate the cup is built with (the second trial's)
CUP_BONES = ["hand"] + [f"{f}_0{j}" for f in ("thumb",) + FINGERS for j in (1, 2, 3)]


def cup_base(lt: dict, ft: dict) -> tuple[Vector, Matrix]:
    """The bundle's frame at a sample before its own turn: the wrists' targets' middle, and
    (columns) across (his hand toward hers, level), the side, up."""
    across = -ft["hold"]["right"][0]
    across = Vector((across.x, across.y, 0.0))
    across = across.normalized() if across.length > 1e-6 else Vector((1.0, 0.0, 0.0))
    side = UP.cross(across)
    return (lt["left"] + ft["right"]) / 2, Matrix((across, side, UP)).transposed()


def cup_turn(roll: float, tilt: float, frame: Matrix) -> Matrix:
    """The bundle's orientation turned (degrees): rolled about its across and tilted about its
    side."""
    x, y = frame.col[0].to_3d(), frame.col[1].to_3d()
    return (
        Matrix.Rotation(math.radians(tilt), 3, y) @ Matrix.Rotation(math.radians(roll), 3, x)
    ) @ frame


def cup_place(point: Vector, rot: Matrix, bone: str) -> Matrix:
    """A bone of the bundle placed with its frame at ``point`` turned ``rot`` (world)."""
    m = rot.to_4x4()
    m.translation = point
    return m @ CUP["rel"][bone]


def cup_wrists(lead, lp, lf, le, foll, fp, ff, fe, point: Vector, rot: Matrix) -> dict:
    """Each wrist's bend with the bundle at ``point`` turned ``rot``: role -> (the fingers'
    direction from the forearm, radians; how far the forearm falls short of the wrist, m)."""
    out = {}
    for role, me, posed, fwd, e, s, side in (
        ("leader", lead, lp, lf, le, "l", "left"),
        ("follower", foll, fp, ff, fe, "r", "right"),
    ):
        hand = cup_place(point, rot, f"hand_{s}").translation
        trial = dict(posed)
        me.pose_arm(side, trial, fwd, hand, e[side])
        elbow = trial[f"lowerarm_{s}"].translation
        fore = hand - elbow
        short = fore.length - me.lengths[f"arm_{s}"][1]
        out[role] = (fore.angle(rot @ CUP["dirs"][role], 0.0), max(short, 0.0))
    return out


def cup_room(wrists: dict) -> float:
    """The worse wrist's room inside 17.21's limit (WRIST_BEND less GRIP_BEND_SPARE), degrees
    (under 0 past it); a forearm that falls short of its wrist counts as far past."""
    limit = WRIST_BEND - GRIP_BEND_SPARE
    room = min(math.degrees(limit - a) for a, _ in wrists.values())
    short = max(sh for _, sh in wrists.values())
    return room if short <= 0.002 else min(room, -90.0 - 1000.0 * short)


def join_hands(
    lead: Dancer,
    lp,
    lf,
    lt,
    le,
    foll: Dancer,
    fp,
    ff,
    ft,
    fe,
    choice: tuple,
    given: dict | None = None,
    measure: list | None = None,
    k: int = 0,
) -> None:
    """SOLVER 20.13 item 25: the joined hands, built once at the first sample laid, the square
    pose (``join_build``, then his thumb over her fingers, ``thumb_over``, her fingers moved up
    to 1 cm in his web where it cannot, then along her forefinger), and carried through the
    clip as one rigid bundle: at every sample turned about the joined point (roll and tilt,
    CUP_TURN_STEP a sample at most) to leave both wrists furthest inside 17.21's limit; where
    no turn has both inside, the point moved up or down (CUP_UP_MOST), then toward the
    shoulders' middle (CUP_IN_MOST). Samples still past are kept in CUP["past"] and printed.
    The turns that keep the bundle within CUP_WIDE across his chest come first. The cup is
    built with CUP_BUILD, not ``choice`` (17.21's per clip): the hands' pose against each other
    is the same in every clip, and the bundle's own turn does what the candidate's turns did.
    ``given`` (17.18) is not used: the curls are the bundle's. ``measure`` (17.19 D) gets
    ``grip_fingers_in`` as built."""
    if "rel" not in CUP:
        lp0, fp0, lc, fc = dict(lp), dict(fp), dict(lead.curls["l"]), dict(foll.curls["r"])
        right = lead.chest(lp)[2].copy()
        right.z = 0.0
        right.normalize()
        radius = {r: FINGER_RADIUS[r] for r in ("leader", "follower")}

        def build(shift: float, outer: bool) -> tuple:
            lp.update(lp0)
            fp.update(fp0)
            lead.curls["l"], foll.curls["r"] = dict(lc), dict(fc)
            lt0, ft0 = dict(lt), dict(ft)
            built = join_build(lead, lp, lf, lt0, le, foll, fp, ff, ft0, fe, CUP_BUILD, shift)
            got = thumb_over(lead, lp, foll, fp, built[0], outer)
            if got is None:  # 17.23 as before, and said
                hers_c = foll.capsules("right", fp)
                thumb_back(lead, "l", lp, built[0], hers_c)
                hers_c = not_in(lead, "l", "thumb", lp, hers_c)
                close_hand(lead, "left", lp, ("thumb",), THUMB_HOLD, hers_c)
            close_hand(foll, "right", fp, ("thumb",), THUMB_GRIP, lead.capsules("left", lp))
            hands = posed_hands(lead, lp, foll, fp)
            m = cup_checks(hands, radius, (0.0, 0.0, 1.0), tuple(right), PALM_RADIUS)
            return got, m["fail"], built

        # (a): her fingers moved up to 1 cm in his web, then his thumb along her forefinger; the
        # first with the whole cup passing, else the one failing the fewest of its checks.
        options = [(sh, False) for sh in CUP_WEB_SHIFTS] + [(0.0, True)]
        tried = []
        for shift, outer in options:
            got, fail, built = build(shift, outer)
            tried.append((got is None, len(fail), shift, outer))
            if os.environ.get("TANGO_CUP_DEBUG"):
                print(f"NOTE CUPDBG web {shift * 100:.2f} outer {outer}: {got} {fail}")
            if got is not None and not fail:
                break
        else:
            _, _, shift, outer = min(tried)
            got, fail, built = build(shift, outer)
        axis, his, hers = built
        print(
            "NOTE cup (20.13 item 25 a) his thumb: "
            + (
                "no pose over her fingers; closed as 17.23 has it"
                if got is None
                else f"pad {got[0] * 100:.1f} cm off the backs of her "
                f"{'forefinger' if outer else 'fingers'} (<= {CUP_THUMB_PAD * 100:.1f}), "
                f"{max(got[1], 0) * 100:.1f} cm in her hand (<= {CUP_THUMB_IN * 100:.1f}), tip "
                f"{got[2] * 100:+.1f} cm on her highest knuckle (<= +{CUP_THUMB_OVER * 100:.0f}); "
                f"her fingers {shift * 100:.2f} cm further into his web; turned {got[3]:+.0f} deg"
            )
            + f"; as built the cup {'passes' if not fail else 'FAILS ' + ', '.join(fail)}"
            + f" ({bundle_width(lead, lp, foll, fp, right) * 100:.1f} cm wide)"
        )
        point, frame = cup_base(lt, ft)
        joined = (palm_centre(lp, "l") + palm_centre(fp, "r")) / 2
        inv = frame.to_4x4()
        inv.translation = joined
        inv = inv.inverted()
        CUP["rel"] = {
            f"{b}_{s}": inv @ posed[f"{b}_{s}"]
            for posed, s in ((lp, "l"), (fp, "r"))
            for b in CUP_BONES
        }
        back = frame.inverted()
        CUP["dirs"] = {"leader": back @ his, "follower": back @ hers}
        CUP["offset"] = back @ (joined - point)
        CUP["points"] = [  # every finger's and thumb's joints and tips, for the width
            inv @ Vector(q)
            for h in posed_hands(lead, lp, foll, fp).values()
            for f in ("thumb",) + FINGERS
            for q in h[f]
        ]
        CUP["curls"] = {"leader": dict(lead.curls["l"]), "follower": dict(foll.curls["r"])}
        CUP["passes"] = []
    if k == 0:
        CUP["prev"] = None
        CUP["passes"].append({"past": [], "turn": 0.0, "moved": 0.0, "room": math.inf})
    stats = CUP["passes"][-1]
    base, frame = cup_base(lt, ft)
    point = base + frame @ CUP["offset"]
    prev = CUP["prev"]
    middle = (lead.shoulder("left", lp) + foll.shoulder("right", fp)) / 2
    inward = middle - point
    inward.z = 0.0
    inward = inward.normalized() if inward.length > 1e-6 else Vector()
    right = lead.chest(lp)[2].copy()
    right.z = 0.0
    right.normalize()

    def wide(rot: Matrix) -> float:  # the bundle's width across his chest, turned so
        along = [(rot @ q).dot(right) for q in CUP["points"]]
        return max(along) - min(along)

    def best_turn(at: Vector) -> tuple[float, float, float]:
        if prev is None:
            step, reach = 5, CUP_TURN_MOST // 5
            grid = [
                (a * step, b * step)
                for a in range(-reach, reach + 1)
                for b in range(-reach, reach + 1)
            ]
        else:
            step = CUP_TURN_STEP / 3
            grid = [
                (prev[0] + a * step, prev[1] + b * step)
                for a in range(-3, 4)
                for b in range(-3, 4)
                if abs(prev[0] + a * step) <= CUP_TURN_MOST
                and abs(prev[1] + b * step) <= CUP_TURN_MOST
            ]
        best = None
        for r, t in grid:
            room = cup_room(
                cup_wrists(lead, lp, lf, le, foll, fp, ff, fe, at, cup_turn(r, t, frame))
            )
            moved = abs(r) + abs(t) if prev is None else abs(r - prev[0]) + abs(t - prev[1])
            # Both wrists inside first, then the bundle within its width, then the most room (past
            # 15 degrees of it, stay put).
            over = max(wide(cup_turn(r, t, frame)) - CUP_WIDE + CUP_WIDE_SPARE, 0.0)
            score = (min(room, 0.0), -round(over, 4), min(room, 15.0) - CUP_TURN_STAY * moved)
            if best is None or score > best[0]:
                best = (score, room, r, t)
        return best[1:]

    held = Vector() if prev is None else prev[2]
    room, roll, tilt = best_turn(point + held)
    shift = held
    if room >= 0.0 and held.length > 0.0:  # moved back toward as built while it can be
        back = held - held.normalized() * min(CUP_MOVE_STEP, held.length)
        got = best_turn(point + back)
        if got[0] >= 0.0:
            (room, roll, tilt), shift = got, back
    if room < 0.0:  # 20.13 item 25 (c) 3: up or down, then inward
        tries = [UP * dz for dz in (0.005, -0.005, 0.01, -0.01, 0.015, -0.015, 0.02, -0.02)]
        tries += [
            UP * dz + inward * di
            for di in (0.01, 0.02, 0.03)
            for dz in (0.0, 0.01, -0.01, 0.02, -0.02)
        ]
        for want in tries:
            t = want
            if prev is not None and (want - held).length > CUP_MOVE_STEP:
                t = held + (want - held).normalized() * CUP_MOVE_STEP
            got = best_turn(point + t)
            if got[0] > room:
                (room, roll, tilt), shift = got, t
            if room >= 0.0:
                break
    if prev is not None:
        stats["turn"] = max(stats["turn"], abs(roll - prev[0]), abs(tilt - prev[1]))
    CUP["prev"] = (roll, tilt, shift)
    stats["moved"] = max(stats["moved"], shift.length)
    stats["room"] = min(stats["room"], room)
    rot = cup_turn(roll, tilt, frame)
    at = point + shift
    if room < 0.0:
        w = cup_wrists(lead, lp, lf, le, foll, fp, ff, fe, at, rot)
        stats["past"].append((k, *(math.degrees(w[r][0]) for r in ("leader", "follower"))))
    hand_l, hand_r = cup_place(at, rot, "hand_l"), cup_place(at, rot, "hand_r")
    lead.pose_arm("left", lp, lf, hand_l.translation, le["left"])
    foll.pose_arm("right", fp, ff, hand_r.translation, fe["right"])
    lt["left"], ft["right"] = hand_l.translation, hand_r.translation
    for posed, s in ((lp, "l"), (fp, "r")):
        for b in CUP_BONES:
            posed[f"{b}_{s}"] = cup_place(at, rot, f"{b}_{s}")
    lead.curls["l"].update(CUP["curls"]["leader"])
    foll.curls["r"].update(CUP["curls"]["follower"])
    if measure is not None:
        measure.append(CUP["measure"])


def cup_walk_report() -> None:
    """20.13 item 25 (c): the bundle's turn and the joined point's move, as the last laying
    kept them, and every sample where a wrist is still past its limit."""
    if not CUP.get("passes"):
        return
    st = CUP["passes"][-1]
    limit = math.degrees(WRIST_BEND - GRIP_BEND_SPARE)
    print(
        f"NOTE cup (20.13 item 25 c) through the clip: the bundle turned at most "
        f"{st['turn']:.1f} deg a sample (<= {CUP_TURN_STEP:.0f}); the joined point moved "
        f"{st['moved'] * 100:.1f} cm at most; the worse wrist's least room {st['room']:.1f} deg "
        f"inside {limit:.0f}; {len(st['past'])} samples past"
    )
    for k, his, hers in st["past"][:40]:
        print(
            f"NOTE cup (20.13 item 25 c) PAST sample {k}: his wrist {his:.1f}, hers {hers:.1f} deg"
        )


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


def cut_poses(poses: dict, n: int) -> dict:
    """A poses file cut to its first ``n`` samples: every list as long as the clip is cut."""
    total = poses["samples"]
    n = max(1, min(n, total))

    def cut(v):
        if isinstance(v, dict):
            return {k: cut(x) for k, x in v.items()}
        if isinstance(v, list) and len(v) == total:
            return [cut(x) for x in v[:n]]
        if isinstance(v, list):
            return [cut(x) for x in v]
        return v

    out = cut(poses)
    out["samples"] = n
    return out


def main() -> None:
    argv = sys.argv[sys.argv.index("--") + 1 :]
    poses = json.loads(Path(argv[0]).read_text(encoding="utf-8"))
    if os.environ.get("TANGO_BAKE_SAMPLES"):  # a trial of the clip's first samples only
        poses = cut_poses(poses, int(os.environ["TANGO_BAKE_SAMPLES"]))
        print(f"NOTE trial: only the first {poses['samples']} samples baked (TANGO_BAKE_SAMPLES)")
    stem = Path(argv[1]).resolve()
    MAP_FILE["path"] = stem.with_suffix(".maps.txt")  # the maps of 17.8 and 17.10, in full
    MAP_FILE["path"].unlink(missing_ok=True)
    metrics = json.loads((Path(bpy.data.filepath).parent / "rig_metrics.json").read_text())
    recorder = Recorder()
    try:
        n, dancers = bake(poses, metrics, recorder, trace="--trace" in argv)
    except BaseException:
        if PENDING_OUT:  # 20.13, item 3: what the try printed before it failed
            sys.stdout = PENDING_OUT[0]
            sys.stdout.write(PENDING_OUT[1].getvalue())
        raise
    print("BAKED", n, "frames")
    contacts = CONTACTS["now"]
    contacts.posed(posed_measure(dancers, contacts))
    contacts.report()
    quality(dancers, poses, "--trace" in argv)
    anim = stem.with_suffix(".anim.json")
    doc = recorder.document(poses)
    # What this motion was baked from: the poses file's hash (output.fingerprint), so that a
    # steps.json from another solve is never shown or published with it.
    doc["source"] = hashlib.sha256(Path(argv[0]).read_bytes()).hexdigest()[:16]
    doc["contacts"] = dict(CONTACT_TABLE)  # SOLVER 17.2, for `tango anim contacts`
    doc["shoe_floor"] = dict(SHOE_FLOOR)  # SOLVER 18.4, 1
    if CLEAR_FAIL:  # SOLVER 17.3: the publish gate refuses the clip
        doc["clear_fail"] = dict(CLEAR_FAIL)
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
        # "auto": the stills from the side, the worst still from where its part shows (17.2).
        auto = view == "auto"

        def set_view(v: str) -> None:
            stage(poses, v)
            for obj in bpy.data.objects:  # her hair covers his hand
                if obj.name.startswith("follower.") and obj.get("MhObjectType") == "Hair":
                    obj.hide_render = v in ("hand", "back_hand")

        if counts:
            for one in ["side"] if auto else view.split(","):  # several views, one bake
                set_view(one)
                for path in render_stills(stem, counts, poses, one):
                    print("PNG", path)
        view = view.split(",")[0]
        if worst:
            # The deepest of a resting hand, an embracing arm or the joined hands in the
            # partner, else mid-clip.
            count = WORST.get(
                "count", poses["u0"] + poses["samples"] / poses["samples_per_count"] / 2
            )
            print(f"NOTE worst still at count {count:.2f}: {WORST.get('what', 'mid-clip')}")
            view = WORST.get("view", "side") if auto else view
            set_view(view)
            (path,) = render_stills(stem, [count], poses, view)
            target = path.with_name(f"{stem.name}{'' if view == 'side' else '.' + view}.worst.png")
            path.replace(target)
            print("PNG", target)
    if "--mp4" in argv:
        stage(poses)
        render_mp4(stem.with_suffix(".mp4"), poses)
        print("MP4", stem.with_suffix(".mp4"))


main()
