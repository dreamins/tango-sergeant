"""Motion solver (docs/SOLVER.md sections 2-6): where the couple's feet, hips and chests are.

Each dancer is solved step by step into piecewise motions that can be evaluated at any animation
time ``u`` (in counts). The leader is solved first and is authoritative; each follower landing is
moved to where her body must be for the embrace, and the size of that correction is checked.
``anim.pose.sample`` turns the result into arrays (and adds the heel rise of SOLVER 4.7).
"""

from __future__ import annotations

import bisect
import dataclasses
import math
from collections.abc import Callable
from dataclasses import dataclass, field

from ..choreo.expand import ExpandedStep, expand_sequence, pad_to_phrase
from ..choreo.load import Library
from ..choreo.model import (
    COUNTS,
    Cue,
    Figure,
    Foot,
    Role,
    RoleStep,
    Sequence,
    Step,
    Weights,
    other,
)
from ..choreo.validate import end_lane, end_weights
from .curves import (
    Monotone,
    Vec,
    add,
    bezier2,
    clamp,
    dist,
    hermite,
    lerp,
    minjerk,
    progress,
    rotate,
    scale,
    smoothstep,
    sub,
    wrap,
)
from .params import Body, Motion

LANE_ACTIONS = frozenset({"fwd", "back", "side"})  # SOLVER 5: the leader's travelling steps
EPS = 1e-9
# A pivot this small turns the foot about its ball with the support point still behind the ball,
# so the pelvis rides round with the foot; a larger one is danced on the ball (SOLVER section 5,
# forward ochos).
SMALL_PIVOT = math.radians(90.0)
COUPLE_TURN_MIN = 20.0  # degrees, both roles' pivot or turn together
# The leader's chest reaches a new `chest` over this part of the step's window (SOLVER 4.4,
# embrace and dissociation, item 4): before her pivot (0.30 to 0.70) starts and ends.
CHEST_LEAD = (0.10, 0.60)


@dataclass
class ChestCue:
    """A leader's `chest` taking effect: from ``t0`` to ``t1`` his chest goes to ``offset``
    (radians from his hips; 0 hands it back to aiming at her)."""

    t0: float
    t1: float
    offset: float
    # How much it is led at the end (None: 1 with an offset, 0 without). SOLVER 19.6, 4: 1 with
    # offset 0 brings the chest back onto the hips instead of handing it back to her.
    led: float | None = None
    # SOLVER 20.13, item 7: the figure of the step the cue comes from (`open`, `hips_out`).
    figure: str | None = None


def chest_at(cues: list[ChestCue], u: float) -> tuple[float, float]:
    """The leader's chest at ``u``: (offset from his hips, how much it is led, 0 to 1)."""
    offset, led = 0.0, 0.0
    for c in cues:
        if u <= c.t0:
            break
        k = 1.0 if u >= c.t1 else smoothstep(c.t0, c.t1, u)
        offset += (c.offset - offset) * k
        target = c.led if c.led is not None else (1.0 if c.offset else 0.0)
        led += (target - led) * k
        if u < c.t1:
            break
    return offset, led


class SolveError(Exception):
    """The footwork cannot be solved, or the two roles describe different movements."""


@dataclass(frozen=True)
class Problem:
    level: str  # "error" | "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


def sigma(foot: Foot) -> int:
    """Side sign: +1 for a left foot, -1 for a right foot."""
    return 1 if foot == "LF" else -1


def couple_scale(motion: Motion) -> float:
    """Step lengths for both dancers, set by the shorter legs (SOLVER section 2)."""
    rig = motion.rig
    return min(rig.leader.leg, rig.follower.leg) / motion.steps.reference_leg


def minjerk_inverse(g: float) -> float:
    """The progress q at which ``minjerk(q) == g``."""
    lo, hi = 0.0, 1.0
    for _ in range(40):
        mid = (lo + hi) / 2
        if minjerk(mid) < g:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


@dataclass(frozen=True)
class FootPose:
    x: float
    y: float
    z: float
    yaw: float
    pitch: float  # radians from the shoe's rest angle; negative raises the heel
    contact: bool

    @property
    def xy(self) -> Vec:
        return (self.x, self.y)


# ---------------------------------------------------------------------------------------------
# Motions of one foot


def late_curve(t0: float, t1: float, u: float, late: float) -> float:
    """0..1 over [t0, t1], eased in and out; with ``late`` over 1 it starts slowly and half is
    done after the middle (SOLVER 18.5, C: the hips wait, then whip)."""
    if late == 1.0:
        return smoothstep(t0, t1, u)
    return smoothstep(0.0, 1.0, progress(t0, t1, u) ** late)


@dataclass(frozen=True)
class Spin:
    """A rotation about a fixed point (the standing ball) over ``[t0, t1]``: eased in and out,
    or, in a run of pivots, its share of the run's one curve (``shape``, 0..1)."""

    t0: float
    t1: float
    center: Vec
    delta: float
    shape: Callable[[float], float] | None = None
    late: float = 1.0  # SOLVER 18.5, C: a large one-foot pivot starts slowly

    def angle(self, u: float) -> float:
        if self.shape is not None:
            return self.delta * self.shape(u)
        return self.delta * late_curve(self.t0, self.t1, u, self.late)


@dataclass(frozen=True)
class Still:
    pose: FootPose
    t0: float = -math.inf
    t1: float = -math.inf

    def at(self, u: float) -> FootPose:
        return self.pose


@dataclass(frozen=True)
class Pivoting:
    """The standing foot turns on its ball, heel raised a little (SOLVER 4.2). In a run of
    pivots the heel stays up: raised over the first, lowered over the last quarter of the last
    (``heel``: "single", "first", "middle" or "last")."""

    spin: Spin
    start: FootPose
    heel_pitch: float
    prior: FootMotion  # the motion before: its pitch (a heel still lowering) carries on
    heel: str = "single"

    def raised(self, p: float) -> float:
        if self.heel == "first":
            return smoothstep(0.0, 0.5, p)
        if self.heel == "middle":
            return 1.0
        if self.heel == "last":
            return 1.0 - smoothstep(0.75, 1.0, p)
        return math.sin(math.pi * p)

    @property
    def t0(self) -> float:
        return self.spin.t0

    @property
    def t1(self) -> float:
        return self.spin.t1

    def at(self, u: float) -> FootPose:
        p = progress(self.spin.t0, self.spin.t1, u)
        return FootPose(
            self.start.x,
            self.start.y,
            0.0,
            self.start.yaw + self.spin.angle(u),
            self.prior.at(u).pitch + self.heel_pitch * self.raised(p),
            True,
        )


# SOLVER 18.4: a free foot that has to get to the other side of the standing one does not go
# through it. Its ball must be this far ahead of or behind the standing ball for the two shoes
# to miss each other (a toe, a heel's reach and a shoe's width); a way that starts or ends
# that far out goes round, keeping out there, and one that does not is lifted over (OVER_LIFT).
CLEAR_AHEAD = 0.30
CLEAR_BEHIND = 0.30
CLEAR_SIDE = 0.10  # m: beside it, ball to ball (two shoes' half widths and a little)

OVER_LIFT = 0.022  # m: the ball's height at the middle of a step that passes over the other foot
OVER_RISE = 0.08  # ... up by this share of its way
ROUND_STEPS = 128  # SOLVER 20.12, item 1: samples of the way in looked at (Moving._rounded)
ROUND_FAST = 0.9  # ... the way round below this share of test 6's fastest foot
# ... a way round the toes, lifted, comes down from this share of its leg (0.9: its heel came
# down across the standing toes as it came round them to the tuck)
ROUND_DOWN = 0.97
ROUND_TRIES = 4  # ... from 1 to this many times flow.round_from out of the outline


def _frame(v: Vec, fwd: Vec) -> Vec:
    return v[0] * fwd[0] + v[1] * fwd[1], v[1] * fwd[0] - v[0] * fwd[1]


def _enters(a: Vec, b: Vec) -> bool:
    """Whether the segment ``a``-``b`` (standing foot's frame: x forward, y left) passes
    through the standing shoe's keep-out box (Liang-Barsky)."""
    lo, hi = 0.0, 1.0
    d = (b[0] - a[0], b[1] - a[1])
    for p, q in (
        (-d[0], a[0] + CLEAR_BEHIND),
        (d[0], CLEAR_AHEAD - a[0]),
        (-d[1], a[1] + CLEAR_SIDE),
        (d[1], CLEAR_SIDE - a[1]),
    ):
        if abs(p) < 1e-12:
            if q <= 0.0:
                return False
            continue
        r = q / p
        if p < 0.0:
            lo = max(lo, r)
        else:
            hi = min(hi, r)
        if lo >= hi:
            return False
    return True


def _corner(a: Vec, b: Vec) -> Vec | None:
    """The corner of a way round behind the heel: one of the keep-out box's two back corners,
    the one that makes the shorter way with neither leg through the box; None if neither
    does. Never round the toes: the partner is there, and in front of her own toes a dancer
    passes close, the foot lifted a little (goes_over)."""
    best, length = None, math.inf
    for side in (CLEAR_SIDE, -CLEAR_SIDE):
        c = (-CLEAR_BEHIND - 1e-6, side * (1.0 + 1e-6))
        if _enters(a, c) or _enters(c, b):
            continue
        here = math.dist(a, c) + math.dist(c, b)
        if here < length:
            best, length = c, here
    return best


def beside(p: Vec, fwd: Vec, s: float, tuck: float | None = None) -> Vec:
    """The collect point ``p`` (relative to the standing ball) moved out to the free foot's side
    ``s`` (+1 left) by at least CLEAR_SIDE, or to ``tuck`` from the standing ball's line in a
    large pivot (SOLVER 18.4). Placed from the support point it fell inside the standing shoe
    (10 cm behind the ball, 8 cm out, in the molinete)."""
    x, y = _frame(p, fwd)
    y = s * (tuck if tuck is not None else max(s * y, CLEAR_SIDE))
    left = (-fwd[1], fwd[0])
    return (fwd[0] * x + left[0] * y, fwd[1] * x + left[1] * y)


def lifted(
    lift: float, tau: float, over: bool = False, rise: float = OVER_RISE, down: float = 0.9
) -> float:
    """The ball's height along a leg: an arc, or, for a leg lifted ``over`` the other foot,
    up at once (by ``rise`` of the leg) and held across (an arc is still low where it
    crosses), down from ``down`` of the leg."""
    if not over:
        return lift * math.sin(math.pi * tau)
    return lift * smoothstep(0.0, rise, tau) * (1.0 - smoothstep(down, 1.0, tau))


def _segments_apart(a: Vec, b: Vec, c: Vec, d: Vec) -> float:
    """How far apart the segments a-b and c-d are (0 where they cross)."""

    def side(p: Vec, q: Vec, r: Vec) -> float:
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])

    if side(a, b, c) * side(a, b, d) < 0.0 and side(c, d, a) * side(c, d, b) < 0.0:
        return 0.0

    def to_seg(p: Vec, q: Vec, r: Vec) -> float:
        qr = sub(r, q)
        ll = qr[0] * qr[0] + qr[1] * qr[1]
        k = 0.0 if ll < 1e-12 else clamp(((p[0] - q[0]) * qr[0] + (p[1] - q[1]) * qr[1]) / ll)
        return dist(p, add(q, scale(qr, k)))

    return min(to_seg(a, c, d), to_seg(b, c, d), to_seg(c, a, b), to_seg(d, a, b))


def over_rise(
    way: Callable[[float], Vec], fwd: Vec, turned: float, behind: float, toe: float, half: float
) -> float:
    """SOLVER 20.12, item 1: by what share of a leg lifted over the standing foot it is up: by
    OVER_RISE, or sooner if its shoe (turned ``turned`` from the standing one, heel ``behind``
    the ball and toe ``toe`` in front, ``half`` wide) would touch the standing shoe before that
    on the floor. ``way``: the ball along the leg relative to the standing ball (room axes).
    A foot setting off 0.5 cm from the standing shoe went 1.9 cm into it before it was up."""
    d = (math.cos(turned), math.sin(turned))

    def apart(tau: float) -> float:
        b = _frame(way(tau), fwd)
        return _segments_apart(
            sub(b, scale(d, behind)), add(b, scale(d, toe)), (-behind, 0.0), (toe, 0.0)
        )

    start = apart(0.0)  # a foot that sets off touching is not hurried for it
    for k in range(1, 33):
        tau = OVER_RISE * k / 32
        here = apart(tau)
        if here < 2.0 * half and here < start - 0.002:
            return max(0.6 * tau, 0.01)
    return OVER_RISE


def goes_over(a: Vec, b: Vec, fwd: Vec) -> bool:
    """The way passes through the standing shoe and cannot go round it: it is lifted over."""
    fa, fb = _frame(a, fwd), _frame(b, fwd)
    return _enters(fa, fb) and _corner(fa, fb) is None


def detour(a: Vec, b: Vec, fwd: Vec, p: float) -> Vec | None:
    """The free ball at progress ``p`` (0..1, eased by the caller) from ``a`` to ``b``, both
    relative to the standing ball; ``fwd`` the standing foot's forward, a unit vector. None
    (the caller's own curve) unless the way passes through the standing shoe and can go round
    it by one corner: then it does. Straight, the free shoe went up to 9 cm into the standing
    one in the ochos, the salida and the walks."""
    fa, fb = _frame(a, fwd), _frame(b, fwd)
    if not _enters(fa, fb):
        return None
    c = _corner(fa, fb)
    if c is None:
        return None
    l1, l2 = math.dist(fa, c), math.dist(c, fb)
    s = p * (l1 + l2)
    x, y = lerp(fa, c, s / l1) if s <= l1 and l1 > 1e-12 else lerp(c, fb, (s - l1) / max(l2, 1e-12))
    left = (-fwd[1], fwd[0])
    return (fwd[0] * x + left[0] * y, fwd[1] * x + left[1] * y)


def near_span(path: Callable[[float], Vec], split: float, near: float) -> tuple[float, float]:
    """SOLVER 18.9, for Opus 1: the progress along a flow pivot's free-foot ``path`` (0..1,
    positions relative to the standing ball, ``split`` at the tuck) at which the ball first
    comes within ``near`` of the standing ball, and at which it is next that far away after
    the tuck. In at the tuck if it never comes that near (0 if it sets off near); out at the
    tuck if the tuck is not near, and at the landing (1) if it never goes that far."""
    steps = 200
    at = split
    for k in range(steps + 1):
        g = split * k / steps
        if math.hypot(*path(g)) <= near:
            at = g
            break
    out = split
    if math.hypot(*path(split)) <= near:
        out = 1.0
        for k in range(1, steps + 1):
            g = split + (1.0 - split) * k / steps
            if math.hypot(*path(g)) > near:
                out = g
                break
    return at, out


@dataclass(frozen=True)
class Outline:
    """SOLVER 20.12, item 1: where a free ball may not go beside a standing shoe, in that shoe's
    frame (x forward from its ball, y to its left): within ``clear`` of the line from
    ``behind`` the ball to ``ahead`` of it. Behind, the line is the standing heel lengthened by
    the free shoe's toe, as the two shoes lie when parallel (the free toe reaches the standing
    heel before its ball does); ``clear`` is the two half widths and a margin. In front it ends
    at the ball: the toes are passed over, lifted (18.4)."""

    behind: float
    ahead: float
    clear: float
    heel_from: float = 0.0

    def gap(self, p: Vec) -> float:
        """How far ``p`` (shoe frame) is from the outline's middle line."""
        x = min(max(p[0], -self.behind), self.ahead)
        return math.hypot(p[0] - x, p[1])

    def at_heel(self, p: Vec) -> bool:
        """Inside the outline more than ``heel_from`` behind the standing ball: a way across
        the toes passes over them, lifted (18.4); one across the heel goes round it."""
        return p[0] < -self.heel_from and self.gap(p) < self.clear - 1e-9

    def polygon(self, n: int = 16) -> list[Vec]:
        """The outline as a convex polygon, counter-clockwise, a little outside the true one
        (each round end in ``n`` pieces)."""
        r = self.clear / math.cos(math.pi / (2 * n))
        out = []
        for k in range(n + 1):
            a = -math.pi / 2 + math.pi * k / n
            out.append((self.ahead + r * math.cos(a), r * math.sin(a)))
        for k in range(n + 1):
            a = math.pi / 2 + math.pi * k / n
            out.append((-self.behind + r * math.cos(a), r * math.sin(a)))
        return out


def _hull(points: list[Vec]) -> list[Vec]:
    """Convex hull, counter-clockwise (Andrew's monotone chain), collinear points dropped."""
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o: Vec, a: Vec, b: Vec) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: list[Vec] = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 1e-15:
            lower.pop()
        lower.append(p)
    upper: list[Vec] = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 1e-15:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]


def round_outline(a: Vec, b: Vec, outline: Outline) -> list[Vec] | None:
    """SOLVER 20.12, item 1: the shortest way from ``a`` to ``b`` (shoe frame, both outside the
    outline) that keeps outside it, as a polyline: round the heel or in front of the toes,
    whichever is shorter; the straight way if that keeps out. None if an end is inside."""
    if outline.gap(a) < outline.clear - 1e-9 or outline.gap(b) < outline.clear - 1e-9:
        return None
    steps = 64
    if all(outline.gap(lerp(a, b, k / steps)) >= outline.clear - 1e-9 for k in range(steps + 1)):
        return [a, b]
    hull = _hull([*outline.polygon(), a, b])
    if a not in hull or b not in hull:
        return None
    i, j, n = hull.index(a), hull.index(b), len(hull)
    one = [hull[(i + k) % n] for k in range((j - i) % n + 1)]
    two = [hull[(i - k) % n] for k in range((i - j) % n + 1)]

    def length(way: list[Vec]) -> float:
        return sum(dist(p, q) for p, q in zip(way, way[1:], strict=False))

    return min(one, two, key=length)


def along(way: list[Vec], t: float) -> Vec:
    """The point a share ``t`` (0..1) of the length along a polyline."""
    lengths = [dist(p, q) for p, q in zip(way, way[1:], strict=False)]
    s = clamp(t) * sum(lengths)
    for (p, q), length in zip(zip(way, way[1:], strict=False), lengths, strict=True):
        if s <= length and length > 0.0:
            return lerp(p, q, s / length)
        s -= length
    return way[-1]


def _from_frame(v: Vec, fwd: Vec) -> Vec:
    """``_frame`` undone: shoe frame (x forward, y left) back to the room's axes."""
    return (fwd[0] * v[0] - fwd[1] * v[1], fwd[1] * v[0] + fwd[0] * v[1])


@dataclass(frozen=True)
class Carried:
    """The free foot during a pivot: it collects and is carried around the standing ball
    (SOLVER 4.2). ``collected`` and ``yaw_end`` are in the frame before the pivot."""

    spin: Spin
    begin: float  # end of the release: the foot leaves the floor
    start: FootPose
    collected: Vec
    yaw_end: float
    # SOLVER 12, A3: through the pivot the foot trails on its toe, heel up ``trail`` radians:
    # raised over the first fifth, lowered over the last, unless the foot already trails from
    # the pivot before (``from_up``) or goes on into a step or another pivot (``hold``).
    trail: float = 0.0
    from_up: bool = False
    hold: bool = False
    fwd: Vec = (1.0, 0.0)  # the standing foot's forward in the frame before the pivot (18.4)
    # SOLVER 18.4: in a large pivot the foot is in at ``tuck`` (frame before the pivot) by the
    # first time, turns there with the standing leg and goes out to ``collected`` from the
    # second; None: it collects over the whole pivot.
    tuck: Vec | None = None
    tucked: tuple[float, float] | None = None

    def trailing(self, u: float) -> float:
        if self.trail == 0.0:
            return 0.0
        p = progress(self.spin.t0, self.spin.t1, u)
        up = 1.0 if self.from_up else smoothstep(0.0, 0.2, p)
        down = 0.0 if self.hold else smoothstep(0.8, 1.0, p)
        return -self.trail * up * (1.0 - down)

    @property
    def t0(self) -> float:
        return self.begin

    @property
    def t1(self) -> float:
        return self.spin.t1

    def at(self, u: float) -> FootPose:
        angle = self.spin.angle(u)
        # In a run the turn may have begun before the foot leaves the floor: its start is taken
        # back into the frame before the pivot, so it sets off from where it is.
        a0 = self.spin.angle(self.begin)
        start = rotate(-a0, sub(self.start.xy, self.spin.center))
        end = sub(self.collected, self.spin.center)
        if self.tuck is None or self.tucked is None:
            g = minjerk(progress(self.begin, self.spin.t1, u))
            local = detour(start, end, self.fwd, g) or lerp(start, end, g)
        else:
            tuck = sub(self.tuck, self.spin.center)
            g = minjerk(progress(self.begin, self.tucked[0], u))
            local = detour(start, tuck, self.fwd, g) or lerp(start, tuck, g)
            local = lerp(local, end, minjerk(progress(self.tucked[1], self.spin.t1, u)))
        x, y = add(self.spin.center, rotate(angle, local))
        yaw0 = self.start.yaw - a0
        yaw = yaw0 + (self.yaw_end - yaw0) * g + angle
        contact = self.start.contact if u <= self.begin else u >= self.spin.t1
        pitch = min(self.start.pitch * (1.0 - g), self.trailing(u))
        return FootPose(x, y, 0.0, yaw, pitch, contact)


@dataclass(frozen=True)
class Resting:
    """A foot that stays where it is while its heel rises or lowers on the ball: the freed foot
    after a change of weight in place rests on its toe (SOLVER, Forward ochos)."""

    start: FootPose
    t0: float
    t1: float
    pitch: float  # the pitch reached at t1

    def at(self, u: float) -> FootPose:
        g = smoothstep(self.t0, self.t1, u)
        p = self.start.pitch + (self.pitch - self.start.pitch) * g
        return FootPose(self.start.x, self.start.y, 0.0, self.start.yaw, p, True)


# Steps that keep their own path when they start from a tight cross (SOLVER 4.3).
OUT_OF_CROSS_EXCEPT = ("cross", "close", "change")


@dataclass(frozen=True)
class Moving:
    """Release, then one motion through the collected position to the landing (SOLVER 4.3).

    Positions ``p0`` (start), ``p1`` (collected), ``p2`` (target) and the cross control point are
    relative to the standing ball in the frame before any pivot of this step; the pivot's rotation
    is applied on top. ``mode``: "path" (through p1), "line" (straight p0 -> p2), "onward"
    (straight: the foot is already past the collected position, SOLVER 4.2) or "cross".
    """

    a: float  # window start
    t_r: float  # end of the release
    land: float
    settle: float  # back steps: the heel has lowered
    center: Vec
    spin: Spin | None
    mode: str
    p0: Vec
    p1: Vec
    p2: Vec
    split: float  # share of the path length before the collected position
    m0: Vec
    m1a: Vec  # tangent arriving at p1
    m1b: Vec  # tangent leaving p1
    m2: Vec
    control: Vec
    lift1: float
    lift2: float
    yaw0: float
    dyaw: float
    pitch0: float
    peel: float
    rise_by: float  # travel progress by which the carried heel has risen to ``peel``
    end_pitch: float
    flat: float
    contact0: bool
    # A couple turn: the ground path goes round this point (his pelvis) once the foot leaves
    # the floor (SOLVER 5, "In a couple turn her feet go round him too").
    orbit: Callable[[float], Vec] | None = None
    # Her back and side steps: the foot is down at its target from here, before the count, and
    # waits there for the body (SOLVER 12, A2). None: it touches on the count.
    touch: float | None = None
    fwd: Vec = (1.0, 0.0)  # the standing foot's forward in the frame before the pivot (18.4)
    # SOLVER 18.4: a step with a large pivot reaches its tuck (p1) by the first time, holds it
    # while the body turns and sets off for p2 at the second. None: one motion through p1.
    tucked: tuple[float, float] | None = None
    over: tuple[bool, bool] = (False, False)  # SOLVER 18.4: leg lifted over the standing foot
    rise: float = OVER_RISE  # ... up by this share of its first leg (20.12, item 1: over_rise)
    # SOLVER 18.9: in a flow pivot the turn starts as the foot leaves; the foot turns with it
    # only as far as it has come in toward the standing foot (to p1), so it does not sweep
    # round at a stride's length. False: it turns with the standing foot from the start.
    comes_in: bool = False
    # SOLVER 18.9, for Opus 1 (``near``): near the standing foot a flow pivot's free foot has
    # the standing shoe's heading and the turnout (``near_yaw``, frame before the pivot), gone
    # over to evenly in time from the release to ``near_until`` and held to travel progress
    # ``near_out``; from ``near_at`` (nearer still) it turns with the standing shoe, its way
    # in going from where it is then (``near_start``, leaving with ``near_tangents``) to the
    # tuck, round the keep-out, in the standing shoe's current frame. A foot that sets off
    # that near (``near_at`` 0) goes over to turning with it as its heading goes over.
    # ``near_yaw`` None: as before.
    near_at: float = 0.0
    near_out: float = 1.0
    near_yaw: float | None = None
    near_start: Vec | None = None
    near_tangents: tuple[Vec, Vec] = ((0.0, 0.0), (0.0, 0.0))
    near_until: float = 0.0
    # SOLVER 20.6: in a tucked pivot the free toe stays at the floor: the heel peels at least
    # as far as keeps the toe (`toe_len` ahead of the ball) within `toe_most` of the floor,
    # however early the ball is up. None: the peel keeps its own time.
    toe_most: float | None = None
    toe_len: float = 0.05
    # SOLVER 20.12, item 1: over the travel progress ``near_round`` the way in goes round the
    # standing shoe's outline along ``near_route``, in that shoe's current frame (as
    # ``near_start``), with ``near_timing`` its share of the route's length at evenly spaced
    # shares of that progress. None: as before.
    near_route: tuple[Vec, ...] | None = None
    near_round: tuple[float, float] | None = None
    near_timing: tuple[float, ...] | None = None

    def _yaw(self, g: float, lag: float = 0.0, w: float = 0.0) -> float:
        """The foot's heading at travel progress ``g``, before its share of the pivot's turn is
        added (``lag`` behind the standing foot's): it turns evenly to its landing heading, or,
        near the standing foot (``w`` of the way over to it), to the standing shoe's
        (``near_yaw``), held while near, then from ``near_out`` to its landing heading."""
        yaw = self.yaw0 + self.dyaw * g
        if self.near_yaw is None:
            return yaw
        yaw += w * (self.near_yaw + lag - yaw)
        if g > self.near_out:
            yaw += smoothstep(self.near_out, 1.0, g) * (self.yaw0 + self.dyaw - yaw)
        return yaw

    def _share(self, g: float) -> float:
        """How much of the pivot's turn an incoming foot of a flow pivot has taken at travel
        progress ``g``: the square of its share of the way in to p1."""
        share = min(1.0, g / self.split) if self.mode == "path" and self.split > 0 else g
        return share * share

    def _near_way(self, g: float) -> Vec | None:
        """Near the standing foot on the way in (``near_start`` set, ``near_at`` <= g <
        ``split``): the ball relative to the standing ball in the standing shoe's current
        frame, from where it came near to the tuck; else None."""
        if self.near_start is None or not self.near_at <= g < self.split:
            return None
        tau = (g - self.near_at) / (self.split - self.near_at)
        m0, m1 = self.near_tangents
        return detour(self.near_start, self.p1, self.fwd, tau) or hermite(
            self.near_start, self.p1, m0, m1, tau
        )

    def _round_way(self, g: float) -> Vec | None:
        """SOLVER 20.12, item 1: within ``near_round`` the ball on its way round the standing
        shoe's outline (``near_route``), relative to the standing ball in that shoe's current
        frame, as far along it as it was along its way there (``near_timing``); else None."""
        if self.near_route is None or self.near_round is None:
            return None
        g0, g1 = self.near_round
        if not g0 <= g < g1:
            return None
        tau = (g - g0) / (g1 - g0)
        if self.near_timing is not None:
            n = len(self.near_timing) - 1
            k = min(int(tau * n), n - 1)
            f = self.near_timing[k]
            tau = f + (self.near_timing[k + 1] - f) * (tau * n - k)
        return along(list(self.near_route), tau)

    def _in_frame(self, g: float) -> Vec:
        """The ball at travel progress ``g`` on the way in, relative to the standing ball in
        the standing shoe's current frame (with what is set of the rule near it)."""
        u = self.time_at(g)
        phi = self._phi(u, g) if self.comes_in else self._phi(u)
        local, phi, _ = self._near(u, g, self.path(g), phi)
        turn = self.spin.angle(u) if self.spin is not None else 0.0
        return rotate(phi - turn, local)

    def _near(self, u: float, g: float, local: Vec, phi: float) -> tuple[Vec, float, float]:
        """SOLVER 18.9, for Opus 1: the ball (``local``), the turn applied to it (``phi``) and
        its heading before that turn, for a flow pivot's foot near the standing foot."""
        turn = self.spin.angle(u) if self.spin is not None else 0.0
        w = smoothstep(self.t_r, self.near_until, u)
        before = phi
        way = self._round_way(g) or self._near_way(g)
        if way is not None:  # come near: in the standing shoe's current frame
            local, phi = way, turn
        elif self.near_at <= 0.0:  # set off near: it goes over to turning with it
            phi += w * (turn - phi)
        # Its heading in the room goes over from what it was to the standing shoe's.
        return local, phi, self._yaw(g, turn - before, w) + before - phi

    def time_at(self, g: float) -> float:
        """When the foot is at travel progress ``g`` (``_travel`` never goes back)."""
        lo, hi = self.t_r, self.arrive_at
        for _ in range(50):
            mid = (lo + hi) / 2
            if self._travel(progress(self.t_r, self.arrive_at, mid), mid) < g:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2

    def near(
        self,
        near: float,
        frame: float,
        yaw: float,
        ease: float,
        turn: float,
        outline: Outline | None = None,
        margin: float = 0.05,
        fastest: float = math.inf,
    ) -> Moving:
        """This flow pivot's foot with the rule for near the standing foot (SOLVER 18.9, for
        Opus 1). Within ``near`` (m) of the standing ball its heading is the standing shoe's
        (``yaw``, frame before the pivot), gone over to evenly in time from its release: by
        ``ease`` of its travel if it sets off that near, else when it comes that near or by
        ``turn`` of its travel, whichever is later. Within ``frame`` (m, at most ``near``) it
        turns with the standing shoe and comes in to the tuck in that shoe's current frame,
        from where it is when it comes that near.

        SOLVER 20.12, item 1 (``outline``): where the way in would go into the standing shoe's
        outline at the heel as that shoe stands then, it goes round the outline instead, by
        the heel or the toes, whichever is shorter, in that shoe's current frame: from where
        it last came within ``margin`` of the outline before it to where it is next that far
        out after it (or the tuck), as far along the way round at each moment as it was along
        its way there. Before and after, its way is as it was."""
        if self.mode != "path" or self.spin is None or near <= 0.0:
            return self
        heads, out = near_span(self.path, self.split, near)
        at = near_span(self.path, self.split, min(frame, near))[0]
        u = self.time_at(heads) if heads > 0.0 else self.t_r
        least = ease if heads <= 0.0 else turn
        lands = self.yaw0 + self.dyaw
        moved = dataclasses.replace(
            self,
            near_at=at,
            near_out=out,
            near_yaw=lands + wrap(yaw - lands),
            near_until=max(u, self.t_r + least * (self.arrive_at - self.t_r)),
        )
        if 0.0 < at < self.split - EPS:
            u = self.time_at(at)
            # Where it is then, in the standing shoe's frame: its way so far turned back by
            # what the standing foot has turned and it has not.
            lag = self.spin.angle(u) * (1.0 - self._share(at))
            start = rotate(-lag, self.path(at))
            h = 1e-4
            span = self.split - at
            lo, hi = max(at - h, 0.0), at + h
            m0 = rotate(-lag, scale(sub(self.path(hi), self.path(lo)), span / (hi - lo)))
            m1 = scale(
                sub(self.path(self.split - EPS), self.path(self.split - h)), span / (h - EPS)
            )
            moved = dataclasses.replace(moved, near_start=start, near_tangents=(m0, m1))
        if outline is None:
            return moved
        # The way round begins no later than keeps the foot under `fastest` (m a count), or
        # its own fastest: the nearer the outline it begins, the less of its way it has for it.
        most = max(moved.fastest(), fastest)
        tried = moved
        for k in range(ROUND_TRIES):
            tried = moved._rounded(outline, margin * (1.0 + k))
            if tried.near_round is None or tried.fastest() <= most:
                break
        return tried

    def fastest(self) -> float:
        """The ball's highest speed along the floor from its release to its arrival (m a
        count), sampled."""
        n = 64
        us = [self.t_r + (self.arrive_at - self.t_r) * k / n for k in range(n + 1)]
        xy = [self.at(u).xy for u in us]
        return max(
            dist(a, b) / max(u1 - u0, 1e-9)
            for a, b, u0, u1 in zip(xy, xy[1:], us, us[1:], strict=False)
        )

    def _rounded(self, outline: Outline, margin: float) -> Moving:
        """SOLVER 20.12, item 1: ``near``'s way round the standing shoe's outline."""
        steps = ROUND_STEPS
        gs = [self.split * k / steps for k in range(steps + 1)]
        ways = [_frame(self._in_frame(g), self.fwd) for g in gs[:-1]] + [_frame(self.p1, self.fwd)]
        inside = [outline.at_heel(p) for p in ways]
        if not any(inside):
            return self
        first = inside.index(True)
        last = len(inside) - 1 - inside[::-1].index(True)
        clear = outline.clear + margin
        i0 = next((k for k in range(first, -1, -1) if outline.gap(ways[k]) >= clear), 0)
        i1 = next((k for k in range(last, steps + 1) if outline.gap(ways[k]) >= clear), steps)
        way = round_outline(ways[i0], ways[i1], outline)
        if way is None:
            return self
        # Round the front of the outline it passes over the toes, lifted (18.4).
        over = any(p[0] > 0.0 and abs(p[1]) < outline.clear for p in way[1:-1])
        # It goes along the way round as it went along its way there: the same share of the
        # length at the same time.
        done = [0.0]
        for k in range(i0 + 1, i1 + 1):
            done.append(done[-1] + dist(ways[k - 1], ways[k]))
        timing = tuple(s / done[-1] for s in done) if done[-1] > 1e-9 else None
        return dataclasses.replace(
            self,
            near_route=tuple(_from_frame(p, self.fwd) for p in way),
            near_round=(gs[i0], gs[i1] if i1 < steps else self.split),
            near_timing=timing,
            over=(self.over[0] or over, self.over[1]),
            lift1=max(self.lift1, OVER_LIFT) if over else self.lift1,
        )

    def _phi(self, u: float, g: float | None = None) -> float:
        """The pivot's turn applied to the foot at ``u`` (``g`` its travel progress)."""
        if self.spin is None:
            return 0.0
        phi = self.spin.angle(u)
        if not self.comes_in or u >= self.arrive_at:
            return phi
        if g is None or u < self.t_r:
            return 0.0
        return phi * self._share(g)

    def path(self, g: float) -> Vec:
        """Mode "path": the ball at travel progress ``g`` relative to the standing ball, in the
        frame before the pivot, through p1 at ``split``, round the standing shoe (18.4)."""
        if g < self.split:
            tau = g / self.split
            return detour(self.p0, self.p1, self.fwd, tau) or hermite(
                self.p0, self.p1, self.m0, self.m1a, tau
            )
        tau = (g - self.split) / (1.0 - self.split)
        return detour(self.p1, self.p2, self.fwd, tau) or hermite(
            self.p1, self.p2, self.m1b, self.m2, tau
        )

    def _travel(self, q: float, u: float) -> float:
        """Progress along the path, 0..1 (``split`` at p1), at time ``u``."""
        if self.tucked is None or self.mode != "path":
            return minjerk(q)
        h0, h1 = self.tucked
        if h1 <= h0:
            # No hold: one motion, through p1 at h0 without stopping (time warped about h0).
            qs = minjerk_inverse(self.split)
            if u < h0:
                return minjerk(qs * progress(self.t_r, h0, u))
            return minjerk(qs + (1.0 - qs) * progress(h0, self.arrive_at, u))
        if u < h0:
            return self.split * minjerk(progress(self.t_r, h0, u))
        if u < h1 or h1 >= self.arrive_at:
            return self.split
        return self.split + (1.0 - self.split) * minjerk(progress(h1, self.arrive_at, u))

    @property
    def arrive_at(self) -> float:
        return self.land if self.touch is None else self.touch

    @property
    def t0(self) -> float:
        return self.a

    def _orbits(self) -> bool:
        if self.orbit is None:
            return False
        phi = self.spin.angle(self.t_r) if self.spin else 0.0
        start = add(self.center, rotate(phi, self.p0))
        return min(dist(start, self.orbit(self.t_r)), dist(self.target, self.orbit(self.land))) > (
            ORBIT_MIN
        )

    @property
    def t1(self) -> float:
        return self.land

    @property
    def target(self) -> Vec:
        delta = self.spin.delta if self.spin else 0.0
        return add(self.center, rotate(delta, self.p2))

    @property
    def yaw_end(self) -> float:
        return self.yaw0 + self.dyaw + (self.spin.delta if self.spin else 0.0)

    def at(self, u: float) -> FootPose:
        if u >= self.land:
            x, y = self.target
            pitch = self.end_pitch * (1.0 - smoothstep(self.land, self.settle, u))
            return FootPose(x, y, 0.0, self.yaw_end, pitch, True)
        phi = self._phi(u)
        if u >= self.arrive_at:  # touched early: on the floor at its target, toe first
            x, y = add(self.center, rotate(phi, self.p2))
            return FootPose(x, y, 0.0, self.yaw0 + self.dyaw + phi, self.end_pitch, True)
        if u < self.t_r:
            local = self.p0
            z = 0.0
            yaw = self.yaw0
            pitch = self.pitch0 * (1.0 - smoothstep(self.a, self.t_r, u))
            contact = self.contact0 and (self.spin is None or u <= self.spin.t0 or self.comes_in)
        else:
            contact = False
            q = progress(self.t_r, self.arrive_at, u)
            g = self._travel(q, u)
            if self.comes_in:
                phi = self._phi(u, g)
            yaw = self._yaw(g)
            if self.mode == "path":
                local = self.path(g)  # SOLVER 18.4: round the standing shoe, not through it
                if self.near_yaw is not None:
                    local, phi, yaw = self._near(u, g, local, phi)
                if g < self.split:
                    tau = g / self.split
                    down = ROUND_DOWN if self.near_round is not None else 0.9
                    z = lifted(self.lift1, tau, self.over[0], self.rise, down)
                    if self.over[1]:  # up already where the way over the other foot begins
                        z = max(z, self.lift2 * smoothstep(0.5, 1.0, tau))
                else:
                    tau = (g - self.split) / (1.0 - self.split)
                    z = lifted(self.lift2, tau, self.over[1])
                    if self.over[1]:
                        z = self.lift2 * (1.0 - smoothstep(0.9, 1.0, tau))
            elif self.mode == "cross":
                local = bezier2(self.p0, self.control, self.p2, g)
                z = lifted(self.lift2, g, self.over[1], self.rise)
            else:
                local = detour(self.p0, self.p2, self.fwd, g) or lerp(self.p0, self.p2, g)
                z = lifted(self.lift2, g, self.over[1], self.rise)
            arrive = smoothstep(1.0 - self.flat, 1.0, q)
            rise = smoothstep(0.0, self.rise_by, q)
            pitch = -self.peel * rise * (1.0 - arrive) + self.end_pitch * arrive
            if self.toe_most is not None and z > self.toe_most:
                pitch = min(pitch, -math.asin(min(1.0, (z - self.toe_most) / self.toe_len)))
            if self.orbit is not None and self._orbits():
                # Never nearer him than the arc from its start to its landing: the path is
                # pushed out along its own bearing where it would cut inside the arc.
                phi_r = self.spin.angle(self.t_r) if self.spin else 0.0
                start = add(self.center, rotate(phi_r, self.p0))
                rb = sub(self.target, self.orbit(self.land))
                centre = self.orbit(u)
                arc = dist(around(self.orbit, self.t_r, start, rb, g, u), centre)
                here = sub(add(self.center, rotate(phi, local)), centre)
                r = math.hypot(*here)
                if 1e-9 < r < arc:
                    x, y = add(centre, scale(here, arc / r))
                    return FootPose(x, y, z, yaw + phi, pitch, contact)
        x, y = add(self.center, rotate(phi, local))
        return FootPose(x, y, z, yaw + phi, pitch, contact)


def peak_speed(moving: Moving, samples: int = 90) -> float:
    """The fastest a moving foot's ball goes over the floor, m a count, from its release to
    where it is down."""
    t0, t1 = moving.t_r, moving.arrive_at
    if t1 <= t0:
        return 0.0
    du = (t1 - t0) / samples
    points = [moving.at(t0 + k * du).xy for k in range(samples + 1)]
    return max(math.dist(points[k], points[k + 1]) for k in range(samples)) / du


def least_hurried(moving: Moving, finish: Callable[[Moving], Moving], shares: int = 41) -> Moving:
    """SOLVER 20.8, 1: a free foot whose pivot began before its window goes through its tuck
    without stopping, at the moment between its release and its landing (0.3 to 0.7 of the
    way, in hundredths) that leaves its fastest speed least. ``finish`` adds what depends on
    the tuck time (the rule near the standing foot)."""
    best, fastest = moving, math.inf
    span = moving.arrive_at - moving.t_r
    for k in range(shares):
        h = moving.t_r + (0.3 + 0.4 * k / (shares - 1)) * span
        here = finish(dataclasses.replace(moving, tucked=(h, h)))
        speed = peak_speed(here)
        if speed < fastest - 1e-9:
            best, fastest = here, speed
    return best


FootMotion = Still | Pivoting | Carried | Moving | Resting


@dataclass(frozen=True)
class Planted:
    """The body through a run of pivots on both feet (SOLVER 5, "The pivot on two feet"): from
    ``start`` to ``point`` (between the feet) over [t0, t1], held, then back to the foot's own
    support point over [r0, r1]; ``until`` the foot travels, if that comes first."""

    t0: float
    t1: float
    start: Vec
    point: Vec
    r0: float = math.inf
    r1: float = math.inf
    until: float = math.inf

    @property
    def open(self) -> bool:
        return self.until == math.inf and self.r1 == math.inf


ONWARD_PAST = 0.10  # m: a foot this far past its collected position goes on (SOLVER 4.2)


def past_collected(p0: Vec, p1: Vec, p2: Vec) -> float:
    """How far the start ``p0`` is past the collected position ``p1``, along the step to ``p2``."""
    d = dist(p0, p2)
    return -((p1[0] - p0[0]) * (p2[0] - p0[0]) + (p1[1] - p0[1]) * (p2[1] - p0[1])) / d


FREE_AHEAD_WALKS_ON = 0.03  # m: a figure leaving his free foot further ahead walks on (SOLVER 6)
ORBIT_MIN = 0.15  # m: a foot nearer his pelvis than this at either end goes straight (SOLVER 5)


@dataclass(frozen=True)
class Shift:
    """Weight moving from one support point to another (SOLVER 4.4)."""

    t0: float
    t1: float
    land: float
    start: Vec
    end: Vec  # the new foot's support point at its landing
    to_foot: Foot
    # A couple turn: she goes round this point (his pelvis) instead of straight (SOLVER 5),
    # ending where ``end`` is from his support point at the landing (``centre_end``).
    centre: Callable[[float], Vec] | None = None
    centre_end: Vec | None = None


def pass_velocities(times: list[float], points: list[Vec], carry: float) -> list[Vec]:
    """SOLVER 18.9, B: the pelvis's velocity at each waypoint of a passage, m a count. Still at
    both ends; at each ball ``carry`` times the mean speed of the legs either side of it, along
    the bisector of their directions. Capped so that each leg stays monotone along its chord
    (a cubic's end slopes of at most three times the chord's)."""
    n = len(points)
    out: list[Vec] = [(0.0, 0.0)] * n
    for k in range(1, n - 1):
        d1, d2 = sub(points[k], points[k - 1]), sub(points[k + 1], points[k])
        l1, l2 = math.hypot(*d1), math.hypot(*d2)
        t1, t2 = times[k] - times[k - 1], times[k + 1] - times[k]
        if l1 < 1e-9 or l2 < 1e-9 or t1 <= 0.0 or t2 <= 0.0:
            continue
        e1, e2 = scale(d1, 1.0 / l1), scale(d2, 1.0 / l2)
        b = add(e1, e2)
        lb = math.hypot(*b)
        if lb < 1e-9:  # it comes back the way it came: it stops on the ball
            continue
        v = scale(b, carry * (l1 / t1 + l2 / t2) / 2.0 / lb)
        # Monotone along each chord: the slope's share of the chord at most 3 at either end.
        for e, length, span in ((e1, l1, t1), (e2, l2, t2)):
            along = (v[0] * e[0] + v[1] * e[1]) * span / length
            if along > 3.0:
                v = scale(v, 3.0 / along)
        out[k] = v
    return out


@dataclass
class Passage:
    """SOLVER 18.9, B: the pelvis through one or more flow pivots, one C1 curve: from where the
    shift onto the first pivot's foot starts, over each pivoting foot's support point at the
    middle of its turn, to where the shift off the last one ends. Cubic in time between
    waypoints. After the last landing (``land``) the end follows that foot's support point
    (``follow``), as a shift's end does."""

    times: list[float]
    points: list[Vec]
    foot: Foot  # the foot the passage ends on
    land: float  # its landing
    carry: float
    dwell: float = 0.0
    follow: Callable[[float], Vec] | None = None
    _keys: tuple[list[float], list[Vec], list[Vec]] | None = None

    def extend(self, ball_at: float, ball: Vec, end_at: float, end: Vec, foot: Foot, land: float):
        """The next flow pivot is on the foot this passage ends on: over its ball instead."""
        self.times[-1:] = [ball_at, end_at]
        self.points[-1:] = [ball, end]
        self.foot, self.land, self._keys = foot, land, None

    def keys(self) -> tuple[list[float], list[Vec], list[Vec]]:
        """Times, points and velocities, each ball spread over ``dwell`` at its speed."""
        if self._keys is None:
            vel = pass_velocities(self.times, self.points, self.carry)
            times, points, out = [self.times[0]], [self.points[0]], [vel[0]]
            for k in range(1, len(self.times) - 1):
                half = min(
                    self.dwell / 2,
                    0.45 * (self.times[k] - self.times[k - 1]),
                    0.45 * (self.times[k + 1] - self.times[k]),
                )
                if half > 0.0:
                    for sign in (-1.0, 1.0):
                        times.append(self.times[k] + sign * half)
                        points.append(add(self.points[k], scale(vel[k], sign * half)))
                        out.append(vel[k])
                else:
                    times.append(self.times[k])
                    points.append(self.points[k])
                    out.append(vel[k])
            times.append(self.times[-1])
            points.append(self.points[-1])
            out.append(vel[-1])
            self._keys = (times, points, out)
        return self._keys

    @property
    def t0(self) -> float:
        return self.times[0]

    @property
    def t1(self) -> float:
        return self.times[-1]

    def at(self, u: float) -> Vec:
        times, points, vel = self.keys()
        k = min(max(bisect.bisect_right(times, u) - 1, 0), len(times) - 2)
        span = times[k + 1] - times[k]
        s = min(max((u - times[k]) / span, 0.0), 1.0) if span > 0 else 1.0
        here = hermite(points[k], points[k + 1], scale(vel[k], span), scale(vel[k + 1], span), s)
        if self.follow is not None and k == len(times) - 2 and u >= self.land:
            # The last foot's support moves after its landing (onto the ball for a pivot).
            h01 = s * s * (3.0 - 2.0 * s)
            here = add(here, scale(sub(self.follow(u), points[-1]), h01))
        return here


@dataclass(frozen=True)
class Turn:
    t0: float
    t1: float
    delta: float
    shape: Callable[[float], float] | None = None  # in a run of pivots: its share of the curve
    step: tuple[float, float] | None = None  # in a run: the interval it would have on its own
    late: float = 1.0  # SOLVER 18.5, C: the same curve as its Spin
    # A pivot's (the Spin's) step index; None for a `turn` across a window (SOLVER 18.8, 1).
    pivot_of: int | None = None

    def at(self, u: float) -> float:
        if self.shape is not None:
            return self.delta * self.shape(u)
        return self.delta * late_curve(self.t0, self.t1, u, self.late)

    def stepwise(self, u: float) -> float:
        if self.step is not None:
            return self.delta * smoothstep(self.step[0], self.step[1], u)
        return self.at(u)


@dataclass
class Landing:
    """What one role did on one step, for steps.json and the checks."""

    index: int
    role: Role
    land: float
    foot: Foot | None
    action: str
    target: Vec | None = None
    nominal: Vec | None = None
    correction: float | None = None
    replace: bool = False
    transfers: bool = False
    support: Vec | None = None
    arrive: float | None = None  # when the body is over the new support point
    tight: bool = False
    pivot: tuple[float, float] | None = None  # interval of a pivot on the standing foot
    touch: float | None = None  # her foot is down early, from here (SOLVER 12, A2)
    down: float | None = None  # a close on a slow: the foot lands here, after the count (19.3, 2)
    late: bool = False  # its arrival was moved by a late close, its own or the next (19.3, 2)
    frame: float | None = None  # the heading its place is measured in (SOLVER 4.1)

    @property
    def foot_down(self) -> float:
        """When the moving foot is on its target: the count, or later for a late close."""
        return self.land if self.down is None else self.down


# (index, landing time, step duration, nominal ball, foot yaw, transfers, tight cross) ->
# (ball, correction). ``tight`` is (standing support point, hips heading) for a tight cross.
Adjust = Callable[
    [int, float, float, Vec, float, bool, tuple[Vec, float] | None], tuple[Vec, float | None]
]


def around(centre: Callable[[float], Vec], t0: float, a: Vec, rb: Vec, s: float, u: float) -> Vec:
    """From ``a`` (at t0) round a moving centre to the offset ``rb`` from it: the distance and
    the bearing interpolated separately, the bearing the short way (SOLVER 5, the couple turn).
    ``rb`` is taken from his support point at the landing, not from his pelvis at the end of the
    shift: by then his next shift may have started."""
    ra = sub(a, centre(t0))
    da, db = math.hypot(*ra), math.hypot(*rb)
    ba, bb = math.atan2(ra[1], ra[0]), math.atan2(rb[1], rb[0])
    turn = (bb - ba + math.pi) % (2 * math.pi) - math.pi
    r = da + (db - da) * s
    bearing = ba + turn * s
    return add(centre(u), (r * math.cos(bearing), r * math.sin(bearing)))


def late_close(rs: RoleStep | None, count: str, motion: Motion) -> float:
    """SOLVER 19.3, 2: how long after its count a close on a slow lands (counts; 0: on it)."""
    if rs is None or rs.action != "close" or count != "S":
        return 0.0
    return motion.timing.close_late * COUNTS[count]


def couple_turn(step: Step) -> bool:
    """Both roles pivot or turn the same way, more than COUPLE_TURN_MIN together, and his chest
    is not leading: the couple turns as one, she round him (SOLVER 5, "The couple turn")."""
    lead, foll = step.leader, step.follower
    if lead is None or foll is None or lead.chest is not None:
        return False

    def angle(rs: RoleStep) -> float:
        return (rs.pivot.degrees if rs.pivot is not None else 0.0) + rs.turn

    a, b = angle(lead), angle(foll)
    return a * b > 0 and abs(a) + abs(b) > COUPLE_TURN_MIN


def flow_pivot(rs: RoleStep | None, before: RoleStep | None, least: float) -> bool:
    """SOLVER 18.9: a one-foot pivot of ``least`` degrees or more on a step that takes weight
    (not `action: pivot`), where the step ``before`` took weight too (not out of a hold, a rest
    or the clip's start: ``before`` None)."""
    return (
        rs is not None
        and before is not None
        and rs.pivot is not None
        and rs.pivot.feet != "both"
        and rs.action != "pivot"
        and rs.transfers
        and before.transfers
        and abs(rs.pivot.degrees) >= least
    )


def flow_interval(a: float, window: float, motion: Motion) -> tuple[float, float]:
    """SOLVER 18.9, A: when a flow pivot turns, from its window's start ``a``."""
    return a + motion.flow.start * window, a + motion.flow.end * window


def flow_steps(steps: list[SolveStep], role: Role, least: float) -> set[int]:
    """The indices of ``steps`` on which ``role`` makes a flow pivot (SOLVER 18.9)."""
    return {
        i
        for i in range(1, len(steps))
        if steps[i].kind != "rest"
        and steps[i - 1].kind != "rest"
        and flow_pivot(getattr(steps[i].step, role), getattr(steps[i - 1].step, role), least)
    }


def flow_windows(
    steps: list[SolveStep], first_window: float, indices: set[int]
) -> list[tuple[int, float, float]]:
    """SOLVER 18.9, test 17: (step, the landing before, its landing) of each step in
    ``indices``, in order. A pivot turns in its step's window."""
    wins = _windows(steps, first_window)
    return [(i, steps[i].land - wins[i], steps[i].land) for i in sorted(indices)]


def join_windows(windows: list[tuple[int, float, float]]) -> list[tuple[float, float]]:
    """Windows of consecutive steps joined: (from, to) of each stretch."""
    out: list[tuple[float, float]] = []
    last = None
    for i, start, end in windows:
        if last is not None and last == i - 1:
            out[-1] = (out[-1][0], end)
        else:
            out.append((start, end))
        last = i
    return out


def flow_runs(
    steps: list[SolveStep], first_window: float, flows: set[int]
) -> list[tuple[float, float]]:
    """SOLVER 18.9, test 17: (first landing, last landing) of each run of consecutive steps in
    ``flows``, the steps solved as flow pivots (``leader.flows | follower.flows``: a couple turn
    is not one). A pivot turns in its step's window, so a run starts at the landing before its
    first step."""
    return join_windows(flow_windows(steps, first_window, flows))


def level_with(point: Vec, reference: Vec, heading: float) -> Vec:
    """Move ``point`` along ``heading`` until it is level with ``reference`` (tight cross)."""
    h = (math.cos(heading), math.sin(heading))
    k = (reference[0] - point[0]) * h[0] + (reference[1] - point[1]) * h[1]
    return add(point, scale(h, k))


# ---------------------------------------------------------------------------------------------
# One dancer


class Dancer:
    def __init__(
        self,
        role: Role,
        motion: Motion,
        body: Body,
        pelvis: Vec,
        heading: float,
        weighted: Foot,
        step_scale: float,
    ) -> None:
        self.role = role
        self.motion = motion
        self.body = body
        self.step_scale = step_scale
        self.heading0 = heading
        self.heading = heading
        self.start_weighted = weighted
        self.weighted = weighted
        self.lane = "inside"
        self.lanes: dict[int, str] = {}
        self.lower = 0.0
        self.tracks: dict[Foot, list[FootMotion]] = {}
        self.starts: dict[Foot, list[float]] = {}
        self.fixed: dict[Foot, list[tuple[float, float, Vec]]] = {"LF": [], "RF": []}
        # (from, fully on the ball, until): a pivoting foot's support point (SOLVER 4.2)
        self.onball: dict[Foot, list[tuple[float, float, float]]] = {"LF": [], "RF": []}
        # Through a run of pivots on both feet the body goes between the feet, and back over
        # the foot the last one names (SOLVER 5, "The pivot on two feet").
        self.planted: dict[Foot, list[Planted]] = {"LF": [], "RF": []}
        self.run_ends: set[int] = set()  # steps that end a run of pivots on both feet
        # A run of pivots is one continuous turn (SOLVER 5): per step, its interval, its share
        # of the run's curve and its place in the run ("first", "middle", "last").
        self.runs: dict[int, tuple[float, float, Callable[[float], float], str]] = {}
        # Her hips through his run on a couple turn: per step, the interval and share.
        self.turn_runs: dict[int, tuple[float, float, Callable[[float], float]]] = {}
        self.shifts: list[Shift] = []
        self.turns: list[Turn] = []
        self.lowers: list[tuple[float, float, float, float]] = []
        # Couple turns (SOLVER 5, "The couple turn"): the steps, and for her, his pelvis.
        self.couple_turns: set[int] = set()
        self.wait_for_her: set[int] = set()  # his travelling steps while she pivots
        self.flows: set[int] = set()  # steps with a flow pivot of this dancer (SOLVER 18.9)
        self.passages: list[Passage] = []  # the pelvis over the balls of flow pivots (18.9, B)
        self.keeps: set[int] = set()  # his steps while she makes a flow pivot (18.9, C)
        # SOLVER 20.10, item 9: his step out of a run of pivots while she makes a flow pivot,
        # and when her body leaves her pivoting ball, by her content's timing.
        self.out_of_run: dict[int, float] = {}
        self.centre: Callable[[float], Vec] | None = None
        self.partner: Dancer | None = None
        self.landings: list[Landing] = []
        self.problems: list[Problem] = []
        # This dancer's next step, set by the caller before each step: whether a freed foot
        # stays where it stands (SOLVER, Forward ochos, the toe rule).
        self.next_step: RoleStep | None = None
        # SOLVER 19.3, 2: a close on a slow is still landing until here; no foot leaves, and no
        # step is measured from a foot, before it.
        self.free_from = -math.inf
        self.down_now = -math.inf  # the step being solved: when its foot lands
        self.held: set[int] = set()  # steps whose arrival a late close may not move (19.3, 2)
        self.turny: set[int] = set()  # steps that keep weight.turning (19.8, 6)
        self.spread_turns: set[int] = set()  # couple turns whose pivot runs through the step
        # ... and their heading's interval and share of the curve (SOLVER 19.5, 2)
        self.spread_runs: dict[int, tuple[float, float, Callable[[float], float]]] = {}
        turnout = math.radians(motion.steps.turnout)
        back = motion.weight.support_back
        free = other(weighted)
        w_yaw = heading + sigma(weighted) * turnout
        ball = add(pelvis, (back * math.cos(w_yaw), back * math.sin(w_yaw)))
        f_ball = add(ball, rotate(heading, (0.0, sigma(free) * motion.steps.collected)))
        f_yaw = heading + sigma(free) * turnout
        for foot, xy, yaw in ((weighted, ball, w_yaw), (free, f_ball, f_yaw)):
            self.tracks[foot] = [Still(FootPose(xy[0], xy[1], 0.0, yaw, 0.0, True))]
            self.starts[foot] = [-math.inf]

    # -- evaluation ---------------------------------------------------------------------------

    def _partner_landing(self, index: int) -> Landing | None:
        """The partner's landing on step ``index`` (the follower's partner is solved first)."""
        if self.partner is None:
            return None
        return next((r for r in self.partner.landings if r.index == index), None)

    def centre_end(self, index: int, t1: float) -> Vec | None:
        """Where the partner's step ``index`` brings his body: his support point at the
        landing (his pelvis at ``t1`` if he does not transfer)."""
        if self.partner is None or self.centre is None:
            return None
        mine = next((r for r in self.partner.landings if r.index == index), None)
        if mine is not None and mine.support is not None:
            return mine.support
        return self.centre(t1)

    def foot(self, foot: Foot, u: float) -> FootPose:
        k = bisect.bisect_right(self.starts[foot], u) - 1
        return self.tracks[foot][max(k, 0)].at(u)

    def support_of(self, pose: FootPose, back: float | None = None) -> Vec:
        if back is None:
            back = self.motion.weight.support_back
        return (pose.x - back * math.cos(pose.yaw), pose.y - back * math.sin(pose.yaw))

    def _tight(self, foot: Foot, u: float, pose: FootPose) -> Vec | None:
        for t0, t1, local in self.fixed[foot]:  # held in the foot's frame: turns in a pivot
            if t0 <= u < t1:
                return add(pose.xy, rotate(pose.yaw, local))
        return None

    def support(self, foot: Foot, u: float) -> Vec:
        """Support point of a foot at ``u``: a tight cross keeps its own (SOLVER 5); a foot
        about to pivot has it move onto the ball (SOLVER 4.2); a pivot on both feet holds it
        where it was (SOLVER 5)."""
        for held in self.planted[foot]:
            if held.t0 <= u < min(held.until, held.r1):
                here = lerp(held.start, held.point, smoothstep(held.t0, held.t1, u))
                if u >= held.r0:
                    own = self.support_of(self.foot(foot, u))
                    here = lerp(here, own, smoothstep(held.r0, held.r1, u))
                return here
        return self._support(foot, u)

    def _support(self, foot: Foot, u: float) -> Vec:
        pose = self.foot(foot, u)
        tight = self._tight(foot, u, pose)
        if tight is not None:
            return tight
        back = self.motion.weight.support_back
        for t0, t1, t_end in self.onball[foot]:
            if t0 <= u < t_end:
                back *= 1.0 - smoothstep(t0, t1, u)
                break
        return self.support_of(pose, back)

    def pelvis(self, u: float) -> Vec:
        for passage in self.passages:
            if passage.t0 <= u < passage.t1:
                return passage.at(u)
        k = bisect.bisect_right([s.t0 for s in self.shifts], u) - 1
        if k < 0:
            return self.support(self.start_weighted, u)
        shift = self.shifts[k]
        if u < shift.t1:
            end = shift.end if u < shift.land else self.support(shift.to_foot, u)
            s = smoothstep(shift.t0, shift.t1, u)
            if shift.centre is not None and shift.centre_end is not None:
                return around(shift.centre, shift.t0, shift.start, sub(end, shift.centre_end), s, u)
            return lerp(shift.start, end, s)
        return self.support(shift.to_foot, u)

    def yaw(self, u: float) -> float:
        return self.heading0 + sum(t.at(u) for t in self.turns)

    def step_yaw(self, u: float, through: int | None = None) -> float:
        """The heading as it would be with each pivot of a run on its own: what her landings
        are aimed at, so a continuous run leaves them where they were (SOLVER 5). With
        ``through``, a pivot of a later step than that one is left out: her landing is aimed
        at his frame as his step leaves it, not at the first degrees of his next pivot
        (SOLVER 18.8, 1)."""
        return self.heading0 + sum(
            t.stepwise(u)
            for t in self.turns
            if through is None or t.pivot_of is None or t.pivot_of <= through
        )

    def lower_at(self, u: float) -> float:
        value = 0.0
        for t0, t1, before, after in self.lowers:
            if u < t0:
                break
            value = before + (after - before) * smoothstep(t0, t1, u)
        return value

    # -- building -----------------------------------------------------------------------------

    def _push(self, foot: Foot, motion: FootMotion, where: str) -> None:
        track = self.tracks[foot]
        # A foot resting on its toe may set off before its heel is all the way up.
        landed = track[-1].t0 if isinstance(track[-1], Resting) else track[-1].t1
        if isinstance(track[-1], Moving) and isinstance(motion, Pivoting):
            landed = track[-1].arrive_at  # down at its target early, it may turn (20.8, 1)
        if motion.t0 < landed - EPS:
            self.problems.append(
                Problem("error", where, f"{self.role} {foot} starts moving before it has landed")
            )
        prior = track[-1]
        if isinstance(prior, Carried) and prior.trail and isinstance(motion, (Carried, Moving)):
            # A trailing foot that goes on into another pivot or a step stays on its toe (A3).
            track[-1] = prior = dataclasses.replace(prior, hold=True)
            if isinstance(motion, Carried):
                motion = dataclasses.replace(motion, from_up=True)
            else:
                motion = dataclasses.replace(motion, pitch0=prior.at(motion.a).pitch)
        track.append(motion)
        self.starts[foot].append(motion.t0)
        travels = not isinstance(motion, (Pivoting, Resting))
        # A tight cross, and the support on the ball of a pivot, end when the foot travels.
        fixed, onball, planted = self.fixed[foot], self.onball[foot], self.planted[foot]
        if travels and planted and planted[-1].until == math.inf:
            planted[-1] = dataclasses.replace(planted[-1], until=motion.t0)
        if travels and fixed and fixed[-1][1] == math.inf:
            fixed[-1] = (fixed[-1][0], motion.t0, fixed[-1][2])
        if travels and onball and onball[-1][2] == math.inf:
            onball[-1] = (onball[-1][0], onball[-1][1], motion.t0)

    def _after_return(self, standing: Foot, leave: float) -> float:
        """SOLVER 20.10, item 8: when the free foot may leave the floor. While the weight is
        still coming back over ``standing`` at the end of a run of pivots on both feet, the
        other foot stays down until it is over (``leave`` otherwise)."""
        for held in self.planted[standing]:
            if held.r0 <= leave < held.r1:
                return held.r1
        return leave

    def _pivot_support(
        self, foot: Foot, a: float, t0: float, delta: float, still: bool = True
    ) -> None:
        """Where a pivoting foot carries the body: a small pivot keeps the support point behind
        the ball, turning with the foot; a larger one moves it onto the ball (SOLVER 4.2, 5).
        Call before the pivot's motion is pushed."""
        # The body has arrived on the foot before it pivots: an arrival still running is ended
        # at the pivot's start (the pelvis is still through a pivot, SOLVER section 5). Not in
        # a flow pivot (``still`` False): the body arrives as the foot turns (SOLVER 18.9).
        if still and self.shifts:
            last = self.shifts[-1]
            if last.to_foot == foot and last.land <= t0 < last.t1:
                self.shifts[-1] = dataclasses.replace(last, t1=t0)
        if abs(delta) > SMALL_PIVOT + EPS:
            self._on_ball(foot, min(a, t0), t0)

    def _pivot_end(self, foot: Foot, over: float = -1.0) -> float | None:
        """When the last pivot on ``foot`` ends, if that is its last motion (and it turned more
        than ``over`` radians)."""
        last = self.tracks[foot][-1]
        if isinstance(last, Pivoting) and abs(last.spin.delta) > over + EPS:
            return last.t1
        return None

    def _on_ball(self, foot: Foot, t0: float, t1: float) -> None:
        entries = self.onball[foot]
        if entries and entries[-1][2] == math.inf:
            return  # already on the ball since an earlier pivot
        entries.append((t0, t1, math.inf))

    def reference(self, foot: Foot, u: float, pose: FootPose) -> Vec:
        """Where steps are measured from (SOLVER 4.1): the ball, or for a foot standing in a
        tight cross, the point level with the foot it crossed."""
        tight = self._tight(foot, u, pose)
        if tight is None:
            return pose.xy
        return add(pose.xy, sub(tight, self.support_of(pose)))

    def collected_xy(self, foot: Foot, u: float, moving: Foot, heading: float) -> Vec:
        offset = (0.0, sigma(moving) * self.motion.steps.collected)
        return add(self.reference(foot, u, self.foot(foot, u)), rotate(heading, offset))

    def default_place(self, rs: RoleStep, count: str) -> Vec:
        st = self.motion.steps
        k = self.step_scale
        s = sigma(rs.foot)  # type: ignore[arg-type]
        if rs.action == "fwd":
            return (st.stride[count] * k, 0.0)
        if rs.action == "back":
            return (-st.stride[count] * k, 0.0)
        if rs.action == "side":
            return (0.0, s * st.side * k)
        if rs.action == "cross":
            x = st.cross["x"] if rs.cross != "behind" else -st.cross["x"]
            return (x, -s * st.cross["y"])
        return (0.0, 0.0)  # close, change, brush

    def apply(
        self,
        index: int,
        land: float,
        window: float,
        count: str,
        rs: RoleStep | None,
        where: str,
        adjust: Adjust | None = None,
        lane_shift: dict[str, float] | None = None,
        toe_rest: bool = True,
        own: bool = False,
    ) -> Landing:
        """Solve one step. ``own``: a step the solver adds (a hold's close, the way back to
        neutral), which keeps its count (SOLVER 19.3, 2 is for the content's closes)."""
        record = Landing(index, self.role, land, None, "hold")
        a = land - window
        # Where the feet are measured from and when a foot may leave: after a late close has
        # landed (SOLVER 19.3, 2), else the window's start.
        a_feet = max(a, self.free_from)
        if rs is None or rs.action == "hold":
            if not self.free_collected(a_feet) and (rs is None or rs.free != "stay"):
                # Mid-stride, the free foot closes without weight on the hold's count.
                close = RoleStep(
                    foot=other(self.weighted),
                    action="close",
                    weight="none",
                    partner_side=self.lane,  # type: ignore[arg-type]
                    lower=rs.lower if rs is not None else None,
                )
                return self.apply(index, land, window, count, close, where, own=True)
            if not toe_rest:
                self._settle_free(a, land, where)
            if rs is not None:
                self._lower(a, land, rs.lower)
            self.lanes[index] = self.lane
            self.landings.append(record)
            return record
        m = self.motion
        duration = float(COUNTS[count])
        split = m.timing.slow if window >= 2 else m.timing.quick
        t_pivot = (a + m.pivot.start * window, a + m.pivot.end * window)  # fractions
        heel_pitch = -math.asin(min(1.0, m.pivot.heel_raise / self.body.ball_to_heel))
        turn = math.radians(rs.turn)
        record.foot, record.action = rs.foot, rs.action

        if rs.action == "pivot":
            foot = rs.foot
            assert foot is not None
            if foot != self.weighted:
                self.problems.append(
                    Problem("error", where, f"{self.role} pivots on {foot}, weight is on the other")
                )
                self.landings.append(record)
                return record
            delta = math.radians(rs.pivot.degrees)  # type: ignore[union-attr]
            # In a run the foot turns over the run's curve; the body's timing stays t_pivot.
            s0, s1, shape, part = self.runs.get(index, (*t_pivot, None, "single"))
            stand = self.foot(foot, s0)
            one_foot = rs.pivot.feet != "both"  # type: ignore[union-attr]
            spin = Spin(
                s0, s1, stand.xy, delta, shape, self._late(delta, shape) if one_foot else 1.0
            )
            free = other(foot)

            def before(f: Foot) -> FootMotion:
                prior = self.tracks[f][-1]  # in a run the heel is already up: not raised twice
                return (
                    prior.prior
                    if part in ("middle", "last") and isinstance(prior, Pivoting)
                    else prior
                )

            if rs.pivot.feet == "both":  # type: ignore[union-attr]
                # Neither foot travels: each turns on its own ball, and the body stays where
                # it is in the room (SOLVER 5, "The pivot on two feet").
                planted = self.planted[foot]
                last = index in self.run_ends
                first = not (planted and planted[-1].open)
                # A single pivot goes out over its first half and back over its second; in a
                # run, out over the whole first, and back from the start of the last one's
                # window to his arrival, the whole last step (SOLVER 20.10, item 8): back over
                # the last pivot alone took him 10 cm away from her in 0.4 count.
                half = (t_pivot[0] + t_pivot[1]) / 2 if last and first else t_pivot[1]
                back = (half, t_pivot[1]) if first else (a, land + m.weight.after * duration)
                if first:
                    # The weight goes between the feet over the first pivot (its first half if
                    # it is also the last), from where the body is when it starts.
                    here = self.pelvis(t_pivot[0])
                    self._pivot_support(foot, a, t_pivot[0], 0.0)
                    between = lerp(
                        self.support_of(stand), self.support_of(self.foot(free, t_pivot[0])), 0.5
                    )
                    planted.append(Planted(t_pivot[0], half, here, between))
                if last:
                    # ... and back over the named foot. The turn has undone any cross, so the
                    # foot's own support point is used from then.
                    planted[-1] = dataclasses.replace(planted[-1], r0=back[0], r1=back[1])
                    fixed = self.fixed[foot]
                    if fixed and fixed[-1][1] == math.inf:
                        fixed[-1] = (fixed[-1][0], t_pivot[1], fixed[-1][2])
                self._push(foot, Pivoting(spin, stand, heel_pitch, before(foot), part), where)
                other_stand = self.foot(free, s0)
                other_spin = Spin(s0, s1, other_stand.xy, delta, shape)
                prior = before(free)
                self._push(free, Pivoting(other_spin, other_stand, heel_pitch, prior, part), where)
            else:
                self._pivot_support(foot, a, t_pivot[0], delta)
                self._push(foot, Pivoting(spin, stand, heel_pitch, before(foot), part), where)
                begin = self._after_return(foot, max(a + split.release * window, self.free_from))
                collected = self.collected_xy(foot, begin, free, self.heading)
                # SOLVER 18.4: beside the standing shoe, not in it; in a large pivot, in close.
                large = abs(rs.pivot.degrees) >= m.pivot.tuck_from  # type: ignore[union-attr]
                fwd = (math.cos(stand.yaw), math.sin(stand.yaw))
                out = sub(collected, spin.center)
                collected = add(spin.center, beside(out, fwd, sigma(free)))
                times = self.tuck_times(spin, begin) if large else None
                tuck = add(spin.center, beside(out, fwd, sigma(free), m.pivot.tuck))
                yaw_end = self.heading + sigma(free) * math.radians(m.steps.turnout)
                carry = Carried(
                    spin,
                    begin,
                    self.foot(free, begin),
                    collected,
                    yaw_end,
                    math.radians(m.pivot.trail),
                    fwd=fwd,
                    tuck=tuck if times else None,
                    tucked=times,
                )
                self._push(free, carry, where)
            # A pivot of a run keeps its own interval (``step``) for her aim; a lone one is left
            # out of it until its own step (SOLVER 18.8, 1).
            self.turns.append(
                Turn(
                    s0,
                    s1,
                    delta,
                    shape,
                    t_pivot if shape else None,
                    spin.late,
                    pivot_of=None if shape else index,
                )
            )
            if turn:
                self.turns.append(Turn(a, land, turn))
            self.heading += delta + turn
            self._lower(a, land, rs.lower)
            record.pivot = (s0, s1)
            self.lanes[index] = self.lane
            self.landings.append(record)
            return record

        moving = rs.foot
        assert moving is not None
        standing = other(moving)
        if moving == self.weighted:
            self.problems.append(
                Problem(
                    "error", where, f"{self.role} moves {moving} ({rs.action}) while standing on it"
                )
            )
            self.landings.append(record)
            return record
        stand_time = a_feet
        stand = self.foot(standing, a_feet)
        down = land + (0.0 if own else self._late_close(index, rs, count, a, land))
        self.down_now = down  # for the follower's aim (19.3, 2)
        delta = math.radians(rs.pivot.degrees) if rs.pivot else 0.0
        spin = None
        flowing = index in self.flows
        early = False  # SOLVER 20.8, 1: a flow pivot that starts before its window
        if flowing:
            # SOLVER 18.9, A: a flow pivot has the whole transition, eased evenly.
            t_pivot = flow_interval(a, window, m)
            if m.flow.early and window < 2:
                start = self._early_start(standing, a, t_pivot[0])
                early = start < a - EPS
                t_pivot = (start, t_pivot[1])
        # SOLVER 19.5, 2: in a couple turn the pivot is spread over its step: the standing foot
        # turns from the release of the stepping foot to the landing, and the heading on to the
        # end of the weight shift, both eased, instead of a swivel before the step.
        spread = (
            rs.pivot is not None
            and index in self.spread_runs
            and index not in self.runs
            and not flowing
        )
        turn_from, turn_to, t_leave = t_pivot[0], t_pivot[1], t_pivot[0]
        shape = None
        if spread:
            # The heading (the body, "from up to down") from the release; the standing foot from
            # where the weight leaves it (SOLVER 5, rule 2), as before, to the landing.
            turn_from, turn_to, shape = self.spread_runs[index]
            t_pivot = (t_pivot[0], land)
        if rs.pivot and index in self.runs and not flowing:
            # SOLVER 19.6, 3: a change of weight that ends a run: the standing foot goes on
            # turning over the run's curve until the landing, the heading with it.
            s0, s1, shape, part = self.runs[index]
            stand_time = s0
            stand = self.foot(standing, s0)
            spin = Spin(s0, s1, stand.xy, delta, shape, self._late(delta, shape))
            prior = self.tracks[standing][-1]
            if isinstance(prior, Pivoting):
                prior = prior.prior  # the heel is already up from the run
            self._pivot_support(standing, a, s0, delta)
            self._push(standing, Pivoting(spin, stand, heel_pitch, prior, part), where)
            self.turns.append(Turn(s0, s1, delta, shape, t_pivot, spin.late))
            record.pivot = (s0, s1)
        elif rs.pivot:
            stand_time = t_pivot[0]
            stand = self.foot(standing, t_pivot[0])
            late = 1.0 if flowing or spread else self._late(delta)
            spin = Spin(t_pivot[0], t_pivot[1], stand.xy, delta, late=late)
            prior = self.tracks[standing][-1]
            still = not (flowing or spread)
            self._pivot_support(standing, a, t_pivot[0], delta, still=still)
            self._push(standing, Pivoting(spin, stand, heel_pitch, prior), where)
            self.turns.append(
                Turn(turn_from, turn_to, delta, shape, late=spin.late, pivot_of=index)
            )
            record.pivot = t_pivot
        if turn:
            t0, t1, shape = self.turn_runs.get(index, (a, land, None))
            self.turns.append(Turn(t0, t1, turn, shape))
        heading = self.heading + delta + turn

        # Lane changes belong to the leader, on travelling steps (SOLVER section 5).
        extra = 0.0
        new_lane = rs.partner_side
        if (
            lane_shift is not None
            and new_lane != self.lane
            and rs.place is None
            and rs.action in LANE_ACTIONS
        ):
            extra = -(lane_shift[new_lane] - lane_shift[self.lane])
        self.lane = new_lane
        self.lanes[index] = new_lane

        place = (rs.place.x, rs.place.y) if rs.place else self.default_place(rs, count)
        if rs.stride is not None:  # SOLVER 15: before the lane's sideways part is added
            place = (place[0] * rs.stride, place[1] * rs.stride)
        s = sigma(moving)
        offset = (place[0], place[1] + s * m.steps.collected + extra)
        ref = self.reference(standing, stand_time, stand)
        nominal = add(ref, rotate(heading, offset))
        yaw_target = heading + s * math.radians(m.steps.turnout)
        transfers = rs.transfers
        stand_landed = FootPose(stand.x, stand.y, 0.0, stand.yaw + delta, 0.0, True)
        tight = None
        if rs.action == "cross" and dist(nominal, stand.xy) < m.steps.tight_cross:
            tight = (self.support_of(stand_landed), heading)
            record.tight = True
        target, correction = nominal, None
        if adjust is not None:
            target, correction = adjust(
                index, land, duration, nominal, yaw_target, transfers, tight
            )
        record.nominal, record.correction, record.transfers = nominal, correction, transfers
        record.frame = heading

        current = self.foot(moving, a_feet)
        # Out of a tight cross the free foot does not collect (SOLVER 4.3, R1).
        out_of_cross = (
            rs.action not in OUT_OF_CROSS_EXCEPT
            and self._tight(standing, stand_time, stand) is not None
        )
        # SOLVER 20.8, 2: a foot whose heading is off its landing's (a close after `turn`) is set
        # down again, turned, unless that moves its heel less than a replace moves its ball.
        unturned = abs(math.remainder(yaw_target - current.yaw, math.tau)) * self.body.ball_to_heel
        if (
            spin is None
            and not rs.collect
            and dist(target, current.xy) < m.steps.replace_within
            and unturned < m.steps.replace_within
        ):
            record.replace = True
            landed = current
            down = land  # nothing travels: the weight goes over on the count
        else:
            # After a late close the foot leaves once that close is down (SOLVER 19.3, 2).
            release = self._after_return(standing, max(a + split.release * window, a_feet))
            motion = self._moving(
                rs,
                a_feet,
                down,
                window,
                (release - a_feet) / window,
                stand,
                ref,
                spin,
                delta,
                heading,
                current,
                target,
                yaw_target,
                out_of_cross,
                early,
            )
            if flowing and spin is not None:
                motion = dataclasses.replace(motion, comes_in=True)
                if abs(math.degrees(delta)) >= m.pivot.tuck_from:
                    # SOLVER 18.9, for Opus 1: a foot that tucks (18.4), near the standing
                    # foot, is in its frame. A smaller pivot keeps its foot's own heading.
                    shoe = self.body.ball_to_heel + m.checks.shoe_toe
                    near_yaw = stand.yaw + sigma(moving) * math.radians(m.steps.turnout)
                    # SOLVER 20.12, item 1: and its way in goes round the standing shoe.
                    half = m.checks.shoe_half_width
                    outline = (
                        Outline(shoe, 0.0, 2 * half + m.flow.round_clear, half)
                        if m.flow.round_clear is not None
                        else None
                    )

                    def near(mv: Moving) -> Moving:
                        return mv.near(
                            m.flow.near * shoe,
                            m.flow.near_frame * shoe,
                            near_yaw,
                            m.flow.near_ease,
                            m.flow.near_turn,
                            outline,
                            m.flow.round_from,
                            ROUND_FAST * m.checks.max_foot_speed * m.checks.count_seconds,
                        )

                    if early and motion.tucked is not None:
                        motion = least_hurried(motion, near)  # SOLVER 20.8, 1
                    else:
                        motion = near(motion)
            if (
                self.role == "follower"
                and rs.action in ("back", "side")
                and transfers
                and window >= 2
                and index not in self.couple_turns
            ):
                # The leg reaches and touches, then the body follows; in a quick window foot
                # and body go together (SOLVER 12, A2).
                touch = land - m.steps.early * window
                if touch > motion.t_r + EPS and (spin is None or spin.t1 <= touch + EPS):
                    motion = dataclasses.replace(motion, touch=touch)
                    record.touch = touch
            if index in self.couple_turns and self.centre is not None:
                motion = dataclasses.replace(motion, orbit=self.centre)
            self._push(moving, motion, where)
            landed = motion.at(down)
        if down > land:
            # SOLVER 19.3, 2: the body still arrives on the standing foot until the count.
            record.down = down
            self.free_from = down
            self._arrive_by(standing, a, land)
        record.target = landed.xy if record.replace else target
        if tight is not None:
            point = level_with(self.support_of(landed), tight[0], heading)
            local = rotate(-landed.yaw, sub(point, landed.xy))
            self.fixed[moving].append((land, math.inf, local))
        if transfers:
            w_before, w_after, w_arrive = self.weights(index)
            t0 = land - w_before * window
            turning = index in self.couple_turns
            keeps = index in self.keeps and not turning
            if turning:
                # A couple turn: the weight leaves as the pivot starts (SOLVER 5, rule 2).
                t0 = min(t0, t_leave)  # where the pivot started before it was spread (19.5, 2)
            elif keeps:
                # SOLVER 18.9, C: she makes a flow pivot and he keeps moving: from his last
                # arrival on, no hold, not even for a small pivot of his own (a large one is
                # danced on the ball and keeps its rule).
                last = self.shifts[-1] if self.shifts else None
                t0 = land - w_arrive * window
                if last is not None and abs(last.land - a) <= EPS:
                    t0 = min(t0, last.t1)
                if index in self.out_of_run:
                    # SOLVER 20.10, item 9: out of a run of pivots his weight leaves as hers
                    # leaves her pivoting ball, if that is earlier; not before his window.
                    t0 = max(a, min(t0, self.out_of_run[index]))
                for t_end in (
                    record.pivot[1] if record.pivot and abs(delta) > SMALL_PIVOT + EPS else None,
                    self._pivot_end(standing, SMALL_PIVOT),
                ):
                    if t_end is not None and t_end < land:
                        t0 = max(t0, t_end)
            else:
                if index in self.wait_for_her:
                    # She pivots while he travels: he waits for her pivot, as she does, so he
                    # does not walk into her while she turns (SOLVER 5, "Zigzag").
                    t0 = max(t0, t_pivot[1])
                # Her pivot, then her step: the body leaves the standing foot only once the
                # pivot on it is over, and a pivot just before stays still too (SOLVER 5).
                # While he turns in place she travels round him: a small pivot does not hold
                # her, her body rides on as his does through his own (SOLVER 20.11, item 3:
                # held, her free foot crossed under her far hip and her hips sank 7.9 cm).
                small = -1.0
                if self.partner is not None and index in self.partner.runs:
                    small = SMALL_PIVOT
                for t_end in (
                    record.pivot[1] if record.pivot and abs(delta) > small + EPS else None,
                    self._pivot_end(standing, small),
                ):
                    if t_end is not None and t_end < land:
                        t0 = max(t0, t_end)
            t1 = land + (w_arrive if keeps else w_after) * duration
            end = self.support(moving, down)
            if down > land and not turning:
                # SOLVER 19.3, 2: the body passes the standing foot on the count and the shift
                # is centred on the late landing.
                t0, t1 = land, 2.0 * down - land
                record.late = True
            over = None
            if flowing and m.flow.pass_over and record.pivot is not None and not turning:
                # SOLVER 18.9, B: the body passes over the pivoting foot, it does not wait on it.
                over = self._pass_over(standing, moving, record.pivot, a, land, t1, end)
                t0 = t0 if over is None else over
            his = self._partner_landing(index)
            his_arrive = his.arrive if his is not None and his.late else None
            if his_arrive is not None and his_arrive > t1 and over is None and not turning:
                # SOLVER 19.3, 2: she arrives with him when a late close moves his arrival.
                t1, record.late = his_arrive, True
            last = self.shifts[-1] if self.shifts else None
            prior = self.landings[-1] if self.landings else None
            if last is not None and prior is not None and prior.late and prior.transfers:
                # A late arrival (19.3, 2) is not cut short by the next shift.
                t0 = max(t0, min(last.t1, t1 - EPS))
            start = self.pelvis(t0)  # from where the body is, even if a shift is still running
            centre, centre_end = (
                (self.centre, self.centre_end(index, t1)) if turning else (None, None)
            )
            self.shifts.append(Shift(t0, t1, down, start, end, moving, centre, centre_end))
            self.weighted = moving
            record.support, record.arrive = end, t1
            self._rest_toes(moving, standing, t0, t1, rs, toe_rest, where)
        self.heading = heading
        self._lower(a, land, rs.lower)
        self.landings.append(record)
        return record

    def _moving(
        self,
        rs: RoleStep,
        a: float,
        land: float,
        window: float,
        release: float,
        stand: FootPose,
        ref: Vec,
        spin: Spin | None,
        delta: float,
        heading: float,
        current: FootPose,
        target: Vec,
        yaw_target: float,
        out_of_cross: bool = False,
        early: bool = False,
    ) -> Moving:
        m = self.motion
        s = sigma(rs.foot)  # type: ignore[arg-type]
        center = stand.xy
        p0 = sub(current.xy, center)
        collected = add(ref, rotate(heading, (0.0, s * m.steps.collected)))
        p1 = rotate(-delta, sub(collected, center))
        fwd = (math.cos(stand.yaw), math.sin(stand.yaw))
        p1 = beside(
            p1, fwd, s, m.pivot.tuck if abs(math.degrees(delta)) >= m.pivot.tuck_from else None
        )
        p2 = rotate(-delta, sub(target, center))
        l1, l2 = dist(p0, p1), dist(p1, p2)
        if rs.action == "cross" or out_of_cross:
            mode = "cross"  # a quadratic curve, no collect waypoint
        elif l1 < 0.01 or l2 < 0.01:
            mode = "line"  # starts collected, or ends collected (close, change)
        elif rs.collect:
            mode = "path"  # SOLVER 19.1: in beside the standing foot, then out, as content says
        elif rs.direct and dist(p0, p2) > 1e-6:
            mode = "onward"  # SOLVER 20.7: straight from where it stands, as content says
        elif dist(p0, p2) > 1e-6 and past_collected(p0, p1, p2) >= ONWARD_PAST:
            # Already past the standing foot: it goes on, it does not come back to collect
            # (SOLVER 4.2; the owner: "you keep going", after the cadencia's rock).
            mode = "onward"
        else:
            mode = "path"
        split = l1 / (l1 + l2) if mode == "path" else 0.0
        chord = sub(p2, p0)
        m0 = sub(p1, p0)
        m1a = scale(chord, split)  # equal velocity on both sides of p1 (chord-length speed)
        m1b = scale(chord, 1.0 - split)
        m2 = sub(p2, p1)
        ahead = m.steps.cross_clearance * (-1.0 if rs.cross == "behind" else 1.0)
        control = rotate(-delta, rotate(heading, (ahead, 0.0)))
        if out_of_cross:
            # Along the hips heading first, sideways last: the control point is the start moved
            # by the forward (or backward) part of the whole displacement.
            along = rotate(-delta, rotate(heading, (1.0, 0.0)))
            forward = chord[0] * along[0] + chord[1] * along[1]
            control = add(p0, scale(along, forward))
        lift = 0.0 if rs.action == "brush" else m.steps.lift
        if mode == "path":
            lift1 = lift
            lift2 = lift
            rise_by = max(minjerk_inverse(split), m.pitch.carry_from_collected)
        else:
            lift1 = 0.0
            lift2 = lift if dist(p0, p2) > 0.01 else 0.0
            rise_by = m.pitch.carry_from_collected
        over = (False, False)
        if lift > 0.0:
            # SOLVER 18.4: a way across the standing foot that cannot go round its heel passes
            # over the foot, low: the lessons keep the free toe at the floor in a pivot. Into
            # a cross it goes in front of the standing toes, and over them.
            if mode == "path":
                over = (goes_over(p0, p1, fwd), goes_over(p1, p2, fwd))
            else:
                over = (False, goes_over(p0, p2, fwd))
            lift1 = max(lift1, OVER_LIFT) if over[0] else lift1
            lift2 = max(lift2, OVER_LIFT) if over[1] else lift2
        rise = OVER_RISE
        first = over[0] if mode == "path" else over[1]
        if first:  # SOLVER 20.12, item 1: up before its shoe touches the standing one
            if mode == "path":

                def way(t: float) -> Vec:
                    return detour(p0, p1, fwd, t) or hermite(p0, p1, m0, m1a, t)
            elif mode == "cross":

                def way(t: float) -> Vec:
                    return bezier2(p0, control, p2, t)
            else:

                def way(t: float) -> Vec:
                    return detour(p0, p2, fwd, t) or lerp(p0, p2, t)

            rise = over_rise(
                way,
                fwd,
                current.yaw - stand.yaw,
                self.body.ball_to_heel,
                m.checks.shoe_toe,
                m.checks.shoe_half_width,
            )
        tucks = (
            spin is not None and mode == "path" and abs(math.degrees(delta)) >= m.pivot.tuck_from
        )
        moving = Moving(
            a=a,
            t_r=a + release * window,
            land=land,
            settle=land + m.pitch.heel_lower,
            center=center,
            spin=spin,
            mode=mode,
            p0=p0,
            p1=p1,
            p2=p2,
            split=split,
            m0=m0,
            m1a=m1a,
            m1b=m1b,
            m2=m2,
            control=control,
            lift1=lift1,
            lift2=lift2,
            yaw0=current.yaw,
            dyaw=yaw_target - delta - current.yaw,  # unwrapped: a long turn keeps its way
            pitch0=current.pitch,
            peel=math.radians(m.pitch.peel),
            rise_by=min(rise_by, 1.0 - m.pitch.flat_fraction),
            end_pitch=-math.radians(m.pitch.back_reach) if rs.action == "back" else 0.0,
            flat=m.pitch.flat_fraction,
            contact0=current.contact,
            fwd=fwd,
            over=over,
            rise=rise,
            tucked=self.tuck_times(spin, a + release * window, step=True) if tucks else None,
            toe_most=m.pivot.toe_most if tucks else None,
            toe_len=m.checks.shoe_toe,
        )
        return moving

    def _pass_over(
        self,
        standing: Foot,
        moving: Foot,
        pivot: tuple[float, float],
        a: float,
        land: float,
        t1: float,
        end: Vec,
    ) -> float | None:
        """SOLVER 18.9, B: the shift onto ``standing`` (landed at ``a``), the turn on it and the
        shift off it to ``moving`` become one passage over its support point at the middle of
        the turn; a passage that ends on ``standing`` goes on. Returns when the shift off it
        starts (the middle of the turn); None if the body did not come onto it with a shift."""
        last = self.shifts[-1] if self.shifts else None
        if last is None or last.to_foot != standing or abs(last.land - a) > EPS:
            return None
        fl = self.motion.flow
        mid = (pivot[0] + pivot[1]) / 2

        def follow(u: float) -> Vec:
            return self.support(moving, u)

        ball = self.support(standing, mid)
        prev = self.passages[-1] if self.passages else None
        if prev is not None and prev.foot == standing and abs(prev.land - a) <= EPS:
            prev.extend(mid, ball, t1, end, moving, land)
            prev.follow = follow
        else:
            self.passages.append(
                Passage(
                    [last.t0, mid, t1],
                    [last.start, ball, end],
                    moving,
                    land,
                    fl.carry,
                    fl.dwell,
                    follow,
                )
            )
        # The weight is all on the pivoting foot as the body passes over it.
        self.shifts[-1] = dataclasses.replace(last, t1=mid)
        for rec in reversed(self.landings):
            if rec.transfers and rec.foot == standing and abs(rec.land - a) <= EPS:
                rec.arrive = mid
                break
        return mid

    def _early_start(self, standing: Foot, a: float, start: float) -> float:
        """SOLVER 20.8, 1: when a flow pivot in a quick's window may start: where the weight
        starts onto ``standing`` (the shift that lands at ``a``, weight.before), but not before
        that foot is down at its target; ``start`` if that is earlier."""
        last = self.shifts[-1] if self.shifts else None
        if last is None or last.to_foot != standing or abs(last.land - a) > EPS:
            return start
        track = self.tracks[standing][-1]
        down = track.arrive_at if isinstance(track, Moving) else track.t1
        return min(start, max(last.t0, down))

    def weights(self, index: int) -> tuple[float, float, float]:
        """weight.before, weight.after and flow.arrive for one step: weight.turning on a step
        where either dancer turns in a run, a couple turn or a flow pivot (SOLVER 19.8, 6)."""
        m = self.motion
        keep = m.weight.turning
        if keep is not None and index in self.turny:
            return keep, keep, keep
        return m.weight.before, m.weight.after, m.flow.arrive

    def _late_close(self, index: int, rs: RoleStep, count: str, a: float, land: float) -> float:
        """SOLVER 19.3, 2: how long after its count this step's foot lands (0: on the count). A
        close on a slow lands late when the body can still be arriving on the standing foot at
        the count: that arrival is a shift onto it landed at the window's start, ended before
        the count, not over a pivoting ball (18.9, B) or in a couple turn, nor one the partner
        makes over a ball (``held``); and not his close while she makes a flow pivot (18.9,
        C, his own timing), nor one the next step pivots on, which needs the foot down."""
        late = late_close(rs, count, self.motion)
        turns = self.couple_turns
        if not late or index in self.keeps or index in turns or index - 1 in turns:
            return 0.0
        nxt = self.next_step
        if (
            nxt is not None
            and nxt.pivot is not None
            and nxt.foot is not None
            and (nxt.foot if nxt.action == "pivot" else other(nxt.foot)) == rs.foot
        ):
            return 0.0
        last = self.shifts[-1] if self.shifts else None
        standing = other(rs.foot)  # type: ignore[arg-type]
        if last is None or last.to_foot != standing or abs(last.land - a) > EPS:
            return 0.0
        if last.t1 > land + EPS or last.centre is not None or index - 1 in self.held:
            return 0.0
        if any(p.t0 - EPS <= last.t1 <= p.t1 + EPS for p in self.passages):
            return 0.0
        return late

    def _arrive_by(self, foot: Foot, a: float, u: float) -> None:
        """SOLVER 19.3, 2: the shift onto ``foot`` (landed at ``a``) now ends at ``u``, so the
        body does not stand and wait for a late close (``_late_close`` has found it)."""
        last = self.shifts[-1]
        self.shifts[-1] = dataclasses.replace(last, t1=u)
        for rec in reversed(self.landings):
            if rec.transfers and rec.foot == foot and abs(rec.land - a) <= EPS:
                rec.arrive, rec.late = u, True
                break

    def _late(self, delta: float, shape: object = None) -> float:
        """SOLVER 18.5, C: pivot.late for a one-foot pivot of late_from degrees or more, not
        in a run (``shape``); else 1, today's curve."""
        pv = self.motion.pivot
        return pv.late if shape is None and abs(math.degrees(delta)) >= pv.late_from else 1.0

    def tuck_times(
        self, spin: Spin, after: float, step: bool = False
    ) -> tuple[float, float] | None:
        """SOLVER 18.4: when the free ball is in at its tuck and when it leaves, in a pivot of
        tuck_from degrees or more; None if the foot leaves the floor too late for it. A step
        that pivots (``step``) comes from a stride away and has until mid-pivot."""
        pv = self.motion.pivot
        span = spin.t1 - spin.t0
        h0 = spin.t0 + (pv.step_tuck_in if step else pv.tuck_in) * span
        h1 = spin.t0 + (pv.step_tuck_out if step else 1.0 - pv.tuck_out) * span
        return (h0, h1) if h0 > after + 0.05 * span and h1 >= h0 else None

    def _rest_toes(
        self, moving: Foot, freed: Foot, t0: float, t1: float, rs: RoleStep, rest: bool, where: str
    ) -> None:
        """Over a weight shift: a foot taking weight where it stands puts its heel down, and the
        foot freed by a change in place, feet collected, or by any step after which it stays
        where it stands, rests on its toe (SOLVER, Forward ochos). The solver's own steps back
        to neutral (``rest`` False) stay flat."""
        taking = self.foot(moving, t0)
        if taking.pitch != 0.0 and isinstance(self.tracks[moving][-1], (Still, Resting)):
            self._push(moving, Resting(taking, t0, t1, 0.0), where)
        if rest and (
            (rs.action == "change" and self.free_collected(t1)) or self._freed_stays(freed)
        ):
            peel = -0.5 * math.radians(self.motion.pitch.peel)
            self._push(freed, Resting(self.foot(freed, t0), t0, t1, peel), where)

    def _freed_stays(self, freed: Foot) -> bool:
        """Whether a foot just freed stays where it stands until it takes weight again: the next
        step changes weight onto it in place, or is a hold with ``free: stay`` (SOLVER, Forward
        ochos: the toe rule for every freed foot that stays). A plain hold is not enough:
        mid-stride the free foot closes on it."""
        nxt = self.next_step
        if nxt is not None and nxt.action == "hold" and nxt.free == "stay":
            return True  # it waits out the hold where it stands
        return nxt is not None and nxt.action == "change" and nxt.foot == freed

    def _settle_free(self, a: float, land: float, where: str) -> None:
        """Back to neutral: a free foot resting on its toe puts its heel down."""
        free = other(self.weighted)
        last = self.tracks[free][-1]
        if isinstance(last, Resting) and last.pitch != 0.0:
            t0 = max(a, last.t1)
            t1 = land if land > t0 + EPS else t0 + 0.5
            self._push(free, Resting(self.foot(free, t0), t0, t1, 0.0), where)

    def _lower(self, t0: float, t1: float, value: float | None) -> None:
        """``lower`` is held until a step changes it (None: keep)."""
        if value is not None and value != self.lower:
            self.lowers.append((t0, t1, self.lower, value))
            self.lower = value

    def free_collected(self, u: float) -> bool:
        free = other(self.weighted)
        want = self.collected_xy(self.weighted, u, free, self.heading)
        return dist(self.foot(free, u).xy, want) < self.motion.steps.replace_within


# ---------------------------------------------------------------------------------------------
# The couple


@dataclass(frozen=True)
class SolveStep:
    """One counted step as the solver sees it."""

    land: float
    step: Step
    figure: str | None = None
    rep: int = 0
    step_in_figure: int = 0
    verified: bool = False
    kind: str = "content"  # content | padding | exit | rest

    @property
    def counts(self) -> int:
        return self.step.counts

    def where(self, name: str) -> str:
        if self.figure:
            rep = f" rep {self.rep + 1}" if self.rep else ""
            return (
                f"{name}: {self.figure}{rep} step {self.step_in_figure + 1} (count {self.land:g})"
            )
        return f"{name}: {self.kind} step (count {self.land:g})"


@dataclass
class Couple:
    name: str
    steps: list[SolveStep]
    leader: Dancer
    follower: Dancer
    content_counts: int
    total_counts: int
    first_window: int
    problems: list[Problem] = field(default_factory=list)
    chest: list[ChestCue] = field(default_factory=list)  # the leader's led chest
    opens: list[ChestCue] = field(default_factory=list)  # the embrace opened (SOLVER 14), m
    hips_outs: list[ChestCue] = field(default_factory=list)  # her hips out (20.11, item 4), m

    def dancer(self, role: Role) -> Dancer:
        return self.leader if role == "leader" else self.follower


def _from_expanded(steps: list[ExpandedStep]) -> list[SolveStep]:
    return [
        SolveStep(
            land=float(s.start),
            step=s.step,
            figure=s.figure,
            rep=s.rep,
            step_in_figure=s.step_in_figure,
            verified=s.verified,
            kind="padding" if s.padding else "content",
        )
        for s in steps
    ]


def drill_steps(sequence: Sequence, lib: Library) -> list[SolveStep]:
    """The sequence as the app plays it: expanded and padded to a phrase."""
    return _from_expanded(pad_to_phrase(expand_sequence(sequence, lib.figures)))


def figure_steps(figure: Figure, start: float = 0.0, kind: str = "content") -> list[SolveStep]:
    out, at = [], start
    for i, step in enumerate(figure.steps):
        out.append(
            SolveStep(
                land=float(at),
                step=step,
                figure=figure.id,
                step_in_figure=i,
                verified=figure.verified or step.verified,
                kind=kind,
            )
        )
        at += step.counts
    return out


REST_CUE = Cue(short="REST", long="Back to neutral before the repeat")
WAIT_CUE = Cue(short="WAIT", long="Rest")


def _windows(steps: list[SolveStep], first: float) -> list[float]:
    return [first if i == 0 else float(steps[i - 1].counts) for i in range(len(steps))]


def solve(
    name: str,
    steps: list[SolveStep],
    start: Weights,
    motion: Motion,
    rest_counts: int,
    strict: bool = True,
) -> Couple:
    """Solve the couple through ``steps`` plus a rest that returns both dancers to neutral.

    ``steps`` may end with padding (kind "padding"). Raises ``SolveError`` on error-level
    problems when ``strict``.
    """
    if not steps:
        raise SolveError(f"{name}: no steps")
    first = float(motion.first_window)
    if rest_counts < motion.first_window + 2:
        raise SolveError(f"{name}: the rest must be at least {motion.first_window + 2} counts")
    content = int(steps[-1].land + steps[-1].counts)
    real = [i for i, s in enumerate(steps) if s.kind != "padding"]
    if not real or real[-1] != len(real) - 1:
        raise SolveError(f"{name}: padding must come after the steps")
    real_end = steps[real[-1]].land + steps[real[-1]].counts

    # The tail: padding, then one slow of rest and waiting. Steps the solver adds to bring a
    # dancer back to neutral go into it (SOLVER section 6).
    tail = list(steps[len(real) :])
    rest_index = len(steps)
    tail.append(
        SolveStep(
            land=float(content),
            step=Step(count="S", cue=REST_CUE, verified=True),
            verified=True,
            kind="rest",
        )
    )
    at = content + 2
    while at < content + rest_counts:
        tail.append(
            SolveStep(
                land=float(at),
                step=Step(count="Q", cue=WAIT_CUE, verified=True),
                verified=True,
                kind="rest",
            )
        )
        at += 1
    total = content + rest_counts
    all_steps = list(steps[: len(real)]) + tail
    wins = _windows(all_steps, first)
    cfg = motion.couple
    k = couple_scale(motion)
    leader = Dancer("leader", motion, motion.rig.leader, (0.0, 0.0), math.pi / 2, start.leader, k)
    follower = Dancer(
        "follower",
        motion,
        motion.rig.follower,
        (0.0, cfg.distance),
        -math.pi / 2,
        start.follower,
        k,
    )

    def pivots_next(index: int) -> bool:
        """Whether the follower's foot landing at ``index`` pivots in the next window."""
        if index + 1 >= len(all_steps):
            return False
        now, nxt = all_steps[index].step.follower, all_steps[index + 1].step.follower
        if now is None or nxt is None or now.foot is None or nxt.foot is None:
            return False
        if nxt.pivot is None or abs(math.radians(nxt.pivot.degrees)) <= SMALL_PIVOT + EPS:
            return False  # a small pivot keeps the support point: placed as any landing
        if nxt.action == "pivot":
            return nxt.foot == now.foot
        return other(nxt.foot) == now.foot

    def turn_in_place_next(index: int) -> float:
        """The small `action: pivot` on the foot landing at ``index`` that comes next, radians
        (0 if none): that landing is aimed for after the turn (SOLVER section 5)."""
        if index + 1 >= len(all_steps):
            return 0.0
        now, nxt = all_steps[index].step.follower, all_steps[index + 1].step.follower
        if now is None or nxt is None or nxt.action != "pivot" or nxt.foot != now.foot:
            return 0.0
        delta = math.radians(nxt.pivot.degrees)  # type: ignore[union-attr]
        return delta if abs(delta) <= SMALL_PIVOT + EPS else 0.0

    # The leader's `chest`: the couple frame is his chest (SOLVER 4.4, item 5).
    chest = [
        ChestCue(
            s.land - wins[i] + CHEST_LEAD[0] * wins[i],
            s.land - wins[i] + CHEST_LEAD[1] * wins[i],
            math.radians(s.step.leader.chest),
        )
        for i, s in enumerate(all_steps)
        if s.step.leader is not None and s.step.leader.chest is not None
    ]
    # The leader's `open` (SOLVER 14): her pelvis is wanted further out along his chest, reached
    # with the chest lead and given back the same way.
    opens = [
        ChestCue(
            s.land - wins[i] + CHEST_LEAD[0] * wins[i],
            s.land - wins[i] + CHEST_LEAD[1] * wins[i],
            s.step.leader.open,
            figure=s.figure,
        )
        for i, s in enumerate(all_steps)
        if s.step.leader is not None and s.step.leader.open is not None
    ]
    # His `hips_out` (SOLVER 20.11, item 4): her pelvis further out the same way; both torsos
    # lean in over what her pelvis is really out by (pose._lean), so the chests stay.
    hips_outs = [
        ChestCue(
            s.land - wins[i] + CHEST_LEAD[0] * wins[i],
            s.land - wins[i] + CHEST_LEAD[1] * wins[i],
            s.step.leader.hips_out,
            figure=s.figure,
        )
        for i, s in enumerate(all_steps)
        if s.step.leader is not None and s.step.leader.hips_out is not None
    ]

    def follower_adjust(
        index: int,
        land: float,
        duration: float,
        nominal: Vec,
        foot_yaw: float,
        transfers: bool,
        tight: tuple[Vec, float] | None,
    ) -> tuple[Vec, float | None]:
        if not transfers:
            return nominal, None
        after = leader.weights(index)[1]
        arrive = land + after * duration
        # SOLVER 19.3, 2: she arrives with her own late close, centred on its landing, and
        # meets him where he arrives when a late close moves his arrival.
        if follower.down_now > land:
            arrive = 2.0 * follower.down_now - land
        his = next((r for r in leader.landings if r.index == index), None)
        if his is not None and his.late and his.arrive is not None:
            arrive = max(arrive, his.arrive)
        # SOLVER 19.8, 6: his pelvis where he arrives, his frame at the aim moment
        # (couple.aim_after), as far before that arrival as it is before weight.after.
        t = arrive - (after - cfg.aim_after) * duration
        lane = leader.lanes.get(index, "inside")
        out = chest_at(opens, land)[0] + chest_at(hips_outs, land)[0]
        offset = (cfg.distance + out, cfg.side[lane])
        # His chest for this step: reached before she lands, the next one starts after.
        # Not at the first degrees of his next pivot (SOLVER 18.8, 1), unless asked.
        through = None if cfg.aim_next_pivot else index
        frame = leader.step_yaw(t, through) + chest_at(chest, land)[0]
        centre = leader.pelvis(arrive)
        if index + 1 in turning:
            # Before a couple turn his next shift starts before this one ends: she meets him
            # where this step brings him, his support point at the landing (SOLVER 5).
            mine = next((r for r in leader.landings if r.index == index), None)
            if mine is not None and mine.support is not None:
                centre = mine.support
        required = add(centre, rotate(frame, offset))
        # A foot that pivots next has its support point on the ball by then (SOLVER 4.2).
        back = 0.0 if pivots_next(index) else motion.weight.support_back
        if tight is not None:
            # A tight cross: the crossed foot moves sideways only, keeping its forward offset.
            stand_support, heading = tight
            usual = (nominal[0] - back * math.cos(foot_yaw), nominal[1] - back * math.sin(foot_yaw))
            support = level_with(usual, stand_support, heading)
            miss = sub(required, support)
            left = (-math.sin(heading), math.cos(heading))
            sideways = miss[0] * left[0] + miss[1] * left[1]
            return add(nominal, scale(left, sideways)), math.hypot(*miss)
        # Before a small turn in place, the support point meets the required point after it.
        aim = foot_yaw + turn_in_place_next(index)
        ball = (required[0] + back * math.cos(aim), required[1] + back * math.sin(aim))
        return ball, dist(ball, nominal)

    turning = {i for i in real if couple_turn(all_steps[i].step)}
    leader.couple_turns = follower.couple_turns = turning

    def pivots_stepping(rs: RoleStep | None) -> bool:
        return (
            rs is not None
            and rs.action != "pivot"
            and rs.transfers
            and rs.pivot is not None
            and rs.pivot.feet != "both"
            and abs(rs.pivot.degrees) >= cfg.spread_from
        )

    # SOLVER 19.5, 2: a couple turn on a weight step of both, each with a pivot, spreads it:
    # the heading turns from the stepping foot's release to the end of the weight shift. Such
    # steps in a row, turning the same way, are one monotone curve, like a run of pivots, so
    # the turn does not slow between them; at the end of each step's shift (where she aims at
    # his frame) the heading is what it was.
    leader.spread_turns = follower.spread_turns = {
        i
        for i in turning
        if pivots_stepping(all_steps[i].step.leader) and pivots_stepping(all_steps[i].step.follower)
    }
    # A couple turn keeps weight.turning (19.8, 6): the end of its shift.
    after = motion.weight.after if motion.weight.turning is None else motion.weight.turning
    for dancer in (leader, follower):
        groups: list[list[int]] = []
        for n, i in enumerate(real):
            if i not in dancer.spread_turns:
                continue
            deg = getattr(all_steps[i].step, dancer.role).pivot.degrees  # type: ignore[union-attr]
            if groups and groups[-1][-1] == real[n - 1] and deg * groups[-1][0] > 0:
                groups[-1].append(i)
            else:
                groups.append([deg, i])  # type: ignore[list-item]
        for group in groups:
            run_steps = group[1:]
            first = run_steps[0]
            win = wins[first]
            split = motion.timing.slow if win >= 2 else motion.timing.quick
            times = [all_steps[first].land - win + split.release * win]
            angles = [0.0]
            for i in run_steps:
                s = all_steps[i]
                times.append(s.land + after * COUNTS[s.step.count])
                rs = getattr(s.step, dancer.role)
                angles.append(angles[-1] + math.radians(rs.pivot.degrees))
            curve = Monotone(times, angles)
            for k, i in enumerate(run_steps, start=1):
                dancer.spread_runs[i] = (times[k - 1], times[k], curve.share(k))
    leader.wait_for_her = {
        i
        for i in real
        if i not in turning
        and (lead := all_steps[i].step.leader) is not None
        and lead.action in LANE_ACTIONS
        and lead.transfers
        and (foll := all_steps[i].step.follower) is not None
        and foll.pivot is not None
    }
    follower.centre = leader.pelvis
    follower.partner = leader
    if motion.flow.apply:  # SOLVER 18.9
        # Not in a couple turn: its weight already leaves as the pivot starts (SOLVER 5), and
        # an earlier start would leave the last landing before the body is on it (test 4).
        for dancer in (leader, follower):
            dancer.flows = flow_steps(all_steps, dancer.role, motion.flow.from_) - turning
        if motion.flow.keep_moving:  # C: he keeps moving while she turns
            leader.keeps = set(follower.flows)
    # SOLVER 19.3, 2: a late close moves both arrivals or neither; not one over a ball.
    leader.held, follower.held = set(follower.flows), set(leader.flows)

    def both_feet(rs: RoleStep | None) -> Foot | None:
        if rs is not None and rs.action == "pivot" and rs.pivot is not None:
            return rs.foot if rs.pivot.feet == "both" else None
        return None

    for dancer in (leader, follower):
        mine = [getattr(all_steps[i].step, dancer.role) for i in real]
        dancer.run_ends = {
            i
            for n, i in enumerate(real)
            if (foot := both_feet(mine[n])) is not None
            and (n + 1 >= len(real) or both_feet(mine[n + 1]) != foot)
        }

    # A run of pivots is one continuous turn (SOLVER 5): two or more `action: pivot` steps in a
    # row on the same standing foot, turning the same way. The heading goes through one monotone
    # curve: from the start of the first pivot to each step's landing, where it is what it was.
    def pivot_of(rs: RoleStep | None) -> tuple[Foot, float] | None:
        if rs is None or rs.action != "pivot" or rs.pivot is None or rs.foot is None:
            return None
        return rs.foot, math.radians(rs.pivot.degrees)

    for dancer in (leader, follower):
        runs: list[list[int]] = []
        for n, i in enumerate(real):
            here = pivot_of(getattr(all_steps[i].step, dancer.role))
            prev = pivot_of(getattr(all_steps[real[n - 1]].step, dancer.role)) if n else None
            joins = (
                here is not None
                and prev is not None
                and runs
                and runs[-1][-1] == real[n - 1]
                and here[0] == prev[0]
                and here[1] * prev[1] > 0
            )
            if joins:
                runs[-1].append(i)
            elif here is not None and here[1] != 0:
                runs.append([i])
        if dancer is leader:
            # SOLVER 19.6, 3 (19.8, 9): his change of weight on the last pivot of a run, a
            # `close` or `side` of the free foot with weight and a pivot the same way, ends the
            # run instead of following it: the heading stays the one turn.
            for run_steps in (r for r in runs if len(r) >= 2):
                at = real.index(run_steps[-1])
                if at + 1 >= len(real):
                    continue
                nxt = real[at + 1]
                rs = all_steps[nxt].step.leader
                foot, delta = pivot_of(all_steps[run_steps[-1]].step.leader)  # type: ignore[misc]
                if (
                    rs is not None
                    and rs.action in ("close", "side")
                    and rs.transfers
                    and rs.foot == other(foot)
                    and rs.pivot is not None
                    and rs.pivot.feet != "both"
                    and rs.pivot.degrees * delta > 0
                ):
                    run_steps.append(nxt)
        for run_steps in (r for r in runs if len(r) >= 2):
            first = run_steps[0]
            start_at = all_steps[first].land - wins[first] * (1.0 - motion.pivot.start)
            times = [start_at] + [all_steps[i].land for i in run_steps]
            angles = [0.0]
            for i in run_steps:
                rs = getattr(all_steps[i].step, dancer.role)
                angles.append(angles[-1] + math.radians(rs.pivot.degrees))
            curve = Monotone(times, angles)
            last = len(run_steps)
            for k, i in enumerate(run_steps, start=1):
                part = "first" if k == 1 else "last" if k == last else "middle"
                dancer.runs[i] = (times[k - 1], times[k], curve.share(k), part)
            if dancer is leader and all(i in turning for i in run_steps):
                # Her hips go round with him at the same pace (SOLVER 5, "Her side").
                hers = [math.radians(all_steps[i].step.follower.turn) for i in run_steps]  # type: ignore[union-attr]
                if all(t * hers[0] > 0 for t in hers):
                    totals = [0.0]
                    for t in hers:
                        totals.append(totals[-1] + t)
                    her_curve = Monotone(times, totals)
                    for k, i in enumerate(run_steps, start=1):
                        follower.turn_runs[i] = (times[k - 1], times[k], her_curve.share(k))

    # SOLVER 19.8, 6: the steps that keep weight.turning, for both dancers.
    turny = set(leader.runs) | set(follower.runs) | turning | leader.flows | follower.flows
    # And the step before each: its arrival is overlapped by the turning step's early weight
    # (ruled 2026-12-12: cadencia_right_turn's change before the couple turn, test 4).
    turny |= {i - 1 for i in turny}
    leader.turny = follower.turny = turny

    # SOLVER 20.10, item 9: his step out of a run of pivots, while she makes a flow pivot in
    # it: when her passage leaves her pivoting ball, the middle of her pivot (18.9, B), timed
    # from the content (18.9, A, with 20.8, 1's early start from her landing on its count).
    # He is solved before her, so it cannot be read from her solve.
    for i in leader.keeps:
        if i - 1 in leader.runs and i not in leader.runs:
            win = wins[i]
            a = all_steps[i].land - win
            t0, t1 = flow_interval(a, win, motion)
            if motion.flow.early and win < 2:
                t0 = min(t0, a)
            leader.out_of_run[i] = (t0 + t1) / 2

    # SOLVER 19.6, 4: a chest led on a step of a run of his pivots (its first, or the first
    # that leads) is given back onto his hips over the run's last pivot: the chest starts the
    # turn before the hips and stops before them.
    for i, (s0, s1, _, part) in sorted(leader.runs.items()):
        if part != "last":
            continue
        first = max(j for j, r in leader.runs.items() if j <= i and r[3] == "first")
        led = [all_steps[j].step.leader for j in range(first, i)]
        if any(rs is not None and rs.chest for rs in led):
            chest.append(ChestCue(s0, s1, 0.0, led=1.0))
    chest.sort(key=lambda c: c.t0)

    def run(dancer: Dancer, adjust: Adjust | None, lanes: dict[str, float] | None) -> dict:
        def role_of(j: int) -> RoleStep | None:
            st = all_steps[j].step
            return st.leader if dancer.role == "leader" else st.follower

        for i in real:
            s = all_steps[i]
            role = role_of(i)
            dancer.next_step = role_of(i + 1) if i + 1 < len(all_steps) else None
            dancer.apply(i, s.land, wins[i], s.step.count, role, s.where(name), adjust, lanes)
        extra: dict[int, RoleStep] = {}
        start_foot = dancer.start_weighted
        lane = dancer.lane  # the solver's own steps never change lanes
        if dancer.weighted != start_foot:
            extra[rest_index] = RoleStep(foot=start_foot, action="change", partner_side=lane)
        elif not dancer.free_collected(real_end):
            at_end = next(
                i for i in range(len(real), len(all_steps)) if all_steps[i].land >= real_end
            )
            extra[at_end] = RoleStep(
                foot=other(start_foot), action="close", weight="none", partner_side=lane
            )
        for i in range(len(real), len(all_steps)):
            s = all_steps[i]
            role = s.step.leader if dancer.role == "leader" else s.step.follower
            role = extra.get(i, role)
            dancer.apply(
                i, s.land, wins[i], s.step.count, role, s.where(name), adjust, lanes, False, True
            )
        return extra

    lead_extra = run(leader, None, cfg.side)
    foll_extra = run(follower, follower_adjust, None)
    for i in sorted(set(lead_extra) | set(foll_extra)):
        s = all_steps[i]
        step = s.step.model_copy(
            update={
                "leader": lead_extra.get(i, s.step.leader),
                "follower": foll_extra.get(i, s.step.follower),
            }
        )
        all_steps[i] = SolveStep(
            land=s.land, step=step, figure=s.figure, rep=s.rep, verified=True, kind=s.kind
        )

    couple = Couple(
        name,
        all_steps,
        leader,
        follower,
        content,
        total,
        motion.first_window,
        chest=chest,
        opens=opens,
        hips_outs=hips_outs,
    )
    problems = leader.problems + follower.problems
    for s in all_steps:
        lead, foll = s.step.leader, s.step.follower
        if lead and foll and lead.partner_side != foll.partner_side:
            problems.append(
                Problem(
                    "warning",
                    s.where(name),
                    f"partner_side differs: leader {lead.partner_side}, "
                    f"follower {foll.partner_side}",
                )
            )
    for rec in follower.landings:
        if rec.correction is not None and rec.correction > cfg.max_correction:
            problems.append(
                Problem(
                    "error",
                    all_steps[rec.index].where(name),
                    f"follower lands {rec.correction:.2f} m from where her own footwork puts her "
                    f"(limit {cfg.max_correction:.2f}): the two roles' footwork does not "
                    "describe the same movement",
                )
            )
    couple.problems = problems
    errors = [p for p in problems if p.level == "error"]
    if strict and errors:
        raise SolveError("\n".join(str(p) for p in errors))
    return couple


def turns_in_place(couple: Couple) -> list[tuple[float, float, float, Foot]]:
    """The follower's small turns in place and the landings aimed for after them (SOLVER 5):
    (start of the weight shift onto the landing, landing, end of the turn, foot)."""
    out = []
    by_index = {rec.index: rec for rec in couple.follower.landings}
    for i in range(len(couple.steps) - 1):
        now, nxt = couple.steps[i].step.follower, couple.steps[i + 1].step.follower
        if now is None or nxt is None or nxt.action != "pivot" or nxt.foot != now.foot:
            continue
        if abs(math.radians(nxt.pivot.degrees)) > SMALL_PIVOT + EPS:  # type: ignore[union-attr]
            continue
        turn = by_index.get(i + 1)
        if turn is not None and turn.pivot is not None and now.transfers:
            land = couple.steps[i].land
            shift = next(
                (s for s in couple.follower.shifts if s.land == land and s.to_foot == now.foot),
                None,
            )
            out.append((shift.t0 if shift else land, land, turn.pivot[1], now.foot))
    return out


def pivots_out(couple: Couple) -> list[tuple[float, float, Foot]]:
    """The follower's small pivots on the foot she stands on, other than a turn in place (SOLVER
    8, 5b, "the same on the way out"): (start of the pivot, her next landing on the other foot,
    the pivoting foot)."""
    in_place = {t1 for _, _, t1, _ in turns_in_place(couple)}
    landings = couple.follower.landings
    out = []
    for n, rec in enumerate(landings):
        if rec.pivot is None or rec.pivot[1] in in_place:
            continue
        rs = couple.steps[rec.index].step.follower
        if rs is None or rs.pivot is None:
            continue
        if abs(math.radians(rs.pivot.degrees)) > SMALL_PIVOT + EPS:
            continue
        foot = rs.foot if rs.action == "pivot" else other(rs.foot)  # type: ignore[arg-type]
        end = next(
            (r.land for r in landings[n:] if r.transfers and r.foot == other(foot)),
            couple.total_counts,
        )
        out.append((rec.pivot[0], end, foot))  # type: ignore[arg-type]
    return out


def refit_places(couple: Couple, least: float = 0.0005) -> list[tuple[str, int, Vec, float]]:
    """Her places that would bring each correction of the clip's own content to nothing:
    (figure, the step's index in it, place x and y, the correction now), for corrections over
    ``least`` m. Her foot lands where the leader wants her whatever its place says, so the place
    only moves the correction; a tight cross (its correction sideways only) and a step without a
    place are left out."""
    out = []
    for rec in couple.follower.landings:
        s = couple.steps[rec.index]
        rs = s.step.follower
        if s.kind != "content" or s.figure is None or rs is None or rs.place is None:
            continue
        if rec.correction is None or rec.correction <= least or rec.tight:
            continue
        if rec.target is None or rec.nominal is None or rec.frame is None:
            continue
        dx, dy = rotate(-rec.frame, sub(rec.target, rec.nominal))
        out.append((s.figure, s.step_in_figure, (rs.place.x + dx, rs.place.y + dy), rec.correction))
    return out


def solve_drill(sequence: Sequence, lib: Library, motion: Motion, strict: bool = True) -> Couple:
    return solve(
        sequence.id,
        drill_steps(sequence, lib),
        sequence.start,
        motion,
        motion.rest_counts.drill,
        strict,
    )


def solve_figure(
    figure: Figure, motion: Motion, strict: bool = True, lib: Library | None = None
) -> Couple:
    """Solve one figure from neutral, as a loop (SOLVER section 6).

    A figure with a ``lead_in`` is preceded by that figure's steps, kind "entry" (SOLVER 16;
    one level deep). A figure that ends outside partner, or with a dancer standing in a tight
    cross, or with the leader's free foot ahead of him, is followed by an exit figure so that
    the clip can repeat.
    """
    lead = lib.figures.get(figure.lead_in) if (lib and figure.lead_in) else None
    if figure.lead_in and lead is None:
        raise SolveError(f"{figure.id}: no lead-in figure {figure.lead_in!r}")
    # Whether it needs an exit is the figure's own business: judged on the figure alone.
    steps = figure_steps(figure)
    first = solve(figure.id, steps, figure.start, motion, motion.rest_counts.figure, False)
    content_end = float(figure.counts)
    crossed = any(
        entry[0] <= content_end < entry[1]
        for d in (first.leader, first.follower)
        for entry in d.fixed["LF"] + d.fixed["RF"]
    )
    # A free foot left ahead walks on: closing it would be the collect the owner ruled out
    # ("you keep going", after the cadencia's rock; SOLVER 6).
    standing = end_weights(figure)["leader"]
    # Measured at the figure's last landing: after it the solver's own close has begun.
    # A late close (SOLVER 19.3, 2) at its landing, not at its count.
    last = max(
        (r.foot_down for r in first.leader.landings if first.steps[r.index].kind == "content"),
        default=content_end,
    )
    if standing is not None:
        on, off = first.leader.foot(standing, last), first.leader.foot(other(standing), last)
        yaw = first.leader.yaw(last)
        ahead = (off.x - on.x) * math.cos(yaw) + (off.y - on.y) * math.sin(yaw)
    else:
        ahead = 0.0
    if end_lane(figure) != "inside" or crossed or ahead > FREE_AHEAD_WALKS_ON:
        free = other(end_weights(figure)["leader"])
        # A tight cross is undone by the content's own continuation, not a walk; no fallback.
        exit_id = (motion.loop_exit_cross if crossed else motion.loop_exit).get(free)
        exit_fig = lib.figures.get(exit_id) if (lib and exit_id) else None
        if exit_fig is None or exit_fig.start.leader != end_weights(figure)["leader"]:
            raise SolveError(
                f"{figure.id}: ends outside partner, crossed or with the free foot ahead, and "
                f"has no exit for the leader's free {free} (motion.yaml loop_exit)"
            )
        steps += figure_steps(exit_fig, content_end, kind="exit")
    start = figure.start
    if lead is not None:
        begin = float(lead.counts)
        start = lead.start
        steps = figure_steps(lead, kind="entry") + [
            dataclasses.replace(s, land=s.land + begin) for s in steps
        ]
    return solve(figure.id, steps, start, motion, motion.rest_counts.figure, strict)
