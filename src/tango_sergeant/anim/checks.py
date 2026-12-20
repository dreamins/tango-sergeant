"""The solver's own tests (SOLVER section 8), run on every solve and by ``tango anim check``.

Failures break a section 8 test; warnings are the ones the design calls warnings (clearance,
frame errors). ``metrics`` are the numbers to watch while tuning (R1).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..choreo.model import Foot, other
from .curves import wrap
from .params import Motion
from .pose import (
    FEET,
    DancerPoses,
    Poses,
    chest_front,
    chest_spans,
    embrace_open,
    embrace_shut,
    facing_errors,
    hip_release,
    hips_out_in_force,
    open_in_force,
    walk_factor,
)
from .solve import Couple, flow_windows, join_windows, pivots_out, turns_in_place

__all__ = ["hips_out_in_force", "open_in_force"]  # re-exported from pose (SOLVER 20.11)

# 5b: her weight still settling on a foot turned on its still ball (SOLVER 8, 5b).
SETTLING = 0.005
WALK_FIGURES = {"walk_in"}  # SOLVER 8.11: the leader walking straight keeps his hips level


@dataclass
class Report:
    name: str
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.failures


def _pivot_samples(couple: Couple, poses: Poses, role: str) -> dict[Foot, np.ndarray]:
    """Per foot, which sample steps (k -> k+1) lie inside one of its pivot intervals."""
    flags = {f: np.zeros(len(poses.u) - 1, dtype=bool) for f in FEET}
    for rec in couple.dancer(role).landings:  # type: ignore[arg-type]
        if rec.pivot is None or rec.foot is None:
            continue
        foot = rec.foot if rec.action == "pivot" else other(rec.foot)
        rs = getattr(couple.steps[rec.index].step, role)
        both = rs is not None and rs.pivot is not None and rs.pivot.feet == "both"
        a, b = poses.index(rec.pivot[0]), poses.index(rec.pivot[1])
        for f in FEET if both else (foot,):  # a pivot on both feet turns both (SOLVER 5)
            flags[f][max(a - 1, 0) : b + 1] = True
    return flags  # type: ignore[return-value]


def _shoe(d: DancerPoses, foot: str, body, c) -> tuple[np.ndarray, np.ndarray]:
    """Heel and toe of a shoe in plan, per sample: the heel's reach shortens as it rises."""
    yaw = d.foot_yaw[foot]
    direction = np.stack([np.cos(yaw), np.sin(yaw)], axis=1)
    ball = d.ball[foot][:, :2]
    heel = ball - direction * (body.ball_to_heel * np.cos(d.pitch[foot]))[:, None]
    return heel, ball + direction * c.shoe_toe


def _point_segment(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> np.ndarray:
    ab = b - a
    t = np.clip(np.sum((p - a) * ab, axis=1) / np.maximum(np.sum(ab * ab, axis=1), 1e-12), 0, 1)
    return np.linalg.norm(p - (a + ab * t[:, None]), axis=1)


def segment_distance(a1, b1, a2, b2) -> np.ndarray:
    """Distance between two plan segments per sample (zero where they cross)."""
    d = np.minimum.reduce(
        [
            _point_segment(a1, a2, b2),
            _point_segment(b1, a2, b2),
            _point_segment(a2, a1, b1),
            _point_segment(b2, a1, b1),
        ]
    )

    def side(p, a, b):
        return np.sign(
            (b[:, 0] - a[:, 0]) * (p[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (p[:, 0] - a[:, 0])
        )

    crossing = (side(a2, a1, b1) * side(b2, a1, b1) < 0) & (side(a1, a2, b2) * side(b1, a2, b2) < 0)
    return np.where(crossing, 0.0, d)


def _shoe_gap(lead: DancerPoses, foll: DancerPoses, motion: Motion) -> tuple[float, tuple]:
    """The least gap between a leader's shoe and a follower's shoe that are both low, and where:
    (sample, the two feet, each on the floor or in the air there)."""
    c = motion.checks
    best, where = math.inf, (0, "")

    def state(d: DancerPoses, foot: str, k: int) -> str:
        return "on the floor" if d.contact[foot][k] else "in the air"

    for lf in FEET:
        a1, b1 = _shoe(lead, lf, motion.rig.body("leader"), c)
        for ff in FEET:
            a2, b2 = _shoe(foll, ff, motion.rig.body("follower"), c)
            gap = segment_distance(a1, b1, a2, b2) - 2 * c.shoe_half_width
            low = (lead.ball[lf][:, 2] < c.shoe_low) & (foll.ball[ff][:, 2] < c.shoe_low)
            gap = np.where(low, gap, np.inf)
            k = int(np.argmin(gap))
            if gap[k] < best:
                text = (
                    f"leader {lf} ({state(lead, lf, k)}) and follower {ff} ({state(foll, ff, k)})"
                )
                best, where = float(gap[k]), (k, text)
    return best, where


def _own_shoe_gaps(d: DancerPoses, role: str, motion: Motion, low_at: float) -> np.ndarray:
    """Per sample, the gap between a dancer's two shoes in plan while both balls are lower than
    ``low_at`` (elsewhere infinite)."""
    c = motion.checks
    body = motion.rig.body(role)
    a1, b1 = _shoe(d, "LF", body, c)
    a2, b2 = _shoe(d, "RF", body, c)
    gap = segment_distance(a1, b1, a2, b2) - 2 * c.shoe_half_width
    low = (d.ball["LF"][:, 2] < low_at) & (d.ball["RF"][:, 2] < low_at)
    return np.where(low, gap, np.inf)


def _own_shoe_gap(d: DancerPoses, role: str, motion: Motion) -> float:
    """The least gap between a dancer's two shoes while both are low."""
    gap = _own_shoe_gaps(d, role, motion, motion.checks.shoe_low)
    return float(gap.min()) if gap.size else math.inf


def crossed_spans(landings: list) -> list[tuple[float, float]]:
    """SOLVER 18.3: from each ``cross`` landing until the dancer's next landing, the feet touch
    by design (the cruzada) and test 7c does not look."""
    ordered = sorted(landings, key=lambda r: r.land)
    spans = []
    for i, r in enumerate(ordered):
        if r.action == "cross":
            # Pivots and holds on the crossed feet (an unwind) keep them crossed: until a foot
            # next steps.
            later = [x for x in ordered[i + 1 :] if x.action not in STAY_CROSSED]
            spans.append((r.land, later[0].land if later else math.inf))
    return spans


STAY_CROSSED = ("pivot", "hold")


def own_shoes(
    d: DancerPoses, role: str, motion: Motion, u: np.ndarray, landings: list
) -> list[tuple[float, int, str]]:
    """SOLVER 18.3, test 7c: the overlaps of a dancer's own two shoes in plan while both balls
    are within ``own_shoe_low`` of the floor, outside the crossed spans. One entry per run of
    samples deeper than ``own_shoe_overlap``, deepest first: (overlap in m, its deepest sample,
    the step it happened in). The deepest overlap overall comes first even when it is within
    the limit, so the list is empty only when the shoes never overlap."""
    gap = _own_shoe_gaps(d, role, motion, motion.checks.own_shoe_low)
    for t0, t1 in crossed_spans(landings):
        gap = np.where((u >= t0) & (u < t1), np.inf, gap)
    if not gap.size or not np.isfinite(gap).any() or gap.min() >= 0.0:
        return []

    def entry(k: int) -> tuple[float, int, str]:
        step = max((r for r in landings if r.land <= u[k]), key=lambda r: r.land, default=None)
        text = f"step {step.index + 1} ({step.action})" if step is not None else "the start"
        return -float(gap[k]), k, text

    deep = -gap > motion.checks.own_shoe_overlap
    runs, k = [], 0
    while k < len(gap):
        if deep[k]:
            end = k
            while end + 1 < len(gap) and deep[end + 1]:
                end += 1
            runs.append(entry(k + int(np.argmin(gap[k : end + 1]))))
            k = end + 1
        else:
            k += 1
    if not runs:
        runs.append(entry(int(np.argmin(gap))))
    return sorted(runs, key=lambda r: -r[0])


def shoulder_reach(lead: DancerPoses, foll: DancerPoses) -> np.ndarray:
    """SOLVER 18.7: per sample, her left shoulder joint to his right one (m). A metric since
    SOLVER 20.11; test 16 measures to where the hands may lie (``hand_places``)."""
    return np.linalg.norm(foll.shoulder["left"] - lead.shoulder["right"], axis=1)


# SOLVER 20.11, test 16: the characters' upper arms (measured on the rig, 2026-12-14), as
# shares of arm_length so that both sets of sizes have them, and their backs behind the upper
# spine, m, as the bake's Dancer.back_depth finds them.
UPPER_ARM = {"leader": 0.492, "follower": 0.520}
BACK_DEPTH = {"leader": 0.069, "follower": 0.074}
# The bake's reach (bake.py, the same names; ruled in 20.11, item 2 (a)): shoulder joint to
# wrist at most REACH of the arm plus PROTRACT, the wrist HAND_DEPTH off the back it lies on.
REACH = 0.97
PROTRACT = 0.06
HAND_DEPTH = 0.02
# The bake's places for the resting hands (bake.py, the same names): his hand on her back above
# her upper spine and to her left, the back end of his track short of her far shoulder, his
# elbow past her flank (her ribcage's half width a share of her shoulder joints' width).
LEAD_HAND_UP = 0.16
LEAD_HAND_LEFT = 0.12
GIVE_SHORT_OF_SHOULDER = 0.08
LEAD_ELBOW_OUT = 0.07
HALF_WIDTH = 0.4


def _frame(origin: np.ndarray, yaw: np.ndarray, x: float, y: float, z) -> np.ndarray:
    c, s = np.cos(yaw), np.sin(yaw)
    return np.column_stack([origin[:, 0] + c * x - s * y, origin[:, 1] + s * x + c * y, z])


def _leaned(d: DancerPoses, p: np.ndarray) -> np.ndarray:
    """A point of the upper body (n, 3) carried along the floor by the incline above the hips,
    as the bake's spine carries it (the shoulders in the poses are upright)."""
    tilt = d.tilt()
    angle = np.hypot(tilt[:, 0], tilt[:, 1])
    unit = tilt / np.maximum(angle, 1e-12)[:, None]
    carry = (p[:, 2] - d.pelvis[:, 2]) * np.sin(angle)
    return p + np.column_stack([unit * carry[:, None], np.zeros(len(p))])


def _to_polyline(p: np.ndarray, points: list[np.ndarray]) -> np.ndarray:
    """Per sample, the distance from ``p`` to the polyline through ``points`` (all (n, 3))."""
    out = np.full(len(p), np.inf)
    for a, b in zip(points, points[1:], strict=False):
        ab = b - a
        t = np.sum((p - a) * ab, axis=1) / np.maximum(np.sum(ab * ab, axis=1), 1e-12)
        near = a + ab * np.clip(t, 0.0, 1.0)[:, None]
        out = np.minimum(out, np.linalg.norm(p - near, axis=1))
    return out


def hand_places(
    lead: DancerPoses, foll: DancerPoses, lb, fb, motion: Motion
) -> tuple[np.ndarray, float, np.ndarray, float]:
    """SOLVER 20.11, test 16: per sample, her left shoulder joint to the nearest place her hand
    may lie on him (from behind his right shoulder, as embrace.her_left puts it, over the
    shoulder and down the outside of his upper arm to give_far_above_elbow above his elbow, his
    upper arm aimed past her flank as the bake aims it), and his right shoulder joint to the
    nearest place his hand may lie on her back (from her far shoulder blade, short of her far
    shoulder, through where his hand rests, to her near side), to where the wrist lies there;
    each with its limit, the bake's reach (REACH of the arm and PROTRACT). Returns (hers, her
    limit, his, his limit). The bake lays the hands on the same places (HAND_OFF, FINGER_OFF).
    """
    his_spine, her_spine = lead.spine(), foll.spine()
    shoulder = _leaned(lead, lead.shoulder["right"])
    her_shoulder = _leaned(foll, foll.shoulder["left"])
    hl = motion.embrace.her_left
    behind = _frame(
        his_spine,
        lead.chest_yaw,
        -(BACK_DEPTH["leader"] + HAND_DEPTH),
        -hl.right,
        shoulder[:, 2] - hl.below,
    )
    flank = HALF_WIDTH * fb.shoulder_width
    elbow = _frame(her_spine, foll.chest_yaw, 0.0, flank + LEAD_ELBOW_OUT, her_spine[:, 2])
    axis = elbow - shoulder
    axis = axis / np.maximum(np.linalg.norm(axis, axis=1), 1e-9)[:, None]
    down = UPPER_ARM["leader"] * lb.arm_length - motion.embrace.give_far_above_elbow
    hers = _to_polyline(her_shoulder, [behind, shoulder, shoulder + axis * down])
    z = her_spine[:, 2] + LEAD_HAND_UP
    back = -(BACK_DEPTH["follower"] + HAND_DEPTH)
    far = _frame(
        her_spine, foll.chest_yaw, back, -(fb.shoulder_width / 2 - GIVE_SHORT_OF_SHOULDER), z
    )
    home = _frame(her_spine, foll.chest_yaw, back, LEAD_HAND_LEFT, z)
    near = _frame(her_spine, foll.chest_yaw, 0.0, flank, z)
    his = _to_polyline(shoulder, [far, home, near])
    return hers, REACH * fb.arm_length + PROTRACT, his, REACH * lb.arm_length + PROTRACT


def pelvis_gap(lead: DancerPoses, foll: DancerPoses) -> np.ndarray:
    return np.linalg.norm(lead.pelvis[:, :2] - foll.pelvis[:, :2], axis=1)


def her_circle(couple: Couple, poses: Poses) -> dict[str, float]:
    """SOLVER 20.11, item 5: how far she travels round him while he turns in place. Her steps
    of the turn are her weight steps on his pivots in place and the one after the last (he
    steps out on it); at each, as her foot is down, that foot from his pelvis and her two feet
    apart, each in the mean, m; and her pelvis's path from her landing before the first to the
    last, m. Empty without a turn in place."""
    runs = set(couple.leader.runs)
    landings = [r for r in couple.follower.landings if r.transfers and r.foot is not None]
    on = [n for n, r in enumerate(landings) if r.index in runs]
    if not on:
        return {}
    first, last = on[0], min(on[-1] + 1, len(landings) - 1)
    lead, foll = poses.leader, poses.follower
    out, apart = [], []
    for rec in landings[first : last + 1]:
        k = poses.index(rec.foot_down)
        out.append(np.linalg.norm(foll.ball[rec.foot][k, :2] - lead.pelvis[k, :2]))
        apart.append(np.linalg.norm(foll.ball["LF"][k, :2] - foll.ball["RF"][k, :2]))
    a = landings[max(first - 1, 0)].foot_down
    seg = (poses.u >= a) & (poses.u <= landings[last].foot_down)
    path = np.linalg.norm(np.diff(foll.pelvis[seg, :2], axis=0), axis=1).sum()
    return {
        "circle_steps": float(len(out)),
        "circle_from_him": float(np.mean(out)),
        "circle_apart": float(np.mean(apart)),
        "circle_path": float(path),
    }


def chest_front_gap(lead: DancerPoses, foll: DancerPoses, lb, fb) -> np.ndarray:
    """Between the two chest fronts, along the floor: the pelvis gap less what each lean
    carries the upper spine forward, less both chest depths (SOLVER 8, test 5b)."""
    forward = lb.torso * np.sin(lead.lean) + fb.torso * np.sin(foll.lean)
    return pelvis_gap(lead, foll) - forward - chest_front(lb) - chest_front(fb)


# 15c: her chest has gone first when it is this near facing him (degrees) as her standing
# foot starts to turn: it has nothing left to turn (SOLVER 20.10, item 3).
CHEST_THERE = 2.0


def torso_hips_leg(
    couple: Couple, poses: Poses, motion: Motion, metrics: dict
) -> list[tuple[str, str]]:
    """SOLVER 18.5, test 15, on the follower: (kind, text) for each problem found.

    15a the waist: her chest within chest.limit of her hips (heading with the release),
    within limit + stretch in the spans before and through her large pivots and over limit
    there for at most 0.3 of the step's window. 15b her chest is not led away from him in a
    span: never further off him than the plain rule (hips +- limit) at the same
    moment. 15c where her chest starts a span over 10 degrees off him, it turns at least 10
    degrees before her standing foot does, and by a tenth of the foot's turn has made 80% of
    what it makes by the pivot's middle; or it faces him within CHEST_THERE as the foot
    starts to turn, when he has come to meet it and it has nothing left to turn (SOLVER
    20.10, item 3). 15d a metric: her free ball's share of its path when
    her hips are half way round."""
    c = motion.chest
    lead, foll = poses.leader, poses.follower
    u = np.asarray(poses.u)
    own, his = foll.pelvis[:, :2], lead.pelvis[:, :2]
    hips = foll.heading + hip_release(foll.heading, own, his, motion.hips)
    twist = np.arctan2(np.sin(foll.chest_yaw - hips), np.cos(foll.chest_yaw - hips))
    aim = np.arctan2(his[:, 1] - own[:, 1], his[:, 0] - own[:, 0])
    off = np.abs(np.arctan2(np.sin(aim - foll.chest_yaw), np.cos(aim - foll.chest_yaw)))
    # The plain rule (no look-ahead, no stretch): nearest him within hips +- limit.
    to_him = np.arctan2(np.sin(aim - hips), np.cos(aim - hips))
    plain = np.clip(np.abs(to_him) - math.radians(c.limit), 0.0, None)
    limit, stretch = math.radians(c.limit), math.radians(c.stretch)
    spans = chest_spans(couple, motion)
    inside = np.zeros(len(u), dtype=bool)
    for start, end, _ in spans:
        inside |= (u >= start) & (u <= end)
    out: list[tuple[str, str]] = []
    tol = 1e-6
    k = int(np.argmax(np.where(inside, 0.0, np.abs(twist))))
    metrics["twist_max_follower"] = float(np.degrees(np.abs(twist).max()))
    if not inside[k] and abs(twist[k]) > limit + tol:
        out.append(
            (
                "fail",
                f"15a waist: her twist {math.degrees(abs(twist[k])):.0f} degrees "
                f"at count {u[k]:.2f} (limit {c.limit:.0f})",
            )
        )
    spc = motion.samples_per_count
    legs, firsts = [], []
    for (start, end, ahead), rec in zip(spans, _span_landings(couple, motion), strict=True):
        span = (u >= start) & (u <= end)
        idx = np.flatnonzero(span)
        if not len(idx):
            continue
        a = idx[0]
        if np.abs(twist[span]).max() > limit + stretch + tol:
            out.append(
                (
                    "fail",
                    f"15a waist: her twist over {c.limit + c.stretch:.0f} degrees "
                    f"before the pivot at count {rec.pivot[0]:.2f}",
                )
            )
        window = ahead / c.ahead
        over = float((np.abs(twist[span]) > limit + tol).sum()) / spc
        if over > 0.3 * window + 1.0 / spc:
            out.append(
                (
                    "fail",
                    f"15a waist: her twist over the limit for {over:.2f} counts "
                    f"before the pivot at count {rec.pivot[0]:.2f} (at most "
                    f"{0.3 * window:.2f})",
                )
            )
        # 15b: never further off him than the plain rule would leave her at the same moment.
        over_plain = off[span] - plain[span]
        if over_plain.max() > math.radians(0.1):
            j = idx[int(np.argmax(over_plain))]
            out.append(
                (
                    "fail",
                    f"15b her chest led away from him: {math.degrees(off[j]):.1f} degrees off "
                    f"at count {u[j]:.2f}, the plain rule {math.degrees(plain[j]):.1f}",
                )
            )
        # 15c, chest first.
        p0, p1 = poses.index(rec.pivot[0]), poses.index(rec.pivot[1])
        stand = foll.foot_yaw[other(rec.foot)] if rec.foot else None
        if stand is not None and off[a] > math.radians(10.0) and p1 > p0:
            turn = stand[p0 : p1 + 1] - stand[p0]
            whole = turn[-1] if abs(turn[-1]) > 1e-9 else 1.0
            tenth = p0 + int(np.argmax(turn / whole >= 0.1))
            mid = (p0 + p1) // 2
            moved = np.abs(
                np.arctan2(
                    np.sin(foll.chest_yaw - foll.chest_yaw[a]),
                    np.cos(foll.chest_yaw - foll.chest_yaw[a]),
                )
            )
            share = moved[tenth] / moved[mid] if moved[mid] > 1e-9 else 1.0
            firsts.append(float(share))
            there = off[p0] <= math.radians(CHEST_THERE)
            if not there and (math.degrees(moved[p0]) < 10.0 or share < 0.8):
                out.append(
                    (
                        "fail",
                        f"15c chest first: before the pivot at count "
                        f"{rec.pivot[0]:.2f} her chest turns {math.degrees(moved[p0]):.0f} "
                        f"degrees (at least 10, or to within {CHEST_THERE:.0f} of him: it is "
                        f"{math.degrees(off[p0]):.1f} off) and by a tenth of the foot's turn "
                        f"{share * 100:.0f}% of its turn to mid-pivot (at least 80%)",
                    )
                )
        # 15d, the leg last: a metric.
        if rec.foot:
            h = hips[p0 : p1 + 1] - hips[p0]
            hw = h[-1] if abs(h[-1]) > 1e-9 else 1.0
            half = p0 + int(np.argmax(h / hw >= 0.5))
            w0 = poses.index(rec.land - window)
            path = foll.ball[rec.foot][w0 : poses.index(rec.land) + 1, :2]
            seg = np.linalg.norm(np.diff(path, axis=0), axis=1)
            if seg.sum() > 0.03 and half > w0:
                legs.append(float(seg[: half - w0].sum() / seg.sum()))
    metrics["leg_at_half_hips_follower"] = max(legs, default=0.0)
    metrics["chest_first_follower"] = min(firsts, default=1.0)
    return out


def flow_measure(
    u: np.ndarray,
    d: DancerPoses,
    runs: list[tuple[float, float]],
    still_speed: float,
    spc: int,
    still_runs: list[tuple[float, float]] | None = None,
) -> tuple[float, float, float, float]:
    """SOLVER 18.9, test 17, for one dancer: (fastest turn of the pelvis in degrees a count
    over the ``runs`` of flow pivots, its count; longest time in counts at a stretch with the
    pelvis slower than ``still_speed`` m a count over ``still_runs`` (default the runs), the
    count it starts). A stop ends where a stretch of ``still_runs`` does."""

    def samples(t0: float, t1: float) -> np.ndarray:
        return np.flatnonzero((u[:-1] >= t0 - 1e-9) & (u[1:] <= t1 + 1e-9))

    yaw = np.degrees(np.unwrap(d.pelvis_yaw))
    turn = np.abs(np.diff(yaw)) * spc
    speed = np.linalg.norm(np.diff(d.pelvis[:, :2], axis=0), axis=1) * spc
    fastest, fast_at, longest, still_at = 0.0, math.nan, 0.0, math.nan
    for t0, t1 in runs:
        idx = samples(t0, t1)
        if not len(idx):
            continue
        k = idx[int(np.argmax(turn[idx]))]
        if turn[k] > fastest:
            fastest, fast_at = float(turn[k]), float(u[k])
    for t0, t1 in runs if still_runs is None else still_runs:
        run = 0
        for k in samples(t0, t1):
            run = run + 1 if speed[k] < still_speed else 0
            if run / spc > longest:
                longest, still_at = run / spc, float(u[k - run + 1])
    return fastest, fast_at, longest, still_at


def travelling(couple: Couple, poses: Poses, role: str, apart: float) -> set[int]:
    """SOLVER 18.9, test 17: the steps on which ``role``'s landing travels: it takes weight
    and, at its landing, the dancer's two balls are ``apart`` m or more apart in plan."""
    d = poses.dancer(role)  # type: ignore[arg-type]
    out = set()
    for rec in couple.dancer(role).landings:  # type: ignore[arg-type]
        k = poses.index(rec.foot_down)
        if not rec.transfers or not 0 <= k < len(poses.u):  # the rest's last, past the clip
            continue
        if np.linalg.norm(d.ball["LF"][k, :2] - d.ball["RF"][k, :2]) >= apart - 1e-9:
            out.add(rec.index)
    return out


def flow(couple: Couple, poses: Poses, motion: Motion, metrics: dict) -> list[str]:
    """SOLVER 18.9, test 17: from the first landing to the last of each run of steps solved as
    flow pivots neither pelvis turns faster than checks.flow_turn degrees a count; and inside
    the windows of run steps between two travelling landings of a dancer (``travelling``),
    that dancer's pelvis is not slower than checks.flow_still_speed for more than
    checks.flow_still counts at a time. A dancer who was not travelling has not stopped.
    Returns the problems found; the numbers go into ``metrics``."""
    c = motion.checks
    flows = couple.leader.flows | couple.follower.flows
    windows = flow_windows(couple.steps, couple.first_window, flows)
    runs = join_windows(windows)
    if not runs:
        return []
    u = np.asarray(poses.u)
    out = []
    turn, still = 0.0, 0.0
    for role in ("leader", "follower"):
        moving = travelling(couple, poses, role, c.flow_travel)
        counted = [w for w in windows if w[0] in moving and w[0] - 1 in moving]
        fastest, fast_at, longest, still_at = flow_measure(
            u,
            poses.dancer(role),
            runs,
            c.flow_still_speed,
            poses.samples_per_count,  # type: ignore[arg-type]
            join_windows(counted),
        )
        metrics[f"{role}.flow_still_counted"] = float(len(counted))
        metrics[f"{role}.flow_turn"], metrics[f"{role}.flow_still"] = fastest, longest
        turn, still = max(turn, fastest), max(still, longest)
        if fastest > c.flow_turn:
            out.append(
                f"17 flow: the {role}'s hips turn {fastest:.0f} degrees a count at count "
                f"{fast_at:.2f} (limit {c.flow_turn:.0f})"
            )
        if longest > c.flow_still + 1e-9:
            out.append(
                f"17 flow: the {role}'s pelvis is still for {longest:.2f} counts from count "
                f"{still_at:.2f} (limit {c.flow_still:.2f})"
            )
    metrics["flow_turn_max"], metrics["flow_still_max"] = turn, still
    return out


def weight_windows(couple: Couple, role: str) -> list[tuple[int, float, float]]:
    """SOLVER 19.3, 4: (step, the landing before, its landing) of each step on which ``role``
    takes weight right after a step on which it took weight, both of one figure (one
    repetition, not the rest or padding)."""
    took = {
        r.index
        for r in couple.dancer(role).landings  # type: ignore[arg-type]
        if r.transfers
    }
    steps = couple.steps
    out = []
    for i in sorted(took):
        if i - 1 not in took:
            continue
        here, before = steps[i], steps[i - 1]
        if here.figure is None or (here.figure, here.rep) != (before.figure, before.rep):
            continue
        if here.kind in ("rest", "padding") or before.kind in ("rest", "padding"):
            continue
        out.append((i, before.land, here.land))
    return out


def step_flow(couple: Couple, poses: Poses, motion: Motion, metrics: dict) -> list[str]:
    """SOLVER 19.3, 4: test 17's stillness over every weight step after a weight step of the
    same figure: that dancer's pelvis is not slower than checks.flow_still_speed for more than
    checks.step_still counts at a time. Returns the problems; the numbers go into ``metrics``."""
    c = motion.checks
    u = np.asarray(poses.u)
    out = []
    longest_all = 0.0
    for role in ("leader", "follower"):
        windows = join_windows(weight_windows(couple, role))
        _, _, longest, at = flow_measure(
            u,
            poses.dancer(role),  # type: ignore[arg-type]
            [],
            c.flow_still_speed,
            poses.samples_per_count,
            windows,
        )
        metrics[f"{role}.step_still"] = longest
        longest_all = max(longest_all, longest)
        if longest > c.step_still + 1e-9:
            out.append(
                f"17 steps: the {role}'s pelvis is still for {longest:.2f} counts from count "
                f"{at:.2f} between two weight steps (limit {c.step_still:.2f})"
            )
    metrics["step_still_max"] = longest_all
    return out


def _span_landings(couple: Couple, motion: Motion) -> list:
    """Her landings whose pivots make chest_spans, in the same order."""
    out = []
    for rec in couple.follower.landings:
        step = couple.steps[rec.index].step.follower
        if rec.pivot is None or step is None or step.pivot is None:
            continue
        if abs(step.pivot.degrees) >= motion.chest.lead_from and motion.chest.ahead != 0.0:
            out.append(rec)
    return out


def check(couple: Couple, poses: Poses, motion: Motion) -> Report:
    c = motion.checks
    report = Report(couple.name)
    fail, warn, metrics = report.failures, report.warnings, report.metrics
    notes = report.notes
    dt = c.count_seconds / poses.samples_per_count

    def at(u: float) -> str:
        return f"count {u:.2f}"

    for role in ("leader", "follower"):
        dancer = couple.dancer(role)  # type: ignore[arg-type]
        d = poses.dancer(role)  # type: ignore[arg-type]
        body = dancer.body

        # 1. Landing: at L the moving ball is on its target.
        for rec in dancer.landings:
            if rec.target is None or rec.replace or rec.foot is None:
                continue
            k = poses.index(rec.foot_down)  # a late close lands after its count (19.3, 2)
            ball = d.ball[rec.foot][k]
            off = math.hypot(ball[0] - rec.target[0], ball[1] - rec.target[1])
            if off > c.landing or abs(ball[2]) > c.landing:
                fail.append(
                    f"1 landing: {role} {rec.foot} {off * 1000:.1f} mm off at {at(rec.foot_down)}"
                )

        # 2. No sliding while in contact; yaw fixed outside pivots.
        pivots = _pivot_samples(couple, poses, role)
        for foot in FEET:
            both = d.contact[foot][:-1] & d.contact[foot][1:]
            moved = np.linalg.norm(np.diff(d.ball[foot], axis=0), axis=1)
            bad = np.nonzero(both & (moved > c.sliding))[0]
            if len(bad):
                k = int(bad[0])
                fail.append(
                    f"2 sliding: {role} {foot} moves {moved[k] * 1000:.1f} mm while planted "
                    f"at {at(poses.u[k])}"
                )
            turned = np.abs(np.diff(d.foot_yaw[foot]))
            bad = np.nonzero(both & ~pivots[foot] & (turned > 1e-6))[0]
            if len(bad):
                k = int(bad[0])
                fail.append(f"2 sliding: {role} {foot} turns while planted at {at(poses.u[k])}")

        # A metric (AUDIT, second round, S2): how high the free foot's toe is while the other
        # foot pivots alone. The lessons keep it touching the floor; the class has not said.
        toe = {f: d.ball[f][:, 2] + c.shoe_toe * np.sin(np.minimum(d.pitch[f], 0.0)) for f in FEET}
        lifted = [
            toe[other(f)][1:][pivots[f] & ~pivots[other(f)]]
            for f in FEET  # type: ignore[arg-type]
        ]
        lifted = [x for x in lifted if x.size]
        if lifted:
            metrics[f"{role}.pivot_free_toe_max"] = float(max(x.max() for x in lifted))

        # 3. Reach: hip to ankle never longer than the leg.
        for foot in FEET:
            length = np.linalg.norm(d.hip[foot] - d.ankle[foot], axis=1)
            k = int(np.argmax(length))
            metrics[f"{role}.leg_ratio"] = max(
                metrics.get(f"{role}.leg_ratio", 0.0), float(length[k] / body.leg)
            )
            if length[k] > body.leg + 1e-9:
                fail.append(
                    f"3 reach: {role} {foot} leg stretched to {length[k]:.3f} m "
                    f"(leg {body.leg:.3f}) at {at(poses.u[k])}"
                )

        # 4. Weight: shortly after a landing the pelvis is over the new support point, where
        # that point is then (a pivot may already be turning the foot).
        for rec in dancer.landings:
            if not rec.transfers or rec.foot is None or rec.arrive is None:
                continue
            u = rec.arrive
            k = poses.index(u)
            if k >= len(poses.u):
                continue
            sx, sy = dancer.support(rec.foot, float(poses.u[k]))
            off = math.hypot(d.pelvis[k, 0] - sx, d.pelvis[k, 1] - sy)
            if off > c.weight:
                fail.append(f"4 weight: {role} pelvis {off * 100:.1f} cm from support at {at(u)}")

        # 6. Smoothness.
        body_step = np.linalg.norm(np.diff(d.pelvis, axis=0), axis=1)
        speed = float(body_step.max() / dt)
        metrics[f"{role}.pelvis_speed"] = speed
        if speed > c.max_body_speed:
            k = int(np.argmax(body_step))
            fail.append(
                f"6 smoothness: {role} pelvis at {speed:.2f} m/s (limit {c.max_body_speed}) "
                f"at {at(poses.u[k])}"
            )
        foot_speed = 0.0
        for foot in FEET:
            step = np.linalg.norm(np.diff(d.ball[foot], axis=0), axis=1)
            v = float(step.max() / dt)
            if v > foot_speed:
                foot_speed = v
                k_foot = (foot, int(np.argmax(step)))
        metrics[f"{role}.foot_speed"] = foot_speed
        if foot_speed > c.max_foot_speed:
            foot, k = k_foot
            fail.append(
                f"6 smoothness: {role} {foot} at {foot_speed:.2f} m/s "
                f"(limit {c.max_foot_speed}) at {at(poses.u[k])}"
            )

        # 11. Hip drop: below standing height, apart from an explicit lower. The leader
        # walking straight (walk_in) has the tighter limit.
        drop = (d.stand - d.lower) - d.pelvis[:, 2]
        k = int(np.argmax(drop))
        metrics[f"{role}.hip_drop"] = float(drop[k])
        limit = c.max_hip_drop
        if role == "leader" and couple.name in WALK_FIGURES:
            limit = c.max_hip_drop_walk
        if drop[k] > limit:
            fail.append(
                f"11 hip drop: {role} hips {drop[k] * 100:.1f} cm low "
                f"(limit {limit * 100:.0f}) at {at(poses.u[k])}"
            )
        for side, err in d.frame_error.items():
            metrics[f"{role}.{side}_hand_short"] = float(err.max())

    # 5. Embrace: pelvis to pelvis, the wider band while an `open` is in force (SOLVER 20.11).
    lead, foll = poses.leader, poses.follower
    gap = pelvis_gap(lead, foll)
    metrics["pelvis_distance_min"] = float(gap.min())
    metrics["pelvis_distance_max"] = float(gap.max())
    e = c.embrace
    out = open_in_force(couple, poses.u) + hips_out_in_force(couple, poses.u)
    top = np.where(out > 0.0, e.max_open, e.max)
    miss = np.maximum(e.min - gap, gap - top)
    if miss.max() > 0.0:
        k = int(np.argmax(miss))
        band = "open" if top[k] > e.max else "closed"
        fail.append(
            f"5 embrace: pelvises {gap[k]:.2f} m apart at {at(poses.u[k])} "
            f"({band}: {e.min:.2f} to {top[k]:.2f})"
        )
    worst = 0.0
    for d, p in ((lead, foll), (foll, lead)):
        aim = np.arctan2(p.pelvis[:, 1] - d.pelvis[:, 1], p.pelvis[:, 0] - d.pelvis[:, 0])
        off = np.array([abs(wrap(a - y)) for a, y in zip(aim, d.chest_yaw, strict=True)])
        worst = max(worst, float(np.degrees(off.max())))
    metrics["facing_error_deg"] = worst
    if worst > e.facing:
        fail.append(f"5 embrace: a chest turns {worst:.0f} deg away from the partner")

    # 5b. In line and facing, the chest fronts touch: neither apart nor through each other.
    lb, fb = motion.rig.body("leader"), motion.rig.body("follower")
    chest_gap = chest_front_gap(lead, foll, lb, fb)
    for d, role in ((lead, "leader"), (foll, "follower")):
        metrics[f"{role}.lean_deg"] = float(np.degrees(d.lean.max()))
        # 20.13 item 26: what stopped the closed lean, max_lean (1) or the chests meeting (0).
        closed = d.lean - (d.lean_out if d.lean_out is not None else 0.0)
        metrics[f"{role}.lean_by_max"] = float(
            np.degrees(closed.max()) >= motion.chest.max_lean - 0.01
        )
    opened = embrace_open(facing_errors(lead, foll))
    in_line = (opened >= 1.0 - 1e-9) & (pelvis_gap(lead, foll) < motion.couple.distance + 0.03)
    # Not while the leader has the embrace opened or it is opening or closing (SOLVER 14).
    in_line &= embrace_shut(couple, poses.u) >= 1.0 - 1e-9
    e5 = motion.checks.chest_gap
    # Her foot turned on a still ball brings her pelvis support_back (1 - cos a) nearer to him,
    # plus SETTLING while her weight settles (SOLVER 8, 5b). Before a turn in place, from the
    # weight shift onto its landing, ``a`` is the turn still to come (at least the one she lands
    # with); out of a small pivot on her standing foot until she lands on the other, it is the
    # turn made so far.
    lower = np.full(len(poses.u), e5[0])
    intervals: list[tuple[str, np.ndarray]] = []
    back = motion.weight.support_back

    def allow(t0: float, t1: float, angle, label: str) -> None:
        ks = np.flatnonzero((poses.u >= t0) & (poses.u <= t1))
        for k in ks:
            a = angle(float(poses.u[k]))
            limit = e5[0] - back * (1.0 - math.cos(a)) - SETTLING
            lower[k] = min(lower[k], limit)
        mask = np.zeros(len(poses.u), dtype=bool)
        mask[ks] = True
        intervals.append((label, mask))

    for t0, land, t1, foot in turns_in_place(couple):
        end_yaw = couple.follower.foot(foot, t1).yaw

        def still_to_turn(u: float, foot=foot, land=land, end_yaw=end_yaw) -> float:
            return abs(wrap(end_yaw - couple.follower.foot(foot, max(u, land)).yaw))

        allow(t0, t1, still_to_turn, "before a turn in place")
    for t0, t1, foot in pivots_out(couple):
        start_yaw = couple.follower.foot(foot, t0).yaw

        def turned(u: float, foot=foot, start_yaw=start_yaw) -> float:
            return abs(wrap(couple.follower.foot(foot, u).yaw - start_yaw))

        allow(t0, t1, turned, "out of a small pivot")
    if in_line.any():
        g = chest_gap[in_line]
        metrics["chest_gap_min"], metrics["chest_gap_max"] = float(g.min()), float(g.max())
        # 20.13 item 26: apart over e5[1] only where the lean was in full and below max_lean
        # (standing there is no lean, and a lean at max_lean leaves the slim bodies apart).
        walk = walk_factor(
            [lead.pelvis, foll.pelvis], [lead.chest_yaw, foll.chest_yaw], motion.samples_per_count
        )
        top = math.radians(motion.chest.max_lean) - 1e-6
        closes = (walk >= 1.0 - 1e-9) & (lead.lean < top) & (foll.lean < top)
        miss = np.maximum(lower[in_line] - g, np.where(closes[in_line], g - e5[1], -np.inf))
        if miss.max() > 0.0:
            k = int(np.flatnonzero(in_line)[np.argmax(miss)])
            fail.append(
                f"5b embrace: chest fronts {chest_gap[k] * 100:.1f} cm apart at {at(poses.u[k])}"
            )
        for label, mask in intervals:
            if not (in_line & mask).any():
                continue
            k = int(np.flatnonzero(in_line & mask)[np.argmin(chest_gap[in_line & mask])])
            notes.append(
                f"5b {label}: chest fronts {chest_gap[k] * 100:.1f} cm apart at "
                f"{at(poses.u[k])} (allowed {lower[k] * 100:.1f})"
            )

    # 7. Clearance: no ball near a planted foot of the partner (warning).
    closest = math.inf
    where = ""
    for d, p, role in ((lead, foll, "leader"), (foll, lead, "follower")):
        for foot in FEET:
            for pf in FEET:
                gaps = np.linalg.norm(d.ball[foot][:, :2] - p.ball[pf][:, :2], axis=1)
                gaps = np.where(p.contact[pf], gaps, np.inf)
                k = int(np.argmin(gaps))
                if gaps[k] < closest:
                    closest = float(gaps[k])
                    where = f"{role} {foot} near the partner's {pf} at {at(poses.u[k])}"
    metrics["clearance_min"] = closest
    if closest < c.clearance:
        warn.append(f"7 clearance: {closest * 100:.1f} cm, {where}")

    # 7b. Shoes: no shoe overlaps a partner's shoe while both are near the floor (a failure since
    # the salida's side step was fixed). Test 7 looks at the balls only; a shoe reaches 20 cm
    # behind its ball.
    gap, where = _shoe_gap(lead, foll, motion)
    metrics["shoe_gap_min"] = gap
    # A dancer's own shoes: a metric, not a test (crossed feet nearly touch by design).
    for d, role in ((lead, "leader"), (foll, "follower")):
        metrics[f"own_shoe_gap_min_{role}"] = _own_shoe_gap(d, role, motion)
    if gap < c.shoe_gap:
        k, text = where
        fail.append(f"7b shoes: {-gap * 100:.1f} cm overlap, {text} at {at(poses.u[k])}")
    # 7c. A dancer's own two shoes (SOLVER 18.3): a warning over own_shoe_overlap, a failure
    # over own_shoe_fail (SOLVER 20.12, item 1), or over the first with own_shoe_fails.
    u = np.asarray(poses.u)
    for d, role in ((lead, "leader"), (foll, "follower")):
        landings = couple.dancer(role).landings  # type: ignore[arg-type]
        runs = own_shoes(d, role, motion, u, landings)
        metrics[f"own_shoe_overlap_{role}"] = runs[0][0] if runs else 0.0
        for depth, k, step in runs:
            if depth > c.own_shoe_overlap:
                deep = depth > c.own_shoe_fail
                limit = c.own_shoe_fail if deep else c.own_shoe_overlap
                (fail if c.own_shoe_fails or deep else warn).append(
                    f"7c own shoes: the {role}'s shoes {depth * 100:.1f} cm into each other "
                    f"at {at(poses.u[k])}, {step} (limit {limit * 100:.1f})"
                )

    # 15. Torso, hips, leg (SOLVER 18.5): her chest goes first in her large pivots.
    for kind, text in torso_hips_leg(couple, poses, motion, metrics):
        (fail if kind == "fail" else warn).append(text)

    # 16. Reach (SOLVER 18.7, specified again in 20.11): each resting arm reaches the nearest
    # place its hand may lie on the partner. Shoulder to shoulder is a metric.
    reach = shoulder_reach(lead, foll)
    k = int(np.argmax(reach))
    metrics["reach_max"], metrics["reach_at"] = float(reach[k]), float(u[k])
    bodies = couple.leader.body, couple.follower.body
    hers, her_limit, his, his_limit = hand_places(lead, foll, *bodies, motion)
    for who, dist, limit, text in (
        ("her", hers, her_limit, "her left shoulder to the nearest place her hand may lie on him"),
        ("his", his, his_limit, "his right shoulder to the nearest place his hand may lie on her"),
    ):
        k = int(np.argmax(dist))
        metrics[f"reach_{who}_max"], metrics[f"reach_{who}_at"] = float(dist[k]), float(u[k])
        metrics[f"reach_{who}_limit"] = limit
        if dist[k] > limit + 1e-9:
            fail.append(
                f"16 reach: {text} {dist[k] * 100:.1f} cm at {at(poses.u[k])} (the bake's "
                f"reach: {limit * 100:.1f})"
            )
    metrics.update(her_circle(couple, poses))

    # 17. Flow (SOLVER 18.9): nobody travelling stops and no hips whip through a run of flow
    # pivots; a failure with checks.flow_fails (on since 2026-12-11), a note without.
    for text in flow(couple, poses, motion, metrics):
        (fail if c.flow_fails else notes).append(text)
    # ... and over every weight step after a weight step (SOLVER 19.3, 4): a note until
    # checks.step_still_fails.
    for text in step_flow(couple, poses, motion, metrics):
        (fail if c.step_still_fails else notes).append(text)

    # 13. Follower corrections stay small (the C1 limit; every library figure is C1 today).
    corrections = [r.correction for r in couple.follower.landings if r.correction is not None]
    metrics["correction_max"] = max(corrections, default=0.0)
    if metrics["correction_max"] > c.max_c1_correction:
        fail.append(
            f"13 corrections: the follower is moved {metrics['correction_max'] * 100:.1f} cm "
            f"to meet the leader (limit {c.max_c1_correction * 100:.0f})"
        )
    # 12. Loop: the last pose is the first, carried by the loop transform (see pose._loop).
    metrics["loop_error"] = poses.loop["error"]
    if poses.loop["error"] > c.loop:
        fail.append(
            f"12 loop: the clip ends {poses.loop['error'] * 100:.1f} cm from its starting pose"
        )
    for p in poses.problems:
        (fail if p.level == "error" else warn).append(f"{p.where}: {p.message}")
    return report
