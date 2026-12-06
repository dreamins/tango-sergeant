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
from .pose import FEET, Poses
from .solve import Couple

WALK_FIGURES = {"walk_in"}  # SOLVER 8.11: the leader walking straight keeps his hips level


@dataclass
class Report:
    name: str
    failures: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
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
        a, b = poses.index(rec.pivot[0]), poses.index(rec.pivot[1])
        flags[foot][max(a - 1, 0) : b + 1] = True
    return flags  # type: ignore[return-value]


def check(couple: Couple, poses: Poses, motion: Motion) -> Report:
    c = motion.checks
    report = Report(couple.name)
    fail, warn, metrics = report.failures, report.warnings, report.metrics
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
            k = poses.index(rec.land)
            ball = d.ball[rec.foot][k]
            off = math.hypot(ball[0] - rec.target[0], ball[1] - rec.target[1])
            if off > c.landing or abs(ball[2]) > c.landing:
                fail.append(
                    f"1 landing: {role} {rec.foot} {off * 1000:.1f} mm off at {at(rec.land)}"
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

    # 5. Embrace.
    lead, foll = poses.leader, poses.follower
    gap = np.linalg.norm(lead.pelvis[:, :2] - foll.pelvis[:, :2], axis=1)
    metrics["chest_distance_min"] = float(gap.min())
    metrics["chest_distance_max"] = float(gap.max())
    e = c.embrace
    if gap.min() < e.min or gap.max() > e.max:
        k = int(np.argmin(gap)) if gap.min() < e.min else int(np.argmax(gap))
        fail.append(f"5 embrace: chests {gap[k]:.2f} m apart at {at(poses.u[k])}")
    worst = 0.0
    for d, p in ((lead, foll), (foll, lead)):
        aim = np.arctan2(p.pelvis[:, 1] - d.pelvis[:, 1], p.pelvis[:, 0] - d.pelvis[:, 0])
        off = np.array([abs(wrap(a - y)) for a, y in zip(aim, d.chest_yaw, strict=True)])
        worst = max(worst, float(np.degrees(off.max())))
    metrics["facing_error_deg"] = worst
    if worst > e.facing:
        fail.append(f"5 embrace: a chest turns {worst:.0f} deg away from the partner")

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
