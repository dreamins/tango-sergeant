"""SOLVER 18.7: the embrace has a reach (chest.keep, test 16)."""

import math
from pathlib import Path

import numpy as np
import pytest

from before_item5 import library
from tango_sergeant.anim.checks import check, shoulder_reach
from tango_sergeant.anim.params import Rig, load_motion
from tango_sergeant.anim.pose import chest_keep, sample
from tango_sergeant.anim.solve import solve_figure
from tango_sergeant.cli import _with_steps

LIB = library()  # the molinetes as before SOLVER 20.11 item 5: what these tests measure on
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


def _refitted(lib, name, motion):
    from tango_sergeant.anim.solve import refit_places

    couple = solve_figure(lib.figures[name], motion, strict=False, lib=lib)
    fits = [
        f"{f}.{i}.follower.place={{x: {x:.4f}, y: {y:.4f}}}"
        for f, i, (x, y), _ in refit_places(couple)
    ]
    lib = _with_steps(lib, fits)
    return solve_figure(lib.figures[name], motion, strict=False, lib=lib)


def test_her_hips_out_her_chest_in():
    # SOLVER 20.11, item 4: `hips_out: 0.10` on her side step of molinete_right (figure step 3,
    # given back on step 5), with the written `open: 0.04`: her pelvis 9.9 cm further out as
    # she arrives, and both lean in over what it really is out by, so that the chests stay
    # within 2 cm of the clip without it at every sample (0.6 at the most), before she goes
    # out and after she comes back included; 5b no worse; test 16 passes.
    from tango_sergeant.anim.checks import chest_front_gap, pelvis_gap

    out = _with_steps(
        LIB, ["molinete_right.3.leader.hips_out=0.10", "molinete_right.5.leader.hips_out=0"]
    )
    for motion in (MOTION, RIG):
        runs = []
        for lib in (LIB, out):
            couple = _refitted(lib, "molinete_right", motion)
            poses = sample(couple, motion)
            report = check(couple, poses, motion)
            assert report.failures == []
            arrive = next(r.arrive for r in couple.follower.landings if r.index == 5)
            k = int(np.argmin(abs(poses.u - arrive)))
            lead, foll = poses.leader, poses.follower
            chests = np.linalg.norm(lead.spine()[:, :2] - foll.spine()[:, :2], axis=1)
            fronts = chest_front_gap(lead, foll, couple.leader.body, couple.follower.body)
            runs.append((pelvis_gap(lead, foll)[k], chests, fronts.min(), foll.lean.max()))
        (before, chests0, fronts0, _), (after, chests1, fronts1, lean) = runs
        assert after - before >= 0.08
        assert np.abs(chests1 - chests0).max() <= 0.02
        assert fronts1 >= fronts0 - 1e-6
        assert lean <= math.radians(motion.chest.max_lean_out) + 1e-9


def test_hips_out_is_his_and_at_most_ten_cm():
    from tango_sergeant.choreo.model import HIPS_OUT_MAX, RoleStep, Step

    assert HIPS_OUT_MAX == 0.10
    RoleStep(foot="RF", action="pivot", pivot={"degrees": -45}, hips_out=0.10)
    with pytest.raises(ValueError, match="hips_out"):
        RoleStep(foot="LF", action="side", dir="L", hips_out=0.11)
    with pytest.raises(ValueError, match="hips_out"):
        RoleStep(foot="LF", action="cross", cross="front", hips_out=0.05)
    with pytest.raises(ValueError, match="hips_out"):
        Step(
            count="Q",
            follower={"foot": "LF", "action": "side", "dir": "L", "hips_out": 0.05},
            cue={"short": "SIDE"},
        )


def test_the_places_are_the_bakes():
    # Test 16 mirrors where the bake lays the resting hands and how far it lets the arms reach:
    # the same values in bake.py (SOLVER 20.11, item 2 (a)).
    import tango_sergeant.anim.checks as checks

    source = (Path(checks.__file__).parent / "blender" / "bake.py").read_text(encoding="utf-8")
    assert f"return {checks.REACH} * sum(self.lengths" in source
    for name in (
        "LEAD_HAND_LEFT",
        "GIVE_SHORT_OF_SHOULDER",
        "LEAD_ELBOW_OUT",
        "PROTRACT",
        "HAND_DEPTH",
    ):
        assert f"{name} = {getattr(checks, name)}" in source
    assert f"    {checks.LEAD_HAND_UP}  # above her upper spine joint" in source
    assert f"return {checks.HALF_WIDTH} * (self.head_rest(" in source


@pytest.mark.parametrize("motion", [MOTION, RIG], ids=["default", "characters"])
def test_a_free_foot_does_not_hold_her_hips_down(motion):
    # SOLVER 20.11, item 6: with 18 cm of opening through the turn her trailing left foot, out
    # of contact but still on its toe 52 cm from its hip joint, held her hips 12.5 cm low at
    # 10.20. Now it rises instead: check 11 passes at 9 cm, and at each landing of hers in the
    # turn her hips are no lower than standing astride her two feet there (leg - sqrt(leg^2 -
    # (apart / 2)^2)) and 3 cm.
    lib = _with_steps(LIB, ["molinete_right.0.leader.open=0.18"])
    couple = _refitted(lib, "molinete_right", motion)
    poses = sample(couple, motion)
    report = check(couple, poses, motion)
    assert not [f for f in report.failures if f.startswith("11 hip drop")]
    assert motion.checks.max_hip_drop == 0.09
    foll, leg = poses.follower, motion.rig.follower.leg if motion.rig else None
    leg = leg or couple.follower.body.leg
    runs = set(couple.leader.runs)
    drop = (foll.stand - foll.lower) - foll.pelvis[:, 2]
    seen = 0
    for rec in couple.follower.landings:
        if not (rec.transfers and rec.foot is not None and rec.index in runs):
            continue
        k = poses.index(rec.foot_down)
        apart = np.linalg.norm(foll.ankle["LF"][k, :2] - foll.ankle["RF"][k, :2])
        assert drop[k] <= leg - math.sqrt(leg**2 - (apart / 2) ** 2) + 0.03, rec.index
        seen += 1
    assert seen >= 6


def test_today_her_hips_no_lower():
    # Item 6: today's molinete_right not lower than before it (6.4 and 5.2 cm).
    for motion, before in ((MOTION, 0.064), (RIG, 0.052)):
        couple = solve_figure(LIB.figures["molinete_right"], motion, strict=False, lib=LIB)
        report = check(couple, sample(couple, motion), motion)
        assert report.metrics["follower.hip_drop"] <= before


def test_the_lean_reckons_each_chest_front_from_its_own_pelvis():
    # SOLVER 20.13 item 26: chest_depth is measured from the upper spine's joint, which on the
    # rig stands behind the hips (chest_ahead). Added to the pelvis as if the joint were over it,
    # the measured chests (0.2151 + 0.15) seemed to meet at 0.35 and nothing leaned in walk_in.
    from tango_sergeant.anim.checks import chest_front_gap, pelvis_gap
    from tango_sergeant.anim.pose import chest_front

    ahead = {"leader": -0.0224, "follower": -0.0069}  # `tango anim chest` on the characters
    fixed = MOTION.model_copy(
        update={
            "rig": Rig.model_validate(
                {r: {**CHARACTERS[r], "chest_ahead": ahead[r]} for r in CHARACTERS}
            )
        }
    )
    leans = {}
    for name, motion in (("old", RIG), ("fixed", fixed)):
        couple, poses = _poses("walk_in", motion)
        lead, foll = poses.leader, poses.follower
        lb, fb = motion.rig.body("leader"), motion.rig.body("follower")
        assert chest_front(lb) == pytest.approx(lb.chest_ahead + lb.chest_depth)
        forward = lb.torso * np.sin(lead.lean) + fb.torso * np.sin(foll.lean)
        np.testing.assert_allclose(
            chest_front_gap(lead, foll, lb, fb),
            pelvis_gap(lead, foll) - forward - chest_front(lb) - chest_front(fb),
        )
        leans[name] = (lead.lean, foll.lean)
    assert max(leans["old"][0].max(), leans["old"][1].max()) == 0.0
    for lean in leans["fixed"]:
        assert lean.max() > math.radians(2.0)
        assert lean.max() <= math.radians(MOTION.chest.max_lean) + 1e-9
        assert lean[0] == 0.0  # standing at the square pose, nothing led: no lean


def test_the_lean_comes_in_over_one_count_from_the_first_step():
    # SOLVER 20.13 item 26: standing, no lean; from the first move to the full lean over one
    # count, eased, and back over one count at a pause; a stillness under a count is no pause.
    from tango_sergeant.anim.pose import walk_factor

    spc = 10
    x = np.zeros(61)
    x[20:40] = np.linspace(0.0, 1.0, 20)  # moving from sample 20 to 40
    x[40:] = 1.0
    xy = np.column_stack([x, np.zeros_like(x)])
    still = np.column_stack([np.zeros_like(x), np.zeros_like(x)])
    f = walk_factor([xy, still], [np.zeros_like(x)] * 2, spc)
    assert f[:19].max() == 0.0
    assert f[30] == pytest.approx(1.0)
    assert 0.0 < f[24] < 1.0
    assert f[52] == pytest.approx(0.0)
    paused = x.copy()
    paused[28:33] = paused[28]  # half a count still in the middle of the walk
    f2 = walk_factor(
        [np.column_stack([paused, np.zeros_like(x)]), still], [np.zeros_like(x)] * 2, spc
    )
    assert f2[32] == pytest.approx(1.0)
