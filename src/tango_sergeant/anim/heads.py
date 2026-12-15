"""The heads' nearness from the poses alone (SOLVER 20.12, item 5).

The bake measures, on every third sample, each head's points (skin and hair) against the
partner's outer surface, and prints the nearest as "head nearness (20.11, item 13)". This is
that measure without Blender, so content can be tried in ``tango anim check``: the bones from
the hips to the head are posed as ``bake.Dancer.pose_body`` poses them (the lean over the
spine, the neck taking back what the hips out add, the head's turn, both heads turned to look
past each other), from the characters' rest bones, head points and surface as
``blender/heads.py`` measured them once (``tango anim heads``). Each head point is taken back
to the rest pose through the partner's nearest bone, as the bake's probe does, and its
distance is to the nearest surface vertex's plane.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .pose import DancerPoses, Poses

SPINE = ("spine_01", "spine_02", "spine_03")
NECK = ("neck_01", "head")
PROBE = (
    "pelvis",
    "spine_01",
    "spine_02",
    "spine_03",
    "neck_01",
    "head",
    "clavicle_l",
    "clavicle_r",
)
FORWARD = np.array([0.0, -1.0, 0.0])  # the characters face -Y at rest
UP = np.array([0.0, 0.0, 1.0])
LOOK_PAST = math.radians(35)  # bake.LOOK_PAST
HEAD_LIMIT = math.radians(75)  # bake.HEAD_LIMIT
NECK_BACK_MOST = math.radians(40)  # bake.NECK_BACK_MOST
EVERY = 3  # bake.QUALITY_EVERY: every third sample is measured
FAR = 0.10  # m: surface further from a head's box than this is not looked at


def _translate(v) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = v
    return m


def _rotation(angle: float, axis) -> np.ndarray:
    """4x4 turn by ``angle`` about the unit ``axis`` through the origin."""
    x, y, z = axis
    c, s, t = math.cos(angle), math.sin(angle), 1.0 - math.cos(angle)
    m = np.eye(4)
    m[:3, :3] = [
        [t * x * x + c, t * x * y - s * z, t * x * z + s * y],
        [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
        [t * x * z - s * y, t * y * z + s * x, t * z * z + c],
    ]
    return m


def _about(m: np.ndarray, angle: float, axis) -> np.ndarray:
    """``m`` turned about ``axis`` through its head (bake.tilt; bake.twist about UP)."""
    head = m[:3, 3].copy()
    return _translate(head) @ _rotation(angle, axis) @ _translate(-head) @ m


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


def _signed_angle(a: np.ndarray, b: np.ndarray) -> float:
    """Angle from ``a`` to ``b`` about UP (bake.signed_angle)."""
    a = a - UP * (a @ UP)
    b = b - UP * (b @ UP)
    if np.linalg.norm(a) < 1e-6 or np.linalg.norm(b) < 1e-6:
        return 0.0
    return math.atan2(float(UP @ np.cross(a, b)), float(a @ b))


@dataclass
class Rig:
    """One character's upper body at rest, as ``blender/heads.py`` measured it."""

    rest: dict[str, np.ndarray]
    rest_inv: dict[str, np.ndarray]
    parent: dict[str, str | None]
    tail: dict[str, np.ndarray]
    eyes: np.ndarray
    head: np.ndarray  # (n, 4) homogeneous, world at rest
    head_bone: list[str]
    surface: np.ndarray  # (m, 3) at rest
    normals: np.ndarray  # (m, 3)

    @classmethod
    def of(cls, doc: dict) -> Rig:
        rest = {b: np.array(m, dtype=float) for b, m in doc["rest"].items()}
        head = np.array(doc["head"], dtype=float)
        surface = np.array(doc["surface"], dtype=float)
        return cls(
            rest=rest,
            rest_inv={b: np.linalg.inv(m) for b, m in rest.items()},
            parent=doc["parent"],
            tail={b: np.array(t, dtype=float) for b, t in doc["tail"].items()},
            eyes=np.array(doc["eyes"], dtype=float),
            head=np.column_stack([head, np.ones(len(head))]),
            head_bone=list(doc["head_bone"]),
            surface=surface[:, :3],
            normals=surface[:, 3:],
        )

    def hip_center(self) -> np.ndarray:
        return (self.rest["thigh_l"][:3, 3] + self.rest["thigh_r"][:3, 3]) / 2

    def carried(self, name: str, posed: dict[str, np.ndarray]) -> np.ndarray:
        p = self.parent[name]
        if p is None or p not in posed:
            return self.rest[name].copy()
        return posed[p] @ self.rest_inv[p] @ self.rest[name]

    def delta(self, posed: dict[str, np.ndarray], name: str) -> np.ndarray:
        return posed[name] @ self.rest_inv[name]

    def gaze(self, posed: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
        d = self.delta(posed, "head")
        look = d[:3, :3] @ FORWARD
        return (d @ np.append(self.eyes, 1.0))[:3], look / np.linalg.norm(look)


def load(path: Path) -> dict[str, Rig] | None:
    if not path.exists():
        return None
    doc = json.loads(path.read_text(encoding="utf-8"))
    return {role: Rig.of(doc[role]) for role in ("leader", "follower")}


def _neck_back(full, closed, toward, lean: float, out: float, neck: float) -> float:
    """bake.neck_back."""
    if out <= 0.0 or neck <= 1e-6:
        return 0.0
    d = max(float((full - closed) @ toward), 0.0)
    s = math.sin((lean - out) / 2) - d / neck
    return min(max(lean / 2 - math.asin(max(-1.0, min(1.0, s))), 0.0), NECK_BACK_MOST)


def _stood_up(m: np.ndarray, rest_inv: np.ndarray, share: float) -> np.ndarray:
    """bake.stood_up."""
    up = (m @ rest_inv)[:3, :3] @ UP
    axis = np.cross(up, UP)
    if np.linalg.norm(axis) < 1e-9:
        return m
    angle = math.acos(max(-1.0, min(1.0, float(up @ UP) / np.linalg.norm(up))))
    return _about(m, angle * share, axis / np.linalg.norm(axis))


def pose_upper(rig: Rig, d: DancerPoses, k: int) -> dict[str, np.ndarray]:
    """The hips to the head at sample ``k``, as bake.Dancer.pose_body poses them."""
    posed: dict[str, np.ndarray] = {}
    yaw = float(d.pelvis_yaw[k])
    body = _rotation(yaw + math.pi / 2, UP)
    posed["pelvis"] = (
        _translate(d.pelvis[k]) @ body @ _translate(-rig.hip_center()) @ rig.rest["pelvis"]
    )
    cy = float(d.chest_yaw[k])
    chest = _wrap(cy - yaw)
    lean0 = float(d.lean[k])
    ix, iy = d.intent[k]
    incline = np.array([lean0 * math.cos(cy) + ix, lean0 * math.sin(cy) + iy, 0.0])
    lean = float(np.linalg.norm(incline))
    toward = incline / lean if lean > 1e-9 else np.array([math.cos(cy), math.sin(cy), 0.0])
    axis = np.cross(UP, toward)
    axis = axis / np.linalg.norm(axis)
    out = min(float(d.lean_out[k]), lean) if d.lean_out is not None else 0.0
    back = 0.0
    closed = dict(posed)
    if out > 1e-6:
        for name in SPINE:
            m = _about(rig.carried(name, closed), chest / len(SPINE), UP)
            closed[name] = _about(m, (lean - out) / len(SPINE), axis)
    for name in SPINE:
        m = _about(rig.carried(name, posed), chest / len(SPINE), UP)
        posed[name] = _about(m, lean / len(SPINE), axis)
    if out > 1e-6:
        neck_len = float(np.linalg.norm(rig.rest[NECK[1]][:3, 3] - rig.rest[NECK[0]][:3, 3]))
        back = _neck_back(
            rig.carried(NECK[0], posed)[:3, 3] - posed[SPINE[-1]][:3, 3],
            rig.carried(NECK[0], closed)[:3, 3] - closed[SPINE[-1]][:3, 3],
            toward,
            lean,
            out,
            neck_len,
        )
    head = _wrap(float(d.head_yaw[k]) - cy)
    for name, more in zip(NECK, (-back, back), strict=True):
        m = _about(rig.carried(name, posed), head / len(NECK), UP)
        posed[name] = _about(m, -lean / len(NECK) + more, axis)
    if out > 1e-6:
        posed[NECK[1]] = _stood_up(posed[NECK[1]], rig.rest_inv[NECK[1]], min(out / lean, 1.0))
    for side in "lr":
        posed[f"clavicle_{side}"] = rig.carried(f"clavicle_{side}", posed)
    return posed


def _turn_head(posed: dict[str, np.ndarray], angle: float) -> None:
    """bake.Dancer.turn_head."""
    neck, head = NECK
    old = posed[neck]
    posed[neck] = _about(old, angle / 2, UP)
    posed[head] = _about(posed[neck] @ np.linalg.inv(old) @ posed[head], angle / 2, UP)


def look_past(a: Rig, ap: dict, b: Rig, bp: dict) -> None:
    """bake.look_past: each head turned, if it must, to look past the partner's eyes."""
    turns = []
    for me, mine, other, theirs in ((a, ap, b, bp), (b, bp, a, ap)):
        eye, look = me.gaze(mine)
        them = other.gaze(theirs)[0]
        need = _signed_angle(look, them - eye) + LOOK_PAST
        if need > 0:
            chest = mine["spine_03"][:3, :3] @ me.rest_inv["spine_03"][:3, :3] @ FORWARD
            now = _signed_angle(chest, look)
            need = min(need, max(0.0, HEAD_LIMIT - now))
        turns.append(max(0.0, need))
    _turn_head(ap, turns[0])
    _turn_head(bp, turns[1])


def head_points(rig: Rig, posed: dict[str, np.ndarray]) -> np.ndarray:
    """(n, 3): the head's points, each carried by the bone it follows."""
    out = np.empty((len(rig.head), 3))
    bones = np.array(rig.head_bone)
    for name in set(rig.head_bone):
        sel = bones == name
        out[sel] = (rig.head[sel] @ rig.delta(posed, name).T)[:, :3]
    return out


def gaps(points: np.ndarray, rig: Rig, posed: dict[str, np.ndarray]) -> np.ndarray:
    """Each point's distance from ``rig``'s posed surface (negative inside), taken back to
    rest through the nearest probe bone as the bake's probe does; nan further than FAR."""
    best = np.full(len(points), np.inf)
    inv = np.zeros((len(points), 4, 4))
    for name in PROBE:
        delta = rig.delta(posed, name)
        head = posed[name][:3, 3]
        seg = (delta @ np.append(rig.tail[name], 1.0))[:3] - head
        ll = float(seg @ seg)
        rel = points - head
        k = np.zeros(len(points)) if ll < 1e-12 else np.clip(rel @ seg / ll, 0.0, 1.0)
        dist = np.linalg.norm(rel - k[:, None] * seg, axis=1)
        closer = dist < best
        best[closer] = dist[closer]
        inv[closer] = np.linalg.inv(delta)
    q = np.einsum("nij,nj->ni", inv, np.column_stack([points, np.ones(len(points))]))[:, :3]
    lo, hi = q.min(axis=0) - FAR, q.max(axis=0) + FAR
    near = np.all((rig.surface >= lo) & (rig.surface <= hi), axis=1)
    out = np.full(len(points), np.nan)
    if not near.any():
        return out
    s, n = rig.surface[near], rig.normals[near]
    square = (q * q).sum(axis=1)[:, None] + (s * s).sum(axis=1)[None, :] - 2.0 * q @ s.T
    j = np.argmin(square, axis=1)
    diff = q - s[j]
    dist = np.linalg.norm(diff, axis=1)
    # The distance is to the nearest vertex (they are VOXEL apart: at a head's few cm from
    # the surface that is the surface's distance within a millimetre); its side is the
    # vertex's normal's. Not the vertex's plane: at an open edge of the clothes (the collar)
    # the plane is near where the surface is not.
    along = np.einsum("ij,ij->i", diff, n[j])
    gap = np.where(along >= 0.0, dist, -dist)
    out[dist < FAR] = gap[dist < FAR]
    return out


def describe(near: dict[str, tuple[float, float]]) -> str:
    """``tango anim check``'s head line, as the bake's "head nearness" note reads."""
    parts = []
    for role, (gap, count) in near.items():
        if not math.isfinite(gap):
            parts.append(f"{role}'s head never within {FAR * 100:.0f} cm of the partner")
        else:
            way = "from" if gap >= 0 else "into"
            parts.append(
                f"{role}'s head {abs(gap) * 100:.1f} cm {way} the partner at count {count:.2f}"
            )
    return "heads at their nearest (20.12, item 5): " + "; ".join(parts)


def nearness(poses: Poses, rigs: dict[str, Rig]) -> dict[str, tuple[float, float]]:
    """Per role: (nearest gap of its head to the partner's surface, m, negative inside; its
    count), on every EVERY-th sample as the bake measures. inf if never within FAR."""
    partner = {"leader": "follower", "follower": "leader"}
    best = {role: (math.inf, 0.0) for role in rigs}
    spc = poses.samples_per_count
    for k in range(0, len(poses.u), EVERY):
        posed = {role: pose_upper(rigs[role], poses.dancer(role), k) for role in rigs}  # type: ignore[arg-type]
        look_past(rigs["leader"], posed["leader"], rigs["follower"], posed["follower"])
        for role, rig in rigs.items():
            other = partner[role]
            g = gaps(head_points(rig, posed[role]), rigs[other], posed[other])
            if np.all(np.isnan(g)):
                continue
            here = float(np.nanmin(g))
            if here < best[role][0]:
                best[role] = (here, float(poses.u[0] + k / spc))
    return best
