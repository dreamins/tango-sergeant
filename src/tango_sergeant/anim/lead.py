"""The lead comes first (SOLVER 4.8): per step, when the leader's chest leads it and where to.

Nothing here moves a foot, a pelvis or a landing. The lead window and the vector go into
steps.json; the intention (both torsos inclining toward a travelling step before the feet go)
is added to the lean in the poses.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

import numpy as np

from ..choreo.model import other
from .params import Motion
from .solve import Couple

Kind = Literal["travel", "settle", "stop"]
SETTLE_ACTIONS = ("close", "change")


@dataclass(frozen=True)
class Lead:
    index: int
    t_from: float
    t_at: float
    land: float
    kind: Kind
    dx: float
    dy: float
    turn: float  # degrees, the step's `chest`

    def as_json(self) -> dict:
        return {
            "from": round(self.t_from, 5) + 0.0,
            "at": round(self.t_at, 5) + 0.0,
            "kind": self.kind,
            "dx": round(self.dx, 5) + 0.0,
            "dy": round(self.dy, 5) + 0.0,
            "turn": round(self.turn, 3) + 0.0,
        }


def windows(couple: Couple) -> list[float]:
    """Each step's preparation window, counts (SOLVER 4.3): the previous step's duration."""
    steps = couple.steps
    return [
        float(couple.first_window) if i == 0 else float(steps[i - 1].counts)
        for i in range(len(steps))
    ]


def leads(couple: Couple, motion: Motion) -> list[Lead]:
    """One lead per step. ``d`` is his new support point minus his old one: the weight goes
    from the other foot onto the foot of the step. A step travels when it transfers and ``d``
    is at least ``lead.travel_min``; a close or a change that transfers settles; anything else
    (a touch, a hold, a replace that keeps the weight) stops."""
    cfg = motion.lead
    records = {r.index: r for r in couple.leader.landings}
    # Where her foot touches early (A2) the lead comes earlier by half of it, for both.
    early = {r.index for r in couple.follower.landings if r.touch is not None}
    out = []
    for i, (step, w) in enumerate(zip(couple.steps, windows(couple), strict=True)):
        land = step.land
        rec = records.get(i)
        dx = dy = 0.0
        kind: Kind = "stop"
        if rec is not None and rec.transfers and rec.foot is not None:
            old = couple.leader.support(other(rec.foot), land - w)
            new = rec.support or couple.leader.support(rec.foot, land)
            dx, dy = new[0] - old[0], new[1] - old[1]
            if rec.action in SETTLE_ACTIONS:
                kind = "settle"
            elif math.hypot(dx, dy) >= cfg.travel_min:
                kind = "travel"
        lead = step.step.leader
        turn = float(lead.chest) if lead is not None and lead.chest is not None else 0.0
        sooner = motion.steps.early / 2 if i in early else 0.0
        out.append(
            Lead(
                i,
                land - (cfg.start + sooner) * w,
                land - (cfg.at + sooner) * w,
                land,
                kind,
                dx,
                dy,
                turn,
            )
        )
    return out


def intention(leads_: list[Lead], u: np.ndarray, motion: Motion) -> np.ndarray:
    """(n, 2): the incline both torsos add to the lean, radians along each room axis. On a
    travelling step it rises from lead_from to lead_at and falls to nothing at the landing."""
    out = np.zeros((len(u), 2))
    size = math.radians(motion.lead.intent)
    if size == 0.0:
        return out
    for lead in leads_:
        if lead.kind != "travel":
            continue
        rise = _ease(lead.t_from, lead.t_at, u)
        fall = 1.0 - _ease(lead.t_at, lead.land, u)
        length = math.hypot(lead.dx, lead.dy)
        out[:, 0] += size * rise * fall * lead.dx / length
        out[:, 1] += size * rise * fall * lead.dy / length
    return out


def _ease(t0: float, t1: float, u: np.ndarray) -> np.ndarray:
    x = np.clip((u - t0) / (t1 - t0), 0.0, 1.0) if t1 > t0 else (u >= t1).astype(float)
    return x * x * (3.0 - 2.0 * x)
