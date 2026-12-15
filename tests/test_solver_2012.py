"""SOLVER 20.12, items 1, 2 and 5: her way round the standing shoe, her hips level in a step
back, and the heads' nearness from the poses."""

import math

import numpy as np
import pytest

from tango_sergeant.anim import heads
from tango_sergeant.anim.checks import check
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import drawn_along, sample
from tango_sergeant.anim.solve import Outline, round_outline, solve_drill, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.cli import _with_steps

LIB = load_library()
MOTION = load_motion()

# SOLVER 20.12, gap 1: the ochos' larger size, written for item 1's acceptance.
LARGER = {
    "forward_ochos": [
        "forward_ochos.0.leader.hips_out=0.07",
        "forward_ochos.3.leader.hips_out=0",
        "forward_ochos.0.follower.place={x: 0.024, y: 0.410}",
        "forward_ochos.1.follower.place={x: 0.358, y: -0.403}",
        "forward_ochos.2.follower.place={x: 0.404, y: 0.251}",
        "forward_ochos.3.follower.place={x: 0.162, y: 0.173}",
    ],
    "travelling_forward_ochos": [
        "travelling_forward_ochos.0.leader.hips_out=0.09",
        "travelling_forward_ochos.3.leader.hips_out=0",
        "travelling_forward_ochos.0.leader.place={x: -0.32, y: 0.08}",
        "travelling_forward_ochos.1.leader.place={x: -0.30, y: -0.02}",
        "travelling_forward_ochos.2.leader.place={x: -0.30, y: 0.0}",
        "travelling_forward_ochos.3.leader.place={x: -0.16, y: 0.0}",
        "travelling_forward_ochos.0.follower.place={x: -0.023, y: 0.007}",
        "travelling_forward_ochos.1.follower.place={x: 0.401, y: -0.153}",
        "travelling_forward_ochos.2.follower.place={x: 0.404, y: 0.210}",
        "travelling_forward_ochos.3.follower.place={x: 0.274, y: 0.070}",
    ],
}


def _with(motion, section: str, **values):
    part = getattr(motion, section).model_copy(update=values)
    return motion.model_copy(update={section: part})


def _solved(name: str, motion=MOTION, steps=None):
    lib = _with_steps(LIB, steps) if steps else LIB
    if name in lib.sequences:
        couple = solve_drill(lib.sequences[name], lib, motion)
    else:
        couple = solve_figure(lib.figures[name], motion, lib=lib)
    return couple, sample(couple, motion)


# Item 1 -------------------------------------------------------------------------------------


@pytest.mark.parametrize("larger", [False, True], ids=["today", "larger"])
@pytest.mark.parametrize("name", ["forward_ochos", "travelling_forward_ochos"])
def test_her_free_foot_goes_round_the_standing_shoe(name, larger):
    # Item 1: her own shoes at most 1.5 cm into each other (6 to 9 cm with the larger size
    # before; 1.4 and 0.9 in today's content), her feet within check 6's speed.
    couple, poses = _solved(name, steps=LARGER[name] if larger else None)
    report = check(couple, poses, MOTION)
    assert report.metrics["own_shoe_overlap_follower"] <= 0.015
    assert not [f for f in report.failures if f.startswith(("6 ", "7c "))]
    assert report.ok, report.failures


def test_the_way_round_takes_the_shorter_side_and_keeps_out():
    # A shoe 26 cm long behind its ball (frame: x forward, y left), the free ball from behind
    # and to the right going to beside the ball on the left: round the heel is shorter.
    outline = Outline(0.26, 0.0, 0.08, 0.045)
    way = round_outline((-0.40, -0.05), (0.0, 0.10), outline)
    assert way is not None
    assert way[0] == pytest.approx((-0.40, -0.05)) and way[-1] == pytest.approx((0.0, 0.10))
    for a, b in zip(way, way[1:], strict=False):
        for t in np.linspace(0.0, 1.0, 9):
            p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            assert outline.gap(p) >= outline.clear - 1e-6
    # It passes behind the heel, not over the toes.
    assert min(p[0] for p in way) < -0.26


def test_own_shoes_deeper_than_3_cm_fail():
    # Item 1: 7c over Checks.own_shoe_fail is a failure; seq1's leader has 2.3 cm today, a
    # warning, which fails under a 2 cm limit.
    couple, poses = _solved("seq1")
    report = check(couple, poses, MOTION)
    assert any(w.startswith("7c ") for w in report.warnings)
    assert not any(f.startswith("7c ") for f in report.failures)
    strict = _with(MOTION, "checks", own_shoe_fail=0.02)
    report = check(couple, poses, strict)
    assert any(f.startswith("7c ") for f in report.failures)


# Item 2 -------------------------------------------------------------------------------------

STEPPING_BACK = {
    "walk_in": 0.03,
    "walk_out": 0.03,
    "salida": 0.03,
    "travelling_back_ochos": 0.03,
    "back_ochos": 0.04,
}


def _landings_apart(poses) -> list[float]:
    d = poses.follower
    out = []
    for f in ("LF", "RF"):
        c = d.contact[f]
        for k in np.flatnonzero(c[1:] & ~c[:-1]) + 1:
            out.append(
                (float(poses.u[k]), float(np.linalg.norm(d.ball["LF"][k] - d.ball["RF"][k])))
            )
    return [a for _, a in sorted(out)]


@pytest.mark.parametrize("name", list(STEPPING_BACK))
def test_her_hips_stay_level_in_a_step_back(name):
    # Item 2: her pelvis goes up and down at most 3 cm (4 in the back ochos; 6.9 to 7.6 before)
    # with her feet as far apart as before, every check passing.
    couple, poses = _solved(name)
    z = poses.follower.pelvis[:, 2]
    assert z.max() - z.min() <= STEPPING_BACK[name]
    report = check(couple, poses, MOTION)
    assert report.ok, report.failures
    before = _with(MOTION, "hips", level=None)
    _, was = _solved(name, before)
    assert np.ptp(was.follower.pelvis[:, 2]) > 0.06  # what it was
    assert _landings_apart(poses) == pytest.approx(_landings_apart(was), abs=1e-3)
    # The legs bend no more than before (hip joint to ankle against the leg).
    leg = couple.follower.body.leg
    for f in ("LF", "RF"):
        now = np.linalg.norm(poses.follower.hip[f] - poses.follower.ankle[f], axis=1) / leg
        then = np.linalg.norm(was.follower.hip[f] - was.follower.ankle[f], axis=1) / leg
        assert now.min() >= then.min() - 1e-6
        assert now.max() <= then.max() + 1e-6


def test_drawn_along_leaves_a_foot_its_own_time_when_nothing_holds_the_hips():
    # A foot standing under the hips the whole time: each sample is its own.
    n = 30
    body = solve_figure(LIB.figures["walk_in"], MOTION, lib=LIB).follower.body
    hip = np.zeros((n, 2))
    ball = np.zeros((n, 3))
    ball[:, 0] = 0.03
    k = drawn_along(
        body,
        hip,
        ball,
        np.zeros(n),
        np.zeros(n),
        np.ones(n, dtype=bool),
        np.ones(n),
        np.full(n, 0.3),
        np.full(n, 0.8),
        body.leg,
        0.3,
    )
    assert np.array_equal(k, np.arange(n))


def test_a_rock_steps_front_foot_is_not_drawn_along():
    # seq2's cadencias: the front foot light at the far end of a rock takes the weight back; it
    # is not on its way anywhere and keeps its own time (no new 7c warning from it).
    def own_shoes(motion):
        couple, poses = _solved("seq2", motion)
        return [w for w in check(couple, poses, motion).warnings if w.startswith("7c ")]

    assert own_shoes(MOTION) == own_shoes(_with(MOTION, "hips", level=None))


# Item 5 -------------------------------------------------------------------------------------


def _rig_plane() -> heads.Rig:
    """A rig whose probe bones stand at the origin, with a flat surface at y = 0 facing -y."""
    eye = np.eye(4)
    names = (*heads.PROBE, "thigh_l", "thigh_r")
    xs, zs = np.meshgrid(np.linspace(-0.3, 0.3, 31), np.linspace(1.0, 1.8, 41))
    surface = np.column_stack([xs.ravel(), np.zeros(xs.size), zs.ravel()])
    return heads.Rig(
        rest={b: eye.copy() for b in names},
        rest_inv={b: eye.copy() for b in names},
        parent={b: None for b in names},
        tail={b: np.array([0.0, 0.0, 0.1]) for b in names},
        eyes=np.zeros(3),
        head=np.zeros((0, 4)),
        head_bone=[],
        surface=surface,
        normals=np.tile([0.0, -1.0, 0.0], (len(surface), 1)),
    )


def test_a_heads_gap_is_to_the_partners_surface():
    rig = _rig_plane()
    posed = {b: np.eye(4) for b in rig.rest}
    points = np.array([[0.0, -0.05, 1.4], [0.1, 0.02, 1.5], [0.0, -0.5, 1.4]])
    g = heads.gaps(points, rig, posed)
    assert g[0] == pytest.approx(0.05, abs=1e-6)  # 5 cm in front of the surface
    assert g[1] == pytest.approx(-0.02, abs=1e-6)  # 2 cm inside
    assert math.isnan(g[2])  # further than FAR: not looked at


def test_the_head_line_reads_as_the_bakes():
    line = heads.describe({"leader": (0.031, 1.9), "follower": (-0.004, 2.5)})
    assert "leader's head 3.1 cm from the partner at count 1.90" in line
    assert "follower's head 0.4 cm into the partner at count 2.50" in line
    assert "never within" in heads.describe({"leader": (math.inf, 0.0)})
