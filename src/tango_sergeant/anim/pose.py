"""Sample a solved couple into pose arrays (SOLVER sections 4.4-4.7, 5 and 7).

Everything is sampled at ``samples_per_count`` from ``u = -first_window`` (the first step's
preparation) to ``u = total - first_window``, so one clip holds one repetition plus its rest and
repeats seamlessly: the next repetition's first preparation is the end of this clip's rest.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..choreo.model import Role
from .curves import erode_smooth, smoothstep, wrap
from .lead import intention, leads, windows
from .params import Body, Motion
from .solve import Couple, Dancer, Problem, chest_at, other

FEET = ("LF", "RF")
SIDES = {"left": 1.0, "right": -1.0}
RISE_STEP = math.radians(0.5)  # grid for the heel-rise search, refined by bisection
# m: SOLVER 20.11, item 6, a free foot's hold on the hips past astride; the ruling allows 3 cm
# at her landings, 1 cm of it left to the smoothing (erode_smooth) of the hips' height.
ASTRIDE_SLACK = 0.02
LIFT_RATE = 0.50  # m a count: item 6, a free foot's rise from the floor, and its fall to it
# SOLVER 20.12, item 2 (drawn_along): a foot shown sooner or later on its own way goes along it
# at most this many times as fast, its shown time eased over this many samples either side.
DRAWN_RATE = 4.0
DRAWN_SMOOTH = 3
REACHING = 0.05  # m: a foot that lands at least this far behind where it set off reaches back
# SOLVER 20.11, item 9: a peeled foot that leaves the floor lets go of its peel, and turns to
# the travelling foot's yaw, at most 20 degrees an anim sample (15 a count) each; its heel does
# not come down while its toe (the ball) is within TOE_CLEAR of the floor.
PEEL_RATE = math.radians(20.0) * 15  # radians a count
TOE_CLEAR = 0.03


@dataclass
class DancerPoses:
    pelvis: np.ndarray  # (n, 3): x, y, hip-joint height
    pelvis_yaw: np.ndarray  # the hips, with the contra-body twist
    chest_yaw: np.ndarray
    head_yaw: np.ndarray
    ball: dict[str, np.ndarray]  # foot -> (n, 3)
    foot_yaw: dict[str, np.ndarray]
    pitch: dict[str, np.ndarray]  # with the heel rise of SOLVER 4.7
    contact: dict[str, np.ndarray]  # bool
    ankle: dict[str, np.ndarray]  # (n, 3)
    hip: dict[str, np.ndarray]  # hip joints (n, 3)
    shoulder: dict[str, np.ndarray]  # "left"/"right" -> (n, 3)
    hand: dict[str, np.ndarray]  # IK targets, clamped to arm's reach
    elbow: dict[str, np.ndarray]  # elbow pole targets
    frame_error: dict[str, np.ndarray]  # how far each hand falls short of its target
    stand: float  # standing hip height
    lower: np.ndarray  # explicit knee bend (step `lower`)
    heading: np.ndarray  # the hips heading without the twist: frames, loops, cameras
    lean: np.ndarray  # radians, toward the chest yaw, above the hip joints (SOLVER 4.5)
    # (n, 2): radians along the room axes, added to the lean: the lead comes first (SOLVER 4.8)
    intent: np.ndarray
    torso: float  # hip joints to the upper spine, m
    # radians: the share of `lean` over the closed lean, for her hips out (SOLVER 20.11, item
    # 4); the bake's neck takes it back (item 10). None where there is none.
    lean_out: np.ndarray | None = None

    def tilt(self) -> np.ndarray:
        """(n, 2): the whole incline above the hips, the lean toward the chest plus the
        intention, as an angle along each room axis."""
        c, s = np.cos(self.chest_yaw), np.sin(self.chest_yaw)
        return np.column_stack([self.lean * c, self.lean * s]) + self.intent

    def spine(self, tilt: np.ndarray | None = None) -> np.ndarray:
        """(n, 3): the upper-spine point, ``torso`` above the hip joints' centre along the
        incline."""
        tilt = self.tilt() if tilt is None else tilt
        angle = np.hypot(tilt[:, 0], tilt[:, 1])
        unit = tilt / np.maximum(angle, 1e-12)[:, None]
        reach = self.torso * np.sin(angle)
        return np.column_stack(
            [
                self.pelvis[:, 0] + reach * unit[:, 0],
                self.pelvis[:, 1] + reach * unit[:, 1],
                self.pelvis[:, 2] + self.torso * np.cos(angle),
            ]
        )


@dataclass
class Poses:
    name: str
    u: np.ndarray
    samples_per_count: int
    content_counts: int
    total_counts: int
    leader: DancerPoses
    follower: DancerPoses
    loop: dict[str, float]
    problems: list[Problem] = field(default_factory=list)
    her_steps: list[dict] = field(default_factory=list)  # SOLVER 20.11, item 13 (her_steps)
    # SOLVER 20.13, items 4 and 7: per sample, the leader's `open` and `hips_out` in force (m,
    # check 5's open_in_force and hips_out_in_force added) where her hand keeps one place: the
    # stretches opened by a step of a figure in `embrace.keep_place` (keep_place); None in a
    # clip without one.
    keep_place: np.ndarray | None = None
    # SOLVER 20.13, item 10: the same, over the stretches whose kept place is the mean of the
    # reach rule's alone (item 4 without item 5; `embrace.keep_place_mean`); None if none.
    keep_place_mean: np.ndarray | None = None

    def dancer(self, role: Role) -> DancerPoses:
        return self.leader if role == "leader" else self.follower

    def index(self, u: float) -> int:
        return int(round((u - self.u[0]) * self.samples_per_count))


def rest_angle(body: Body) -> float:
    """The shoe's tilt: the heel already raises the foot's rear."""
    return math.asin(min(1.0, body.heel_height / body.ball_to_heel))


def ankle_offset(body: Body, pitch: float) -> tuple[float, float]:
    """Ankle relative to the ball in the foot's vertical plane (forward, up), SOLVER 4.6.

    As the heel rises the ankle moves up and forward over the ball.
    """
    alpha = rest_angle(body) - pitch  # pitch is negative when the heel rises
    d, a = body.ball_to_ankle, body.ankle_height
    return (-d * math.cos(alpha) + a * math.sin(alpha), d * math.sin(alpha) + a * math.cos(alpha))


def standing_height(body: Body, motion: Motion) -> float:
    return ankle_offset(body, 0.0)[1] + motion.hips.stand * body.leg


def _ankles(body: Body, ball: np.ndarray, yaw: np.ndarray, pitch: np.ndarray) -> np.ndarray:
    alpha = rest_angle(body) - pitch
    d, a = body.ball_to_ankle, body.ankle_height
    fwd = -d * np.cos(alpha) + a * np.sin(alpha)
    up = d * np.sin(alpha) + a * np.cos(alpha)
    return np.column_stack(
        [ball[:, 0] + fwd * np.cos(yaw), ball[:, 1] + fwd * np.sin(yaw), ball[:, 2] + up]
    )


def _hip_joints(pelvis_xy: np.ndarray, yaw: np.ndarray, half: float) -> dict[str, np.ndarray]:
    out = {}
    for foot, side in (("LF", 1.0), ("RF", -1.0)):
        out[foot] = np.column_stack(
            [
                pelvis_xy[:, 0] - side * half * np.sin(yaw),
                pelvis_xy[:, 1] + side * half * np.cos(yaw),
            ]
        )
    return out


def _reach_height(
    body: Body,
    reach: float | np.ndarray,
    hip_xy: np.ndarray,
    ball: np.ndarray,
    yaw: np.ndarray,
    rise: np.ndarray,
) -> np.ndarray:
    """Greatest hip height at which the leg reaches the ankle, per sample (heel rise ``rise``)."""
    ankle = _ankles(body, ball, yaw, -rise)
    dxy = np.hypot(hip_xy[:, 0] - ankle[:, 0], hip_xy[:, 1] - ankle[:, 1])
    return ankle[:, 2] + np.sqrt(np.clip(reach * reach - dxy * dxy, 0.0, None))


def heel_rise(
    body: Body,
    motion: Motion,
    hip_xy: np.ndarray,
    ball: np.ndarray,
    yaw: np.ndarray,
    scripted_pitch: np.ndarray,
    wanted: np.ndarray,
    reach: np.ndarray | None = None,
) -> np.ndarray:
    """SOLVER 4.7: the heel rise each sample needs for the hips to stay at ``wanted``.

    The smallest rise in ``[scripted, max(scripted, allowed)]`` that lets the leg reach with the
    hips at ``wanted``; if none does, the rise in that range that allows the greatest height.
    ``reach`` is the leg's limit per sample (SOLVER 12, A1); by default ``hips.reach``.
    """
    if reach is None:
        reach = np.full(len(ball), motion.hips.reach * body.leg)
    scripted = np.maximum(0.0, -scripted_pitch)
    max_rise = max(0.0, math.radians(motion.pitch.max_sole) - rest_angle(body))
    flat = ankle_offset(body, 0.0)[0]
    flat_x = ball[:, 0] + flat * np.cos(yaw)
    flat_y = ball[:, 1] + flat * np.sin(yaw)
    behind = -((flat_x - hip_xy[:, 0]) * np.cos(yaw) + (flat_y - hip_xy[:, 1]) * np.sin(yaw))
    fade = np.array([smoothstep(0.0, motion.pitch.rise_fade, b) for b in behind])
    upper = np.maximum(scripted, max_rise * fade)
    rise = scripted.copy()
    need = _reach_height(body, reach, hip_xy, ball, yaw, scripted) < wanted - 1e-12
    grid = np.arange(0.0, max_rise + RISE_STEP / 2, RISE_STEP)
    for k in np.nonzero(need & (upper > scripted + 1e-12))[0]:
        lo, hi = float(scripted[k]), float(upper[k])
        cands = np.concatenate([[lo], grid[(grid > lo) & (grid < hi)], [hi]])
        heights = _reach_height(
            body,
            float(reach[k]),
            np.repeat(hip_xy[k : k + 1], len(cands), axis=0),
            np.repeat(ball[k : k + 1], len(cands), axis=0),
            np.repeat(yaw[k : k + 1], len(cands)),
            cands,
        )
        fits = np.nonzero(heights >= wanted[k])[0]
        if len(fits) == 0:
            rise[k] = cands[int(np.argmax(heights))]
            continue
        j = int(fits[0])
        a, b = float(cands[j - 1]), float(cands[j])  # j > 0: the scripted rise does not fit
        one = (hip_xy[k : k + 1], ball[k : k + 1], yaw[k : k + 1])
        for _ in range(30):
            mid = (a + b) / 2
            if _reach_height(body, float(reach[k]), *one, np.array([mid]))[0] >= wanted[k]:
                b = mid
            else:
                a = mid
        rise[k] = b
    return rise


def knee_give(
    body: Body,
    motion: Motion,
    hips_xy: dict[str, np.ndarray],
    ball: dict[str, np.ndarray],
    yaw: dict[str, np.ndarray],
    scripted: dict[str, np.ndarray],
    contact: dict[str, np.ndarray],
    share: dict[str, np.ndarray],
) -> np.ndarray:
    """SOLVER 19.8, 8: how far his pelvis comes down per sample, m: hips.give of what the
    standing bend alone would give, each foot on the floor counted by its share of the weight
    (lowest with the feet apart and the weight between them, nothing over one foot), and
    hips.give_max at most."""
    h = motion.hips
    if h.give <= 0.0:
        return np.zeros(len(next(iter(ball.values()))))
    length = h.stand * body.leg  # the standing leg, hip joint to ankle
    flat = ankle_offset(body, 0.0)[1]
    alone = np.zeros(len(next(iter(ball.values()))))
    for foot in FEET:
        ankle = _ankles(body, ball[foot], yaw[foot], scripted[foot])
        dxy = np.hypot(hips_xy[foot][:, 0] - ankle[:, 0], hips_xy[foot][:, 1] - ankle[:, 1])
        height = ankle[:, 2] + np.sqrt(np.clip(length * length - dxy * dxy, 0.0, None))
        drop = np.clip(flat + length - height, 0.0, None)
        alone += np.where(contact[foot], share[foot], 0.0) * drop
    return np.minimum(h.give * alone, h.give_max)


def weight_share(d: Dancer, u: np.ndarray) -> dict[str, np.ndarray]:
    """Each foot's share of the weight per sample: ω of SOLVER 4.4 for the foot the body goes to,
    1 - ω for the one it leaves; a foot off the floor carries nothing."""
    to_new = {foot: np.zeros_like(u) for foot in FEET}
    to_new[d.start_weighted] = np.ones_like(u)
    for shift in d.shifts:
        w = _ease(shift.t0, shift.t1, u)
        after = u >= shift.t0
        new, old = shift.to_foot, other(shift.to_foot)
        to_new[new] = np.where(after, w, to_new[new])
        to_new[old] = np.where(after, 1.0 - w, to_new[old])
    return to_new


def _ease(t0: float, t1: float, u: np.ndarray) -> np.ndarray:
    """smoothstep(t0, t1, u) for an array."""
    if t1 <= t0:
        return (u >= t1).astype(float)
    x = np.clip((u - t0) / (t1 - t0), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def contra_twist(d: Dancer, u: np.ndarray, degrees: float) -> np.ndarray:
    """The pelvis's twist on top of the heading (SOLVER 4.4, R1): at the landing of a forward
    step the hip of the reaching leg has gone with it, -sigma * contra; at a back step +sigma *
    contra; at anything else, and on a pivot, 0. A replace (the foot lands where it stood) keeps
    the value of the landing before it, whatever its action: no leg has reached. Eased from one
    landing to the next, and from the last round to the first, since a clip loops."""
    c = math.radians(degrees)
    marks: list[tuple[float, float | None]] = []
    for r in sorted(d.landings, key=lambda r: r.land):
        if r.foot is None or (marks and r.land <= marks[-1][0]):
            continue
        s = 1.0 if r.foot == "LF" else -1.0
        value: float | None = 0.0
        if r.replace:
            value = None
        elif r.pivot is None and r.action == "fwd":
            value = -s * c
        elif r.pivot is None and r.action == "back":
            value = s * c
        marks.append((r.land, value))
    if not marks:
        return np.zeros_like(u)
    known = [v for _, v in marks if v is not None]
    held = known[-1] if known else 0.0  # a replace first in the clip holds the last round's value
    keys: list[tuple[float, float]] = []
    for land, v in marks:
        held = held if v is None else v
        keys.append((land, held))
    period = float(u[-1] - u[0])
    keys = [(keys[-1][0] - period, keys[-1][1]), *keys, (keys[0][0] + period, keys[0][1])]
    psi = np.zeros_like(u)
    for (t0, v0), (t1, v1) in zip(keys, keys[1:], strict=False):
        inside = (u >= t0) & (u < t1)
        psi[inside] = v0 + (v1 - v0) * _ease(t0, t1, u[inside])
    psi[u >= keys[-1][0]] = keys[-1][1]
    return psi


def hip_release(heading: np.ndarray, own: np.ndarray, partner: np.ndarray, h) -> np.ndarray:
    """SOLVER 18.5, A: how far her pelvis gives back toward him from her heading (the standing
    foot's line), radians, per sample: release * sin(d) * smoothstep(from, full, |d|), ``d``
    the angle from her heading to him, clamped to a quarter turn. The turn is in her hip joint."""
    if h.release == 0.0:
        return np.zeros(len(heading))
    aim = np.arctan2(partner[:, 1] - own[:, 1], partner[:, 0] - own[:, 0])
    d = np.clip(np.arctan2(np.sin(aim - heading), np.cos(aim - heading)), -math.pi / 2, math.pi / 2)
    ramp = _ease(math.radians(h.release_from), math.radians(h.release_full), np.abs(d))
    return math.radians(h.release) * np.sin(d) * ramp


def _spans(free: np.ndarray) -> list[tuple[int, int]]:
    """The runs of True in ``free``: (first, past the last)."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], free.astype(int), [0]])))
    return list(zip(edges[0::2].tolist(), edges[1::2].tolist(), strict=True))


def _rate_limited(values: np.ndarray, a: int, b: int, most: float) -> np.ndarray:
    """``values[a:b]`` smoothed, the samples either side held, until no step is over ``most``
    (or as near as the span allows)."""
    out = values.copy()
    lo, hi = max(a - 1, 0), min(b, len(values) - 1)
    for _ in range(2000):
        seg = out[lo : hi + 1]
        if np.abs(np.diff(seg)).max(initial=0.0) <= most + 1e-9:
            break
        inner = 0.25 * seg[:-2] + 0.5 * seg[1:-1] + 0.25 * seg[2:]
        out[lo + 1 : hi] = inner
    return out


def let_go(
    u: np.ndarray,
    contact: np.ndarray,
    scripted: np.ndarray,
    pitch: np.ndarray,
    yaw: np.ndarray,
    ball: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """SOLVER 20.11, item 9: over each span a foot is off the floor, where its peel is let go
    (its pitch comes back toward ``scripted``) faster than PEEL_RATE, the pitch comes back at
    that rate, and only once its ball is TOE_CLEAR off the floor (the ball rises to it at
    LIFT_RATE while the heel waits, and comes back down at that rate after); where its yaw
    turns faster than PEEL_RATE, the turn is spread over the span. Spans within the rates
    are left as they are."""
    if len(u) < 3:
        return pitch, yaw, ball
    dt = float(u[1] - u[0])
    turn, rise = PEEL_RATE * dt, LIFT_RATE * dt
    pitch, yaw, ball = pitch.copy(), yaw.copy(), ball.copy()
    for a, b in _spans(~contact):
        if np.abs(np.diff(yaw[max(a - 1, 0) : min(b, len(u) - 1) + 1])).max(initial=0.0) > turn:
            yaw = _rate_limited(yaw, a, b, turn)
        start = max(a - 1, 0)
        if np.diff(pitch[start : b + 1]).max(initial=0.0) <= turn:
            continue
        z = ball[:, 2].copy()
        q = pitch.copy()
        let = False  # the peel let go: from here on the span is as written (its landing)
        for k in range(a, b):
            pending = not let and k > 0 and q[k - 1] < scripted[k] - 1e-6
            let = let or (k > a and not pending)
            if pending and z[k] < TOE_CLEAR:
                z[k] = max(z[k], min(TOE_CLEAR, (z[k - 1] if k > 0 else 0.0) + rise))
            elif k > a:
                z[k] = max(z[k], z[k - 1] - rise)
            step = turn if let or z[k] >= TOE_CLEAR - 1e-9 else 0.0
            q[k] = min(pitch[k], (q[k - 1] if k > 0 else pitch[k]) + step)
        # It lands as written: back from the contact at the end, the same rates.
        for k in range(b - 1, a - 1, -1):
            nxt_q = pitch[k + 1] if k + 1 < len(u) else q[k]
            nxt_z = ball[k + 1, 2] if k + 1 < len(u) else z[k]
            if k + 1 < b:
                nxt_q, nxt_z = q[k + 1], z[k + 1]
            q[k] = min(pitch[k], max(q[k], nxt_q - turn))
            z[k] = max(ball[k, 2], min(z[k], nxt_z + rise))
        pitch[a:b], ball[a:b, 2] = q[a:b], z[a:b]
    return pitch, yaw, ball


def drawn_along(
    body: Body,
    hip: np.ndarray,
    ball: np.ndarray,
    yaw: np.ndarray,
    pitch: np.ndarray,
    contact: np.ndarray,
    share: np.ndarray,
    reach: np.ndarray,
    height: np.ndarray,
    leg: float,
    max_rise: float,
) -> np.ndarray:
    """SOLVER 20.12, item 2: per sample, the sample of this foot's own track to show (an index
    array, never going back), so that a foot with less than half the weight does not hold the
    hips below ``height`` (per sample: their height less ``level``). Elsewhere each sample is
    its own.

    A foot the hips leave in front of it would hold them down once its ankle is further from
    its hip joint along the floor than ``reach`` (how far a leg of ``leg`` reaches with the hips
    at ``height``); a heel rising would not help, it takes the ankle further on. It is instead
    shown further on its own way, as far as brings it within that reach: it leaves the floor
    sooner and comes in with the hips, and waits, where it is, for its own time to catch up.

    A foot reaching back, behind its hip, that the leg could reach only with the hips lower,
    heel up as far as it goes (``max_rise``), is shown where it was on its way the last time
    it could: it touches when the hips have come back over it far enough, not before."""
    n = len(ball)
    ankle = _ankles(body, ball, yaw, pitch)
    fwd = np.column_stack([np.cos(yaw), np.sin(yaw)])
    off = ankle[:, :2] - hip
    far = np.hypot(off[:, 0], off[:, 1])
    along = np.einsum("ij,ij->i", off, fwd)
    ahead = along > 0.0
    light = ~contact | (share < 0.5)
    # A foot down but not yet weighted since it came down: it is still arriving.
    arriving = ~contact.copy()
    starts = np.zeros(n, dtype=int)  # where each sample's last span of the air began
    start, weighted = 0, True
    for k in range(n):
        if not contact[k]:
            if k == 0 or contact[k - 1]:
                start, weighted = k, False
        else:
            weighted = weighted or share[k] >= 0.5
            arriving[k] = not weighted
        starts[k] = start

    def best(j: np.ndarray, k: int) -> np.ndarray:
        """The highest the hips at sample k could be with the foot as at samples ``j``."""
        rises = np.maximum(-pitch[j], 0.0)
        top = np.full(len(j), -np.inf)
        for share_ in (0.0, 0.5, 1.0):
            rise = rises + (np.maximum(rises, max_rise) - rises) * share_
            at = np.repeat(hip[k : k + 1], len(j), 0)
            top = np.maximum(top, _reach_height(body, leg, at, ball[j], yaw[j], rise))
        return top

    # The end of each sample's own way: where the foot is next down again after leaving.
    lands = np.full(n, n - 1)
    nxt = n - 1
    for k in range(n - 1, -1, -1):
        if contact[k] and k > 0 and not contact[k - 1]:
            nxt = k
        lands[k] = nxt
    behind = np.zeros(n, dtype=bool)
    for k in np.flatnonzero(~ahead & arriving):
        s = starts[k]
        end = lands[s]
        if along[end] - along[s] > -REACHING:
            # Not a step back from the hips: a trailing foot's heel rises for it (4.7), and
            # in a turn a foot can go back in the room while coming forward under the hips.
            continue
        behind[k] = best(np.array([k]), k)[0] < height[k]
    # A foot down counts as leaving only if it leaves before it takes the weight again (a rock
    # step's front foot, light at the far end, is not on its way anywhere).
    leaving = ~contact.copy()
    nxt_up, nxt_weight = n, n
    for k in range(n - 1, -1, -1):
        if not contact[k]:
            nxt_up = k
        elif share[k] >= 0.5:
            nxt_weight = k
        leaving[k] = leaving[k] or nxt_up < nxt_weight
    front = ahead & light & leaving & (far > reach)
    want = np.arange(n)
    if not front.any() and not behind.any():
        return want
    for k in np.flatnonzero(front):
        j = np.arange(k, lands[k] + 1)
        d = np.hypot(ankle[j, 0] - hip[k, 0], ankle[j, 1] - hip[k, 1])
        near = np.flatnonzero(d <= reach[k])
        want[k] = j[near[0]] if len(near) else k
    out = np.maximum.accumulate(want)
    held = np.full(n, n - 1)
    for k in np.flatnonzero(behind):
        j = np.arange(starts[k], k + 1)
        ok = np.flatnonzero(best(j, k) >= height[k])
        held[k] = j[ok[-1]] if len(ok) else starts[k]
    out = np.minimum.accumulate(np.minimum(out, held)[::-1])[::-1].astype(float)
    # Never more than DRAWN_RATE times as fast along its way as it was, nor faster to slow.
    for k in range(1, n):
        out[k] = min(out[k], out[k - 1] + DRAWN_RATE)
    s = DRAWN_SMOOTH
    padded = np.pad(out, s, mode="reflect", reflect_type="odd")
    eased = np.convolve(padded, np.ones(2 * s + 1) / (2 * s + 1), "valid")
    own = np.arange(n, dtype=float)
    eased = np.where(np.abs(eased - own) < 1e-9, own, eased)
    return np.clip(eased, 0.0, n - 1)


def _shown(values: np.ndarray, at: np.ndarray) -> np.ndarray:
    """``values`` (per sample, any trailing shape) at fractional samples ``at``."""
    k = np.clip(np.floor(at).astype(int), 0, len(values) - 2)
    t = (at - k).reshape((-1,) + (1,) * (values.ndim - 1))
    return values[k] * (1.0 - t) + values[k + 1] * t


def _from_contact(contact: np.ndarray, u: np.ndarray) -> np.ndarray:
    """Per sample, the counts to the nearest sample where the foot is in contact (0 there; a
    count past either end where it never is)."""
    far = np.full(len(u), np.inf)
    at = u[contact]
    if len(at):
        k = np.clip(np.searchsorted(at, u), 1, len(at)) - 1
        far = np.minimum(np.abs(u - at[k]), np.abs(u - at[np.minimum(k + 1, len(at) - 1)]))
    return np.minimum(far, 1.0)


def _dancer(
    d: Dancer,
    motion: Motion,
    u: np.ndarray,
    where: str,
    problems: list[Problem],
    pelvis_xy: np.ndarray,
    partner_xy: np.ndarray,
) -> dict:
    body = d.body
    heading = np.array([d.yaw(float(t)) for t in u])
    # Her hips: the heading given back toward him (18.5, A); the chest turns from them.
    hips = heading
    if d.role == "follower":
        hips = heading + hip_release(heading, pelvis_xy, partner_xy, motion.hips)
    pelvis_yaw = hips + contra_twist(d, u, motion.hips.contra)
    lower = np.array([d.lower_at(float(t)) for t in u])
    stand = standing_height(body, motion)
    wanted = stand - lower
    hips_xy = _hip_joints(pelvis_xy, pelvis_yaw, body.hip_width / 2)
    reach = motion.hips.reach * body.leg
    share = weight_share(d, u)
    ball, foot_yaw, pitch, contact, ankle, limit = {}, {}, {}, {}, {}, {}
    scripted_of = {}
    for foot in FEET:
        poses = [d.foot(foot, float(t)) for t in u]  # type: ignore[arg-type]
        ball[foot] = np.array([(p.x, p.y, p.z) for p in poses])
        foot_yaw[foot] = np.array([p.yaw for p in poses])
        scripted_of[foot] = np.array([p.pitch for p in poses])
        contact[foot] = np.array([p.contact for p in poses], dtype=bool)
    if motion.hips.level is not None and d.role == "follower":  # SOLVER 20.12, item 2
        rise = wanted - motion.hips.level - ankle_offset(body, 0.0)[1]
        level = np.sqrt(np.clip((motion.hips.reach * body.leg) ** 2 - rise**2, 0.0, None))
        for foot in FEET:
            k = drawn_along(
                body,
                hips_xy[foot],
                ball[foot],
                foot_yaw[foot],
                scripted_of[foot],
                contact[foot],
                share[foot],
                level,
                wanted - motion.hips.level,
                motion.hips.reach * body.leg,
                max(0.0, math.radians(motion.pitch.max_sole) - rest_angle(body)),
            )
            if np.array_equal(k, np.arange(len(u))):
                continue
            ball[foot], foot_yaw[foot] = _shown(ball[foot], k), _shown(foot_yaw[foot], k)
            scripted_of[foot] = _shown(scripted_of[foot], k)
            contact[foot] = contact[foot][np.rint(k).astype(int)]
    # The feet rise for the height without the knee's give: only the knee gives (19.8, 8).
    for_feet = wanted
    if d.role == "leader":
        wanted = wanted - knee_give(
            body, motion, hips_xy, ball, foot_yaw, scripted_of, contact, share
        )
    raw = wanted.copy()
    for foot in FEET:
        scripted = scripted_of[foot]
        # The leg under the body keeps its bend; a reaching or trailing leg may be long (A1).
        held = np.where(contact[foot], share[foot], 0.0)
        bend = _ease(0.3, 0.7, held)
        h = motion.hips
        own = (h.reach - (h.reach - h.reach_support) * bend) * body.leg
        rise = heel_rise(
            body, motion, hips_xy[foot], ball[foot], foot_yaw[foot], scripted, for_feet, own
        )
        pitch[foot] = np.minimum(scripted, -rise)
        pitch[foot], foot_yaw[foot], ball[foot] = let_go(
            u, contact[foot], scripted, pitch[foot], foot_yaw[foot], ball[foot]
        )
        ankle[foot] = _ankles(body, ball[foot], foot_yaw[foot], pitch[foot])
        dxy = np.hypot(
            hips_xy[foot][:, 0] - ankle[foot][:, 0], hips_xy[foot][:, 1] - ankle[foot][:, 1]
        )
        if np.any(dxy >= reach):
            k = int(np.argmax(dxy))
            problems.append(
                Problem(
                    "error",
                    where,
                    f"{d.role} {foot}: hip to ankle {dxy[k]:.2f} m along the floor exceeds the "
                    f"leg ({reach:.2f} m) at count {u[k]:.2f}",
                )
            )
        limit[foot] = ankle[foot][:, 2] + np.sqrt(np.clip(own * own - dxy * dxy, 0.0, None))
    # SOLVER 20.11, item 6: a free foot (out of contact) holds the hips no lower than standing
    # astride the two feet would (the leg less its height over half the feet apart, and
    # ASTRIDE_SLACK); past that it is the free foot that rises off the floor, not the hips that
    # sink. It rises and comes down at most LIFT_RATE from the floor, so the hips give at the
    # moment the foot leaves it.
    apart = np.linalg.norm(ankle["LF"][:, :2] - ankle["RF"][:, :2], axis=1)
    astride = body.leg - np.sqrt(np.clip(body.leg**2 - (apart / 2) ** 2, 0.0, None))
    floor = wanted - astride - ASTRIDE_SLACK
    cap = {foot: LIFT_RATE * _from_contact(contact[foot], u) for foot in FEET}
    for foot in FEET:
        up = np.minimum(np.maximum(limit[foot], floor), limit[foot] + cap[foot])
        raw = np.minimum(raw, np.where(contact[foot], limit[foot], up))  # (SOLVER 4.4)
    half = int(round(motion.hips.smooth / 2 * motion.samples_per_count))
    height = erode_smooth(raw, half)
    for foot in FEET:
        lift = np.clip(height - limit[foot], 0.0, cap[foot])
        lift = np.where(contact[foot], 0.0, lift)
        ball[foot][:, 2] += lift
        ankle[foot][:, 2] += lift
    hip = {foot: np.column_stack([xy, height]) for foot, xy in hips_xy.items()}
    return dict(
        dancer=d,
        pelvis_xy=pelvis_xy,
        pelvis_yaw=pelvis_yaw,
        heading=heading,
        hips=hips,
        height=height,
        stand=stand,
        lower=lower,
        drop=stand - height,
        ball=ball,
        foot_yaw=foot_yaw,
        pitch=pitch,
        contact=contact,
        ankle=ankle,
        hip=hip,
    )


def _chest(
    pelvis_yaw: np.ndarray,
    own: np.ndarray,
    partner: np.ndarray,
    limit: float,
    u: np.ndarray | None = None,
    spans: list[tuple[float, float, float]] | None = None,
    stretch: float = 0.0,
) -> np.ndarray:
    aim = np.arctan2(partner[:, 1] - own[:, 1], partner[:, 0] - own[:, 0])
    rel = np.array([wrap(a - h) for a, h in zip(aim, pelvis_yaw, strict=True)])
    if u is None or not spans:
        return pelvis_yaw + np.clip(rel, -limit, limit)
    return pelvis_yaw + chest_ahead(pelvis_yaw, rel, u, spans, limit, stretch)


def chest_keep(
    chest: np.ndarray,
    heading: np.ndarray,
    own_xy: np.ndarray,
    partner_xy: np.ndarray,
    keep: float,
    limit: float,
) -> np.ndarray:
    """SOLVER 18.7, A: his chest never points more than ``keep`` (radians) away from the
    bearing to her pelvis, and stays within ``limit`` of his hips. Idle where it already does."""
    d = np.asarray(partner_xy)[:, :2] - np.asarray(own_xy)[:, :2]
    bearing = np.arctan2(d[:, 1], d[:, 0])
    off = np.arctan2(np.sin(bearing - chest), np.cos(bearing - chest))
    over = np.abs(off) > keep
    if not over.any():
        return chest
    out = chest + off - np.clip(off, -keep, keep)
    twist = np.arctan2(np.sin(out - heading), np.cos(out - heading))
    # Within the waist's limit of his hips, keeping the chest's turns (no 2 pi jumps).
    out = out + np.clip(twist, -limit, limit) - twist
    return np.where(over, out, chest)


def chest_ahead(
    hips: np.ndarray,
    rel: np.ndarray,
    u: np.ndarray,
    spans: list[tuple[float, float, float]],
    limit: float,
    stretch: float,
) -> np.ndarray:
    """SOLVER 18.5, B: her chest's turn from her hips, per sample, ``rel`` the angle from her
    hips to him. Inside a span (start, end, ahead) it may lie anywhere the hips will allow
    from now to ``ahead`` later (not past ``end``): [min hips - limit, max hips + limit] over
    that time, relative to now, cut to plus or minus (limit + stretch); the point of it
    nearest him. Elsewhere, within plus or minus limit, as before."""
    out = np.clip(rel, -limit, limit)
    most = limit + stretch
    for start, end, ahead in spans:
        for k in np.flatnonzero((u >= start) & (u <= end)):
            now = (u >= u[k]) & (u <= min(u[k] + ahead, end))
            lo = max(float(hips[now].min() - hips[k]) - limit, -most)
            hi = min(float(hips[now].max() - hips[k]) + limit, most)
            here = min(max(float(rel[k]), lo), hi)
            if abs(rel[k] - here) < abs(rel[k] - out[k]):
                out[k] = here
    return out


def chest_spans(couple: Couple, motion: Motion) -> list[tuple[float, float, float]]:
    """SOLVER 18.5, B: (start, end, ahead) for each of her pivots of chest.lead_from degrees or
    more: from chest.ahead of the step's window before the pivot to its end."""
    c = motion.chest
    if c.ahead == 0.0:
        return []
    wins = windows(couple)
    spans = []
    for rec in couple.follower.landings:
        step = couple.steps[rec.index].step.follower
        if rec.pivot is None or step is None or step.pivot is None:
            continue
        if abs(step.pivot.degrees) >= c.lead_from:
            ahead = c.ahead * wins[rec.index]
            spans.append((rec.pivot[0] - ahead, rec.pivot[1], ahead))
    return spans


def facing_errors(lead: dict | DancerPoses, foll: dict | DancerPoses) -> np.ndarray:
    """Per sample, the larger of the two chests' angles away from the partner (test 5)."""

    def get(d, key):
        return d[key] if isinstance(d, dict) else getattr(d, key)

    worst = np.zeros(len(get(lead, "chest_yaw")))
    for d, p in ((lead, foll), (foll, lead)):
        own = get(d, "pelvis_xy") if isinstance(d, dict) else d.pelvis[:, :2]
        other = get(p, "pelvis_xy") if isinstance(p, dict) else p.pelvis[:, :2]
        aim = np.arctan2(other[:, 1] - own[:, 1], other[:, 0] - own[:, 0])
        off = np.abs(
            np.arctan2(np.sin(aim - get(d, "chest_yaw")), np.cos(aim - get(d, "chest_yaw")))
        )
        worst = np.maximum(worst, off)
    return worst


def _in_force(cues: list, couple: Couple, u: np.ndarray) -> np.ndarray:
    """Per sample, a leader's cue value in force, m: the larger of its value at that moment
    and the one her weight last arrived with (her landing is placed with the value at its
    count, and she comes back in only with her next step with weight)."""
    if not cues:
        return np.zeros(len(u))
    now = np.array([chest_at(cues, float(x))[0] for x in u])
    held = np.zeros(len(u))
    for rec in sorted(couple.follower.landings, key=lambda r: r.land):
        if not rec.transfers or rec.arrive is None:
            continue
        held = np.where(u >= rec.arrive, chest_at(cues, rec.land)[0], held)
    return np.maximum(now, held)


def open_in_force(couple: Couple, u: np.ndarray) -> np.ndarray:
    """Per sample, the leader's `open` in force, m (SOLVER 14, 20.11); 0 closed."""
    return _in_force(couple.opens, couple, u)


def hips_out_in_force(couple: Couple, u: np.ndarray) -> np.ndarray:
    """Per sample, the leader's `hips_out` in force, m (SOLVER 20.11, item 4)."""
    return _in_force(couple.hips_outs, couple, u)


def keep_place(couple: Couple, u: np.ndarray, figures: tuple[str, ...]) -> np.ndarray | None:
    """SOLVER 20.13, items 4 and 7: per sample, `open` and `hips_out` in force (m), over each
    stretch where they are whose opening step belongs to a figure in ``figures`` (in a drill,
    the figure the step came from); 0 elsewhere. None where no stretch is kept."""
    if not figures:
        return None
    opening = open_in_force(couple, u) + hips_out_in_force(couple, u)
    cues = sorted(
        (c for c in couple.opens + couple.hips_outs if c.offset > 0.0), key=lambda c: c.t0
    )
    out = np.zeros(len(u))
    on = np.flatnonzero(opening > 0.0)
    for run in np.split(on, np.flatnonzero(np.diff(on) > 1) + 1) if len(on) else []:
        lo, hi = int(run[0]), int(run[-1])
        before = [c for c in cues if c.t0 <= u[lo] + 1e-9]
        within = [c for c in cues if c.t0 <= u[hi] + 1e-9]
        opener = before[-1] if before else (within[0] if within else None)
        if opener is not None and opener.figure in figures:
            out[lo : hi + 1] = opening[lo : hi + 1]
    return out if np.any(out > 0.0) else None


def mean_kept(motion: Motion) -> tuple[str, ...]:
    """SOLVER 20.13, item 10: the figures whose kept place is the mean of the reach rule's
    alone: those of `embrace.keep_place_mean` that keep a place at all."""
    e = motion.embrace
    return tuple(f for f in e.keep_place_mean if f in e.keep_place)


def hips_out_by(couple: Couple, u: np.ndarray, pelvis_xy: np.ndarray) -> np.ndarray:
    """SOLVER 20.11, item 4: per sample, how far her pelvis really is out by his `hips_out`,
    m. Each landing of hers with weight is placed with the value at its count; between two,
    her pelvis carries it over as far as it has gone from the one support to the next."""
    out = np.zeros(len(u))
    if not couple.hips_outs:
        return out
    was = 0.0
    for s in sorted(couple.follower.shifts, key=lambda s: s.t0):
        value = chest_at(couple.hips_outs, s.land)[0]
        a, b = np.array(s.start), np.array(s.end)
        ab = b - a
        span = float(ab @ ab)
        if span > 1e-12:
            frac = np.clip((pelvis_xy - a) @ ab / span, 0.0, 1.0)
        else:
            frac = (u >= s.t1).astype(float)
        during = (u >= s.t0) & (u <= s.t1)
        out = np.where(during, was + (value - was) * frac, out)
        out = np.where(u > s.t1, value, out)
        was = value
    return out


def embrace_shut(couple: Couple, u: np.ndarray) -> np.ndarray:
    """1 with the embrace closed, falling to 0 as the leader opens it (SOLVER 14)."""
    if not couple.opens:
        return np.ones(len(u))
    return 1.0 - np.array([chest_at(couple.opens, float(x))[1] for x in u])


def embrace_open(errors: np.ndarray) -> np.ndarray:
    """1 while the chests face each other, falling to 0 as they turn away (SOLVER 4.5)."""
    return 1.0 - _ease(math.radians(15.0), math.radians(45.0), errors)


# SOLVER 20.13 item 26: the lean is there walking and in a closing turn, not standing. A dancer
# walks whose pelvis moves faster than WALK_SPEED (m a count) or whose chest turns faster than
# WALK_TURN (degrees a count); a stillness shorter than WALK_PAUSE counts between two moves is
# not a pause. The lean comes in over one count from the first step and goes over one at a pause.
WALK_SPEED = 0.05
WALK_TURN = 20.0
WALK_PAUSE = 1.0


def walk_factor(pelvises: list[np.ndarray], yaws: list[np.ndarray], spc: int) -> np.ndarray:
    """1 while either dancer walks or turns, 0 standing with nothing led; from one to the other
    over one count, eased (SOLVER 20.13 item 26)."""
    n = len(pelvises[0])
    moving = np.zeros(n, dtype=bool)
    for xy in pelvises:
        v = np.linalg.norm(np.diff(xy[:, :2], axis=0), axis=1) * spc
        moving[1:] |= v > WALK_SPEED
        moving[:-1] |= v > WALK_SPEED
    for yaw in yaws:
        d = np.abs(np.angle(np.exp(1j * np.diff(yaw)))) * spc
        moving[1:] |= d > math.radians(WALK_TURN)
        moving[:-1] |= d > math.radians(WALK_TURN)
    on = np.flatnonzero(moving)
    for a, b in zip(on[:-1], on[1:], strict=True):  # a short stillness is not a pause
        if 1 < b - a <= WALK_PAUSE * spc:
            moving[a:b] = True
    m = np.zeros(n)
    for k in range(n):
        last = m[k - 1] if k else float(moving[0])
        m[k] = min(1.0, last + 1.0 / spc) if moving[k] else max(0.0, last - 1.0 / spc)
    return m * m * (3.0 - 2.0 * m)


def chest_front(body) -> float:
    """How far the front of the chest lies ahead of the pelvis, standing upright (SOLVER 4.5;
    20.13 item 26: chest_depth is measured from the upper-spine joint, which lies chest_ahead
    ahead of the pelvis, behind it on the rig)."""
    return body.chest_ahead + body.chest_depth


def _lean(
    lead: dict,
    foll: dict,
    motion: Motion,
    shut: np.ndarray | None = None,
    out: np.ndarray | None = None,
) -> None:
    """Each torso inclines toward its chest yaw, above the hip joints, until the chests touch
    (SOLVER 4.5, R1): reach = (D - contact) / 2, lean = min(asin(reach / torso), max_lean);
    walking and in a closing turn only, not standing (20.13 item 26, ``walk_factor``).
    Over her hips out (``out``, m, SOLVER 20.11 item 4) each leans further by half of it, so
    that the chests stay where they would be, up to chest.max_lean_out."""
    lb, fb = lead["dancer"].body, foll["dancer"].body
    gap = lead["pelvis_xy"] - foll["pelvis_xy"]
    distance = np.hypot(gap[:, 0], gap[:, 1])
    contact = chest_front(lb) + chest_front(fb) - motion.chest.press
    if out is not None:  # 20.11, item 4: the closed lean as if her hips were not out
        distance = distance - out
    reach = np.clip((distance - contact) / 2.0, 0.0, None)
    opened = embrace_open(facing_errors(lead, foll))
    if shut is not None:  # while the embrace is opened (SOLVER 14) both stand upright
        opened = opened * shut
    top = math.radians(motion.chest.max_lean)
    walk = walk_factor(
        [lead["pelvis_xy"], foll["pelvis_xy"]],
        [lead["chest_yaw"], foll["chest_yaw"]],
        motion.samples_per_count,
    )
    for r, body in ((lead, lb), (foll, fb)):
        angle = np.arcsin(np.clip(reach / body.torso, 0.0, 1.0))
        r["lean"] = np.minimum(angle, top) * opened * walk
        r["lean_out"] = None
        if out is not None and np.any(out > 0.0):
            carry = np.sin(r["lean"]) + out / 2.0 / body.torso
            most = math.radians(motion.chest.max_lean_out)
            closed = r["lean"]
            r["lean"] = np.minimum(np.arcsin(np.clip(carry, 0.0, 1.0)), np.maximum(most, closed))
            r["lean_out"] = r["lean"] - closed


def _frame_point(
    origin: np.ndarray, yaw: np.ndarray, x: float, y: float, z: np.ndarray
) -> np.ndarray:
    c, s = np.cos(yaw), np.sin(yaw)
    return np.column_stack([origin[:, 0] + c * x - s * y, origin[:, 1] + s * x + c * y, z])


def sample(couple: Couple, motion: Motion) -> Poses:
    spc = motion.samples_per_count
    n = couple.total_counts * spc + 1
    u = -float(couple.first_window) + np.arange(n) / spc
    problems = list(couple.problems)
    pelvis = {
        role: np.array([couple.dancer(role).pelvis(float(t)) for t in u])  # type: ignore[arg-type]
        for role in ("leader", "follower")
    }
    raw = {
        role: _dancer(
            couple.dancer(role),  # type: ignore[arg-type]
            motion,
            u,
            couple.name,
            problems,
            pelvis[role],
            pelvis[partner],
        )
        for role, partner in (("leader", "follower"), ("follower", "leader"))
    }
    limit = math.radians(motion.chest.limit)
    spans = chest_spans(couple, motion)
    stretch = math.radians(motion.chest.stretch)
    for role, partner in (("leader", "follower"), ("follower", "leader")):
        r, p = raw[role], raw[partner]
        if role == "follower":
            r["chest_yaw"] = _chest(
                r["hips"], r["pelvis_xy"], p["pelvis_xy"], limit, u, spans, stretch
            )
        else:
            r["chest_yaw"] = _chest(r["heading"], r["pelvis_xy"], p["pelvis_xy"], limit)
        if role == "leader" and couple.chest:
            # His led chest (SOLVER 4.4, item 4): his hips plus the offset, blended in from
            # the aiming rule as far as it is led.
            led = np.array([chest_at(couple.chest, float(x)) for x in u])
            scripted = r["heading"] + led[:, 0]
            gap = np.arctan2(np.sin(scripted - r["chest_yaw"]), np.cos(scripted - r["chest_yaw"]))
            r["chest_yaw"] = r["chest_yaw"] + led[:, 1] * gap
        if role == "leader":
            r["chest_yaw"] = chest_keep(
                r["chest_yaw"],
                r["heading"],
                r["pelvis_xy"],
                p["pelvis_xy"],
                math.radians(motion.chest.keep),
                limit,
            )
        r["head_yaw"] = r["chest_yaw"] + math.radians(motion.head[role])
    out = hips_out_by(couple, u, raw["follower"]["pelvis_xy"])
    _lean(raw["leader"], raw["follower"], motion, embrace_shut(couple, u), out)
    intent = intention(leads(couple, motion), u, motion)
    for role in ("leader", "follower"):
        r = raw[role]
        body: Body = r["dancer"].body
        z = body.shoulder_height - r["drop"]
        r["shoulder"] = {
            side: _frame_point(r["pelvis_xy"], r["chest_yaw"], 0.0, k * body.shoulder_width / 2, z)
            for side, k in SIDES.items()
        }
    lead, foll = raw["leader"], raw["follower"]
    emb = motion.embrace
    lead_body, foll_body = lead["dancer"].body, foll["dancer"].body
    targets = {
        ("leader", "right"): _frame_point(
            foll["pelvis_xy"],
            foll["chest_yaw"],
            emb.leader_right[0],
            emb.leader_right[1],
            foll_body.shoulder_height - foll["drop"] + emb.leader_right[2],
        ),
        ("follower", "left"): _frame_point(
            lead["pelvis_xy"],
            lead["chest_yaw"],
            emb.follower_left[0],
            emb.follower_left[1],
            lead_body.shoulder_height - lead["drop"] + emb.follower_left[2],
        ),
    }
    joined = _frame_point(
        lead["pelvis_xy"],
        lead["chest_yaw"],
        emb.joined[0],
        emb.joined[1],
        foll_body.eye_height - foll["drop"] + emb.joined[2],
    )
    targets[("leader", "left")] = joined
    targets[("follower", "right")] = joined
    for role in ("leader", "follower"):
        r = raw[role]
        body = r["dancer"].body
        r["hand"], r["elbow"], r["frame_error"] = {}, {}, {}
        for side, k in SIDES.items():
            shoulder = r["shoulder"][side]
            vec = targets[(role, side)] - shoulder
            length = np.linalg.norm(vec, axis=1)
            short = np.clip(length - body.arm_length, 0.0, None)
            factor = np.where(
                length > body.arm_length, body.arm_length / np.maximum(length, 1e-9), 1.0
            )
            r["hand"][side] = shoulder + vec * factor[:, None]
            r["frame_error"][side] = short
            px, py, pz = emb.elbow_pole
            r["elbow"][side] = _frame_point(
                shoulder, r["chest_yaw"], px, k * py, shoulder[:, 2] + pz
            )
            slides = role == "leader" and side == "right"  # along her back (SOLVER "Embrace")
            limit = motion.embrace.hand_slide if slides else motion.embrace.max_frame_error
            _frame_warning(short, limit, motion, spc, couple.name, f"{role} {side} hand", problems)

    dancers = {}
    for role in ("leader", "follower"):
        r = raw[role]
        dancers[role] = DancerPoses(
            pelvis=np.column_stack([r["pelvis_xy"], r["height"]]),
            pelvis_yaw=r["pelvis_yaw"],
            chest_yaw=r["chest_yaw"],
            head_yaw=r["head_yaw"],
            ball=r["ball"],
            foot_yaw=r["foot_yaw"],
            pitch=r["pitch"],
            contact=r["contact"],
            ankle=r["ankle"],
            hip=r["hip"],
            shoulder=r["shoulder"],
            hand=r["hand"],
            elbow=r["elbow"],
            frame_error=r["frame_error"],
            stand=r["stand"],
            lower=r["lower"],
            heading=r["heading"],
            lean=r["lean"],
            intent=intent,
            torso=r["dancer"].body.torso,
            lean_out=r.get("lean_out"),
        )
    loop = _loop(dancers["leader"], dancers["follower"], motion, couple.name, problems)
    return Poses(
        couple.name,
        u,
        spc,
        couple.content_counts,
        couple.total_counts,
        dancers["leader"],
        dancers["follower"],
        loop,
        problems,
        her_steps(couple),
        keep_place(couple, u, motion.embrace.keep_place),
        keep_place(couple, u, mean_kept(motion)),
    )


def her_steps(couple: Couple) -> list[dict]:
    """SOLVER 20.11, items 13 and 17: her steps, for the bake's notes on the heads, each with
    its landing and what it is (figure, step and action)."""
    out: list[dict] = []
    for s in couple.steps:
        f = s.step.follower
        if f is None:
            continue
        where = f"{s.figure} step {s.step_in_figure + 1}" if s.figure else f"{s.kind} step"
        out.append({"land": round(float(s.land), 5), "what": f"{where}, {f.action}"})
    return out


def _frame_warning(
    short: np.ndarray,
    limit: float,
    motion: Motion,
    spc: int,
    where: str,
    what: str,
    problems: list[Problem],
) -> None:
    over = short > limit
    longest = run = 0
    for flag in over:
        run = run + 1 if flag else 0
        longest = max(longest, run)
    if longest / spc > motion.embrace.frame_error_counts:
        problems.append(
            Problem(
                "warning",
                where,
                f"{what} misses its embrace point by up to {short.max():.2f} m for "
                f"{longest / spc:.2f} counts",
            )
        )


def _loop(
    lead: DancerPoses, foll: DancerPoses, motion: Motion, where: str, problems: list[Problem]
) -> dict[str, float]:
    """The rigid transform that carries the first sample onto the last (applied per repeat)."""
    dyaw = float(lead.heading[-1] - lead.heading[0])
    c, s = math.cos(dyaw), math.sin(dyaw)
    p0, p1 = lead.pelvis[0, :2], lead.pelvis[-1, :2]
    tx = float(p1[0] - (c * p0[0] - s * p0[1]))
    ty = float(p1[1] - (s * p0[0] + c * p0[1]))
    worst = 0.0
    for d, role in ((lead, "leader"), (foll, "follower")):
        for arr in [d.pelvis[:, :2]] + [d.ball[f][:, :2] for f in FEET]:
            a, b = arr[0], arr[-1]
            mapped = (c * a[0] - s * a[1] + tx, s * a[0] + c * a[1] + ty)
            worst = max(worst, math.hypot(b[0] - mapped[0], b[1] - mapped[1]))
        # Heights, and angles as the distance they move a point at the body's own scale: yaws
        # of the hips and chest at half the hip width, yaw and pitch of a foot at its heel.
        body = motion.rig.body(role)  # type: ignore[arg-type]
        worst = max(worst, abs(float(d.pelvis[-1, 2] - d.pelvis[0, 2])))
        for arr, lever in [
            (d.pelvis_yaw, body.hip_width / 2),
            (d.chest_yaw, body.hip_width / 2),
        ] + [(d.foot_yaw[f], body.ball_to_heel) for f in FEET]:
            worst = max(worst, abs(float(arr[-1] - arr[0] - dyaw)) * lever)
        for f in FEET:
            worst = max(worst, abs(float(d.pitch[f][-1] - d.pitch[f][0])) * body.ball_to_heel)
    return {"dx": tx, "dy": ty, "dyaw": dyaw, "error": worst}
