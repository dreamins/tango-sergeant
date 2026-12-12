"""SOLVER 18.8 and 18.9: her landing aimed at his frame as his step leaves it; flow."""

import math

import pytest

from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.solve import solve_figure
from tango_sergeant.choreo import load_library

LIB = load_library()
MOTION = load_motion()


def _with(motion, section: str, **values):
    part = getattr(motion, section).model_copy(update=values)
    return motion.model_copy(update={section: part})


AIM_OWN = _with(MOTION, "couple", aim_next_pivot=False)
AIM_NEXT = _with(MOTION, "couple", aim_next_pivot=True)


def test_step_yaw_leaves_out_a_later_lone_pivot():
    # forward_ochos: he pivots on every step and has no `turn`, so as his step leaves his frame
    # (her target's time) the heading through his own step is his heading at its landing.
    couple = solve_figure(LIB.figures["forward_ochos"], AIM_OWN, lib=LIB)
    lead = couple.leader
    started = 0
    for rec in couple.follower.landings:
        if not rec.transfers:
            continue
        duration = couple.steps[rec.index].counts
        t = rec.land + MOTION.weight.after * duration
        own = lead.step_yaw(t, rec.index)
        assert own == pytest.approx(lead.yaw(rec.land), abs=1e-9)
        if abs(lead.step_yaw(t) - own) > math.radians(1.0):
            started += 1  # his next pivot has begun by then
    assert started >= 3


def test_aim_next_pivot_moves_her_landings_only_where_he_pivots_alone():
    def targets(name, motion):
        couple = solve_figure(LIB.figures[name], motion, lib=LIB)
        return [r.target for r in couple.follower.landings if r.target is not None]

    for name in ("walk_in", "molinete_left"):  # no lone pivot of his: a run, or none
        assert targets(name, AIM_OWN) == targets(name, AIM_NEXT)
    own, nxt = targets("forward_ochos", AIM_OWN), targets("forward_ochos", AIM_NEXT)
    assert max(math.dist(a, b) for a, b in zip(own, nxt, strict=True)) > 0.03
