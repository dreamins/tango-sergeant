"""Files the solver writes (SOLVER section 7): poses.json, steps.json and a floor plan."""

from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from .lead import leads as leads_of
from .params import Motion
from .pose import FEET, DancerPoses, Poses
from .solve import Couple

FORMAT = 1
DECIMALS = 5


def _r(values: np.ndarray) -> list:
    rounded = np.round(values, DECIMALS) + 0.0  # + 0.0 turns -0.0 into 0.0
    return rounded.tolist()


def _dancer(d: DancerPoses) -> dict:
    out = {}
    if d.lean_out is not None and np.any(d.lean_out > 0.0):
        out["lean_out"] = _r(d.lean_out)  # SOLVER 20.11, item 10: the neck takes it back
    return out | {
        "pelvis": _r(d.pelvis),
        "pelvis_yaw": _r(d.pelvis_yaw),
        "chest_yaw": _r(d.chest_yaw),
        "heading": _r(d.heading),
        "lean": _r(d.lean),
        "intent": _r(d.intent),
        "spine": _r(d.spine()),
        "head_yaw": _r(d.head_yaw),
        "feet": {
            f: {
                "ball": _r(d.ball[f]),
                "ankle": _r(d.ankle[f]),
                "yaw": _r(d.foot_yaw[f]),
                "pitch": _r(d.pitch[f]),
                "contact": d.contact[f].astype(int).tolist(),
            }
            for f in FEET
        },
        "hands": {side: _r(v) for side, v in d.hand.items()},
        "elbows": {side: _r(v) for side, v in d.elbow.items()},
    }


def poses_json(poses: Poses, motion: Motion | None = None) -> str:
    """Per sample and dancer: pelvis (x, y, hip height), yaws, feet, hand and elbow targets;
    with ``motion``, the values the bake places her left arm by (``embrace.her_left``).

    Sample k is at ``u = u0 + k / samples_per_count``. Deterministic: same input, same bytes.
    """
    doc = {
        "format": FORMAT,
        "name": poses.name,
        "units": "metres, radians; floor is XY, Z up, line of dance +Y",
        "samples_per_count": poses.samples_per_count,
        "u0": float(poses.u[0]),
        "samples": len(poses.u),
        "content_counts": poses.content_counts,
        "total_counts": poses.total_counts,
        "loop": {k: round(v, DECIMALS) + 0.0 for k, v in poses.loop.items()},
        "leader": _dancer(poses.leader),
        "follower": _dancer(poses.follower),
        "her_steps": poses.her_steps,  # SOLVER 20.11, item 13: the heads' notes name the step
    }
    if poses.keep_place is not None:  # SOLVER 20.13, items 4 and 7: her hand keeps one place
        doc["keep_place"] = _r(poses.keep_place)
    if poses.keep_place_mean is not None:  # SOLVER 20.13, item 10: kept at the mean alone
        doc["keep_place_mean"] = _r(poses.keep_place_mean)
    if motion is not None:
        doc["her_left"] = motion.embrace.her_left.model_dump()
        e = motion.embrace
        doc["give"] = {
            "on": e.give_on,
            "from": e.give_from,
            "speed": e.give_speed,
            "far_above_elbow": e.give_far_above_elbow,
            "elbow_out": e.give_elbow_out,
            "elbow_up": e.give_elbow_up,
            "rule": e.give_rule,
            "reach": e.give_reach.model_dump(),
            "return_facing": e.give_return_facing,
            "leave_facing": e.give_leave_facing,
        }
        doc["hold"] = {"shift": e.hold_shift, "turn": e.hold_turn}
        doc["lift_speed"] = e.lift_speed
        if e.her_lie_pitch is not None and e.her_lie_heading is not None:  # 20.13 item 27, 1
            doc["her_lie"] = [e.her_lie_pitch, e.her_lie_heading]
    return json.dumps(doc, separators=(",", ":"), sort_keys=True)


def _xy(v) -> list[float] | None:
    return None if v is None else [round(v[0], DECIMALS) + 0.0, round(v[1], DECIMALS) + 0.0]


def fingerprint(poses_text: str) -> str:
    """What a clip's files were made from: the hash of its poses.json. The bake writes it into
    anim.json from the very file it baked, the render into steps.json; files that disagree came
    from different solves and are never published together."""
    return hashlib.sha256(poses_text.encode("utf-8")).hexdigest()[:16]


def steps_json(couple: Couple, motion: Motion | None = None, source: str | None = None) -> str:
    """Per step: landing time, figure, both roles' footwork, verified flag, follower correction;
    ``source``, the fingerprint of the poses they were solved with."""
    out = []
    leads = {r.index: r for r in couple.leader.landings}
    follows = {r.index: r for r in couple.follower.landings}
    led = leads_of(couple, motion) if motion is not None else None
    for i, s in enumerate(couple.steps):
        lead, foll = leads.get(i), follows.get(i)
        out.append(
            {
                "u": s.land,
                "counts": s.counts,
                "kind": s.kind,
                "figure": s.figure,
                "rep": s.rep,
                "step": s.step_in_figure,
                "verified": s.verified,
                "cue": s.step.cue.short,
                "leader": s.step.leader.model_dump(exclude_defaults=True)
                if s.step.leader
                else None,
                "follower": s.step.follower.model_dump(exclude_defaults=True)
                if s.step.follower
                else None,
                "leader_target": _xy(lead.target if lead else None),
                "follower_target": _xy(foll.target if foll else None),
                "correction": None
                if foll is None or foll.correction is None
                else round(foll.correction, DECIMALS),
            }
        )
        if led is not None:
            out[-1]["lead"] = led[i].as_json()
    doc = {"format": FORMAT, "name": couple.name, "steps": out}
    if source is not None:
        doc["source"] = source
    return json.dumps(doc, indent=1, sort_keys=True)


COLOURS = {"leader": "#1f4e9c", "follower": "#b0225a"}


def plan_svg(couple: Couple, poses: Poses, scale: float = 400.0) -> str:
    """Top view: pelvis paths, ball paths and footprints at every landing, numbered."""
    points = [poses.leader.pelvis[:, :2], poses.follower.pelvis[:, :2]]
    for d in (poses.leader, poses.follower):
        points += [d.ball[f][:, :2] for f in FEET]
    allp = np.vstack(points)
    lo, hi = allp.min(axis=0) - 0.3, allp.max(axis=0) + 0.3
    w, h = (hi - lo) * scale

    def pt(x: float, y: float) -> str:
        return f"{(x - lo[0]) * scale:.1f},{(hi[1] - y) * scale:.1f}"  # +Y up the page

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w:.0f}" height="{h:.0f}" '
        f'viewBox="0 0 {w:.0f} {h:.0f}" font-family="sans-serif" font-size="11">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="8" y="16">{couple.name}: line of dance up the page; leader blue, '
        "follower red; numbers are steps; grid 0.5 m</text>",
    ]
    step = 0.5
    gx = math.floor(lo[0] / step) * step
    while gx <= hi[0]:
        parts.append(f'<polyline points="{pt(gx, lo[1])} {pt(gx, hi[1])}" stroke="#eee"/>')
        gx += step
    gy = math.floor(lo[1] / step) * step
    while gy <= hi[1]:
        parts.append(f'<polyline points="{pt(lo[0], gy)} {pt(hi[0], gy)}" stroke="#eee"/>')
        gy += step
    for role in ("leader", "follower"):
        d = poses.dancer(role)  # type: ignore[arg-type]
        colour = COLOURS[role]
        path = " ".join(pt(x, y) for x, y in d.pelvis[::3, :2])
        parts.append(f'<polyline points="{path}" fill="none" stroke="{colour}" stroke-width="2"/>')
        for f in FEET:
            path = " ".join(pt(x, y) for x, y, _ in d.ball[f][::2])
            dash = "" if f == "LF" else ' stroke-dasharray="4 3"'
            parts.append(
                f'<polyline points="{path}" fill="none" stroke="{colour}" stroke-opacity="0.45"'
                f"{dash}/>"
            )
        for n, rec in enumerate(couple.dancer(role).landings):  # type: ignore[arg-type]
            if rec.target is None or rec.foot is None:
                continue
            k = poses.index(rec.foot_down)
            yaw = float(d.foot_yaw[rec.foot][k])
            x, y = rec.target
            tip = (x + 0.06 * math.cos(yaw), y + 0.06 * math.sin(yaw))
            heel = (x - 0.18 * math.cos(yaw), y - 0.18 * math.sin(yaw))
            fill = colour if rec.transfers else "none"
            parts.append(
                f'<polyline points="{pt(*heel)} {pt(*tip)}" stroke="{colour}" stroke-width="6" '
                'stroke-linecap="round" stroke-opacity="0.35"/>'
            )
            parts.append(
                f'<circle cx="{pt(x, y).split(",")[0]}" cy="{pt(x, y).split(",")[1]}" r="4" '
                f'fill="{fill}" stroke="{colour}"/>'
            )
            label = pt(x + 0.03, y + 0.03).split(",")
            parts.append(f'<text x="{label[0]}" y="{label[1]}" fill="{colour}">{n + 1}</text>')
    parts.append("</svg>")
    return "\n".join(parts)
