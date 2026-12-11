"""SOLVER 18.5: torso, hips, leg (hips.release, chest.ahead and stretch, pivot.late)."""

import math

import numpy as np
import pytest

from tango_sergeant.anim.curves import smoothstep
from tango_sergeant.anim.params import Hips, load_motion
from tango_sergeant.anim.pose import chest_ahead, contra_twist, hip_release, sample
from tango_sergeant.anim.solve import late_curve, solve_figure
from tango_sergeant.choreo import load_library

LIB = load_library()
MOTION = load_motion()
OFF = MOTION.model_copy(
    update={
        "hips": MOTION.hips.model_copy(update={"release": 0.0}),
        "chest": MOTION.chest.model_copy(update={"ahead": 0.0}),
        "pivot": MOTION.pivot.model_copy(update={"late": 1.0}),
    }
)


def test_with_all_three_off_her_hips_and_chest_are_the_old_rule():
    couple = solve_figure(LIB.figures["forward_ochos"], OFF, lib=LIB)
    poses = sample(couple, OFF)
    foll, lead = poses.follower, poses.leader
    contra = contra_twist(couple.follower, np.asarray(poses.u), OFF.hips.contra)
    assert np.allclose(foll.pelvis_yaw - foll.heading, contra)
    own, his = foll.pelvis[:, :2], lead.pelvis[:, :2]
    aim = np.arctan2(his[:, 1] - own[:, 1], his[:, 0] - own[:, 0])
    rel = np.arctan2(np.sin(aim - foll.heading), np.cos(aim - foll.heading))
    limit = math.radians(OFF.chest.limit)
    assert np.allclose(foll.chest_yaw, foll.heading + np.clip(rel, -limit, limit))


def test_late_curve_is_today_at_one_and_starts_slowly_above():
    for u in np.linspace(-0.5, 1.5, 21):
        assert late_curve(0.0, 1.0, u, 1.0) == smoothstep(0.0, 1.0, u)
    assert late_curve(0.0, 1.0, 0.5, 1.4) < 0.5
    assert late_curve(0.0, 1.0, 0.0, 1.4) == 0.0 and late_curve(0.0, 1.0, 1.0, 1.4) == 1.0
    half = next(x for x in np.linspace(0, 1, 1001) if late_curve(0.0, 1.0, x, 1.4) >= 0.5)
    assert half == pytest.approx(0.61, abs=0.01)  # SOLVER 18.5, C


def test_her_hips_give_toward_him_only_when_he_is_far_round():
    h = Hips()
    own = np.zeros((4, 2))
    heading = np.zeros(4)
    bearings = np.radians([20.0, 40.0, 90.0, -120.0])  # where he is from her heading
    partner = np.column_stack([np.cos(bearings), np.sin(bearings)])
    r = np.degrees(hip_release(heading, own, partner, h))
    assert r[0] == pytest.approx(0.0) and r[1] == pytest.approx(0.0)
    assert r[2] == pytest.approx(h.release)
    assert r[3] == pytest.approx(-h.release)  # clamped to a quarter turn, toward him
    assert not hip_release(heading, own, partner, h.model_copy(update={"release": 0.0})).any()


def test_her_chest_may_go_where_her_hips_are_going():
    u = np.linspace(0.0, 1.0, 11)
    hips = np.radians(np.linspace(0.0, 100.0, 11))  # turning left through the span
    rel = np.full(11, math.radians(90.0))  # he is further left than the limit
    limit, stretch = math.radians(60.0), math.radians(15.0)
    plain = chest_ahead(hips, rel, u, [], limit, stretch)
    ahead = chest_ahead(hips, rel, u, [(0.0, 1.0, 0.3)], limit, stretch)
    assert np.allclose(plain, limit)
    assert ahead[0] == pytest.approx(limit + stretch)  # the hips will be 30 further: capped
    assert (ahead >= plain - 1e-12).all() and (ahead <= limit + stretch + 1e-12).all()
    assert ahead[-1] == pytest.approx(limit)  # at the span's end, as before
