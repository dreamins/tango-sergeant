"""SOLVER 14: the leader opens the embrace for a large pivot (`open`)."""

import math

import numpy as np
import pytest
import typer

from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import embrace_shut, sample
from tango_sergeant.anim.solve import chest_at, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import RoleStep
from tango_sergeant.cli import _with_steps

MOTION = load_motion()
LIB = load_library()


def opened(amount: float):
    # The figure's own openings (steps 0 to 2, a different amount on each side of him since
    # SOLVER 18.7) are all set to the one amount.
    lib = _with_steps(
        LIB,
        [f"forward_ochos.{i}.leader.open={amount}" for i in range(3)]
        + ["forward_ochos.4.leader.open=0"],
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
    for bad in (
        {"foot": "LF", "action": "cross", "open": 0.05},
        {"action": "hold", "open": 0.15},
        {"action": "hold", "open": -0.01},
    ):
        with pytest.raises(ValueError):
            RoleStep(**bad)
    with pytest.raises(typer.Exit):
        _with_steps(LIB, ["forward_ochos.0.follower.open=0.05"])


def test_the_embrace_closes_on_a_step_where_she_takes_weight():
    from tango_sergeant.choreo.validate import check_open

    def with_zero(index):
        lib = _with_steps(LIB, [f"forward_ochos.{index}.leader.open=0"])
        return [p.message for p in check_open(lib.figures["forward_ochos"])]

    assert with_zero(3) == []  # her fourth step takes weight
    assert len(with_zero(4)) == 1  # her last step is a pivot to face him
