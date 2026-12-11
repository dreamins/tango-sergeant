"""SOLVER 18.7: the embrace has a reach (chest.keep, test 16)."""

import math

import numpy as np
import pytest

from tango_sergeant.anim.checks import check, shoulder_reach
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import chest_keep, sample
from tango_sergeant.anim.solve import solve_figure
from tango_sergeant.choreo import load_library

LIB = load_library()
MOTION = load_motion()
TODAY = MOTION.model_copy(update={"chest": MOTION.chest.model_copy(update={"keep": 180.0})})


def _poses(name, motion):
    couple = solve_figure(LIB.figures[name], motion, lib=LIB)
    return couple, sample(couple, motion)


@pytest.mark.parametrize("name", ["forward_ochos", "molinete_right"])
def test_keep_180_is_the_solver_before_it(name):
    _, a = _poses(name, TODAY)
    lead = a.leader
    own, her = lead.pelvis[:, :2], a.follower.pelvis[:, :2]
    same = chest_keep(lead.chest_yaw, lead.heading, own, her, math.pi, math.radians(60.0))
    assert same is lead.chest_yaw  # idle: the very array, not a copy


def test_keep_clamps_his_chest_toward_her_and_is_idle_within():
    n = 5
    own = np.zeros((n, 2))
    her = np.column_stack([np.ones(n), np.zeros(n)])  # she is straight ahead: bearing 0
    heading = np.zeros(n)
    chest = np.radians([0.0, 8.0, -25.0, 40.0, 370.0])  # the last is 10 deg, a turn later
    out = np.degrees(chest_keep(chest, heading, own, her, math.radians(10), math.radians(60)))
    assert out[0] == 0.0 and out[1] == 8.0
    assert out[2] == pytest.approx(-10.0) and out[3] == pytest.approx(10.0)
    assert out[4] == 370.0  # within keep: untouched, its turns kept


def test_keep_stays_within_the_waist():
    own = np.zeros((1, 2))
    her = np.array([[0.0, 1.0]])  # she is 90 deg to his left
    out = chest_keep(np.zeros(1), np.zeros(1), own, her, math.radians(10), math.radians(60))
    assert math.degrees(out[0]) == pytest.approx(60.0)  # 80 wanted, the waist allows 60


def test_his_chest_stays_within_keep_of_her_where_his_waist_allows():
    _, p = _poses("molinete_right", MOTION)
    lead = p.leader
    d = p.follower.pelvis[:, :2] - lead.pelvis[:, :2]
    bearing = np.arctan2(d[:, 1], d[:, 0])
    off = np.degrees(
        np.abs(np.arctan2(np.sin(bearing - lead.chest_yaw), np.cos(bearing - lead.chest_yaw)))
    )
    assert off.max() <= MOTION.chest.keep + 1e-6


def test_reach_is_her_left_shoulder_to_his_right():
    _, p = _poses("walk_in", MOTION)
    r = shoulder_reach(p.leader, p.follower)
    assert r.shape == (len(p.u),)
    assert np.allclose(
        r, np.linalg.norm(p.follower.shoulder["left"] - p.leader.shoulder["right"], axis=1)
    )


def test_reach_fails_when_the_shoulders_part_further_than_the_arms():
    couple, p = _poses("forward_ochos", MOTION)
    report = check(couple, p, MOTION)
    assert "reach_max" in report.metrics
    assert not [f for f in report.failures if f.startswith("16")]
    short = MOTION.model_copy(update={"chest": MOTION.chest.model_copy(update={"keep": 180.0})})
    bodies = (couple.leader.body, couple.follower.body)
    arms = [b.arm_length for b in bodies]
    try:
        for body in bodies:
            object.__setattr__(body, "arm_length", 0.20)
        report = check(couple, p, short)
    finally:
        for body, arm in zip(bodies, arms, strict=True):
            object.__setattr__(body, "arm_length", arm)
    assert [f for f in report.failures if f.startswith("16 reach")]
