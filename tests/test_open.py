"""SOLVER 14: the leader opens the embrace for a large pivot (`open`)."""

import math

import numpy as np
import pytest
import typer

from before_item5 import library
from tango_sergeant.anim.checks import check, open_in_force, pelvis_gap
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import embrace_shut, sample
from tango_sergeant.anim.solve import chest_at, solve_figure
from tango_sergeant.choreo.model import RoleStep
from tango_sergeant.cli import _with_steps

MOTION = load_motion()
LIB = library()  # the molinetes as before SOLVER 20.11 item 5: what these tests measure on


def opened(amount: float):
    # The figure's own openings (steps 0 to 2, a different amount on each side of him since
    # SOLVER 18.7) are all set to the one amount. The figure's `hips_out` (SOLVER 20.12, its
    # content since 2026-12-14) is taken out: these tests are about `open` alone, and
    # `hips_out` leans the two by design.
    lib = _with_steps(
        LIB,
        [f"forward_ochos.{i}.leader.open={amount}" for i in range(3)]
        + ["forward_ochos.4.leader.open=0", "forward_ochos.0.leader.hips_out=0"],
    )
    return solve_figure(lib.figures["forward_ochos"], MOTION, strict=False, lib=lib)


def test_she_is_wanted_further_out_while_the_embrace_is_open():
    # The figure opens the embrace itself since 2026-12-10 (steps 0 to 3), so the plain one is
    # the figure with that opening taken out.
    plain = opened(0.0)
    wide = opened(0.08)
    assert not any(o.offset for o in plain.opens)
    assert [o.offset for o in wide.opens] == [0.08, 0.08, 0.08, 0.0, 0.0]

    def gap(c, u):
        return math.dist(c.leader.pelvis(u), c.follower.pelvis(u))

    # Her landings on counts 2 and 4, after the opening is reached: about 8 cm further out.
    for land in (2.0, 4.0):
        after = land + 0.5
        assert gap(wide, after) - gap(plain, after) == pytest.approx(0.08, abs=0.02)
    # Given back by the close (`open: 0`): she is wanted at the usual distance again. She gets
    # there on her next step with weight; places for the open embrace are content (SOLVER 14).
    end = plain.total_counts - 1e-6
    assert chest_at(wide.opens, end) == (0.0, 0.0)


def test_both_stand_upright_while_it_is_open():
    wide = opened(0.08)
    poses = sample(wide, MOTION)
    shut = embrace_shut(wide, poses.u)
    assert shut.min() == pytest.approx(0.0) and shut[0] == 1.0 and shut[-1] == 1.0
    out = shut < 1e-9
    assert np.abs(poses.leader.lean[out]).max() < 1e-9
    assert np.abs(poses.follower.lean[out]).max() < 1e-9


def test_open_is_his_and_bounded():
    assert RoleStep(action="hold", open=0.1).open == 0.1
    # SOLVER 20.11: the ceiling is 0.21 (the lessons' 48 to 56 cm on our 35), under it.
    assert RoleStep(action="hold", open=0.20).open == 0.20
    for bad in (
        {"foot": "LF", "action": "cross", "open": 0.05},
        {"action": "hold", "open": 0.21},
        {"action": "hold", "open": -0.01},
    ):
        with pytest.raises(ValueError):
            RoleStep(**bad)
    with pytest.raises(typer.Exit):
        _with_steps(LIB, ["forward_ochos.0.follower.open=0.05"])


def her_landings(lib, name: str) -> dict[int, float]:
    """Her landing feet from his pelvis, by the figure's own step index (the lead-in's steps
    come first in the solve, so its indices are not the figure's)."""
    couple = solve_figure(lib.figures[name], MOTION, strict=False, lib=lib)
    out = {}
    for rec in couple.follower.landings:
        s = couple.steps[rec.index]
        if s.figure == name and s.kind not in ("rest", "padding") and rec.target is not None:
            out[s.step_in_figure] = math.dist(rec.target, couple.leader.pelvis(rec.land))
    return out


def test_open_on_his_pivot_is_felt_on_that_step():
    # SOLVER 20.11, item 1: `open` is his on a pivot too, and the value set on a step moves her
    # landing of that same step. (The "two steps later" of the request was the lead-in's two
    # walking steps, which come first in the solve's numbering.)
    assert RoleStep(foot="RF", action="pivot", pivot={"degrees": -45}, open=0.1).open == 0.1
    before = her_landings(LIB, "molinete_right")
    for i in (2, 3, 4, 5, 6):
        lib = _with_steps(
            LIB,
            [f"molinete_right.{i}.leader.open=0.10", f"molinete_right.{i + 1}.leader.open=0.04"],
        )
        assert lib.figures["molinete_right"].steps[i].leader.action == "pivot"
        after = her_landings(lib, "molinete_right")
        assert after[i] - before[i] >= 0.04
        assert abs(after[i + 1] - before[i + 1]) < 0.02
        assert all(abs(after[j] - before[j]) < 1e-9 for j in before if j not in (i, i + 1))


def test_check_5_measures_the_pelvises_and_allows_56_cm_only_while_open():
    # SOLVER 20.11, check 5: 25 to 50 cm pelvis to pelvis with the embrace closed, 25 to 56
    # while an `open` is in force (the lessons' turn reaches 56). The 14.5 cm trial of 20.11
    # goes over 50 while open.
    lib = _with_steps(LIB, ["molinete_right.0.leader.open=0.145"])
    couple = solve_figure(lib.figures["molinete_right"], MOTION, strict=False, lib=lib)
    poses = sample(couple, MOTION)
    gap = pelvis_gap(poses.leader, poses.follower)
    assert 0.50 < gap.max() < 0.56
    assert open_in_force(couple, poses.u)[int(np.argmax(gap))] > 0.0

    def fives(c):
        return [f for f in check(c, poses, MOTION).failures if f.startswith("5 embrace")]

    assert fives(couple) == []
    couple.opens = []  # the same distances with the embrace closed: over 50 fails
    assert [f for f in fives(couple) if "pelvises" in f and "closed: 0.25 to 0.50" in f]


def test_her_places_refitted_bring_the_corrections_to_nothing_and_move_nothing():
    # `tango anim check --refit`: the places that take the corrections an opening makes away
    # (SOLVER 20.11, item 5 is written with them); her feet land where they did.
    from tango_sergeant.anim.output import poses_json
    from tango_sergeant.anim.solve import refit_places

    opened = ["molinete_right.0.leader.open=0.10"]
    lib = _with_steps(LIB, opened)
    couple = solve_figure(lib.figures["molinete_right"], MOTION, strict=False, lib=lib)
    places = refit_places(couple)
    assert max(was for *_, was in places) > 0.05
    fitted = _with_steps(
        LIB,
        opened
        + [f"{f}.{i}.follower.place={{x: {x:.4f}, y: {y:.4f}}}" for f, i, (x, y), _ in places],
    )
    again = solve_figure(fitted.figures["molinete_right"], MOTION, strict=False, lib=fitted)
    corrections = [r.correction for r in again.follower.landings if r.correction is not None]
    assert max(corrections) < 0.001
    assert poses_json(sample(again, MOTION)) == poses_json(sample(couple, MOTION))


def test_her_circle_round_his_turn_grows_with_the_opening():
    # SOLVER 20.11, item 5's measures: her seven steps round him in molinete_right.
    from tango_sergeant.anim.checks import her_circle

    found = []
    for amount in (0.04, 0.10):
        lib = _with_steps(LIB, [f"molinete_right.0.leader.open={amount}"])
        couple = solve_figure(lib.figures["molinete_right"], MOTION, strict=False, lib=lib)
        found.append(her_circle(couple, sample(couple, MOTION)))
    today, opened = found
    assert today["circle_steps"] == 7
    assert 0.35 < today["circle_from_him"] < 0.40 and 2.2 < today["circle_path"] < 2.6
    assert opened["circle_from_him"] > today["circle_from_him"] + 0.05
    assert opened["circle_path"] > today["circle_path"]
    couple = solve_figure(LIB.figures["forward_ochos"], MOTION, strict=False, lib=LIB)
    assert her_circle(couple, sample(couple, MOTION)) == {}


def test_the_embrace_closes_on_a_step_where_she_takes_weight():
    from tango_sergeant.choreo.validate import check_open

    def with_zero(index):
        lib = _with_steps(LIB, [f"forward_ochos.{index}.leader.open=0"])
        return [p.message for p in check_open(lib.figures["forward_ochos"])]

    assert with_zero(3) == []  # her fourth step takes weight
    assert len(with_zero(4)) == 1  # her last step is a pivot to face him
