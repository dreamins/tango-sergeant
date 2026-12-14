"""SOLVER 18.7: the embrace has a reach (chest.keep, test 16)."""

import math
from pathlib import Path

import numpy as np
import pytest

from tango_sergeant.anim.checks import check, shoulder_reach
from tango_sergeant.anim.params import Rig, load_motion
from tango_sergeant.anim.pose import chest_keep, sample
from tango_sergeant.anim.solve import solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.cli import _with_steps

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


def test_reach_fails_when_the_places_are_further_than_the_arms():
    couple, p = _poses("forward_ochos", MOTION)
    report = check(couple, p, MOTION)
    assert "reach_max" in report.metrics
    assert {"reach_her_max", "reach_his_max"} <= set(report.metrics)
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


# The characters' sizes (rig_metrics.json, measured by `tango anim characters`; out/ is not
# committed), on which SOLVER 20.11 measured the reach.
CHARACTERS = {
    "follower": {
        "ankle_height": 0.1222,
        "arm_length": 0.4529,
        "ball_to_ankle": 0.1054,
        "ball_to_heel": 0.1609,
        "chest_depth": 0.15,
        "eye_height": 1.5616,
        "heel_height": 0.0077,
        "hip_width": 0.1838,
        "leg": 0.7783,
        "shoulder_height": 1.3307,
        "shoulder_width": 0.3157,
        "torso": 0.2241,
    },
    "leader": {
        "ankle_height": 0.088,
        "arm_length": 0.5004,
        "ball_to_ankle": 0.1269,
        "ball_to_heel": 0.1603,
        "chest_depth": 0.2151,
        "eye_height": 1.6265,
        "heel_height": 0.0,
        "hip_width": 0.2194,
        "leg": 0.8574,
        "shoulder_height": 1.3911,
        "shoulder_width": 0.4128,
        "torso": 0.2146,
    },
}
RIG = MOTION.model_copy(update={"rig": Rig.model_validate(CHARACTERS)})


def test_reach_is_to_where_the_hands_may_lie():
    # SOLVER 20.11, test 16 specified again: `molinete_right` with 10 cm of opening through the
    # turn passes on the characters' sizes, though its shoulders part 52 cm (over the arms'
    # mean, 47.7, the old limit); 14.5 cm fails it, his right hand short of her near side.
    for amount, ok in ((0.10, True), (0.145, False)):
        lib = _with_steps(LIB, [f"molinete_right.0.leader.open={amount}"])
        couple = solve_figure(lib.figures["molinete_right"], RIG, strict=False, lib=lib)
        report = check(couple, sample(couple, RIG), RIG)
        assert report.metrics["reach_max"] > 0.5
        sixteen = [f for f in report.failures if f.startswith("16")]
        if ok:
            assert sixteen == []
        else:
            assert sixteen and all("his right shoulder" in f for f in sixteen)


def test_round_him_turning_in_place_her_small_pivot_does_not_hold_her_hips_down():
    # SOLVER 20.11, item 3: with 10 cm of opening, her hips sank 11.0 cm at 5.77 (7.9 closed),
    # her body held over her pivoting foot while the free one crossed under her far hip. Riding
    # on through a small pivot while he turns in place, the drop is under test 11's 9.
    lib = _with_steps(LIB, ["molinete_right.0.leader.open=0.10"])
    for motion, worst in ((RIG, 0.080), (MOTION, 0.072)):
        couple = solve_figure(lib.figures["molinete_right"], motion, strict=False, lib=lib)
        report = check(couple, sample(couple, motion), motion)
        assert not [f for f in report.failures if f.startswith("11")]
        assert report.metrics["follower.hip_drop"] < worst
    # Away from a turn in place her small pivots still hold her (the ochos are as they were).
    couple = solve_figure(LIB.figures["forward_ochos"], MOTION, strict=False, lib=LIB)
    assert not any(couple.leader.runs)


def test_the_places_are_the_bakes():
    # Test 16 mirrors where the bake lays the resting hands: the same values in bake.py.
    import tango_sergeant.anim.checks as checks

    source = (Path(checks.__file__).parent / "blender" / "bake.py").read_text(encoding="utf-8")
    for name in ("LEAD_HAND_LEFT", "GIVE_SHORT_OF_SHOULDER", "LEAD_ELBOW_OUT"):
        assert f"{name} = {getattr(checks, name)}" in source
    assert f"    {checks.LEAD_HAND_UP}  # above her upper spine joint" in source
    assert f"return {checks.HALF_WIDTH} * (self.head_rest(" in source
