"""SOLVER 15: a step's own length (`stride`), a factor on its default place."""

import math

import pytest

from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.solve import solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import RoleStep
from tango_sergeant.cli import _with_steps

MOTION = load_motion()
LIB = load_library()


def first_landing(lib, figure: str, role: str):
    couple = solve_figure(lib.figures[figure], MOTION, strict=False, lib=lib)
    # The figure's own first step: a lead-in's steps come before it (SOLVER 16).
    return next(
        r
        for r in couple.dancer(role).landings
        if r.nominal is not None and couple.steps[r.index].kind == "content"
    )


@pytest.mark.parametrize("figure", ["walk_in", "cruzada"])
def test_a_longer_stride_lands_further_along_the_step(figure):
    def at(stride: float):
        lib = _with_steps(
            LIB, [f"{figure}.0.leader.stride={stride}", f"{figure}.0.follower.stride={stride}"]
        )
        return first_landing(lib, figure, "leader")

    plain, wide = at(1.0), at(1.2)
    # The same step a fifth longer: the landing moves on by a fifth of the default stride,
    # whatever the lane adds sideways (cruzada's first step is outside partner).
    step = MOTION.steps.stride["S"]
    moved = math.dist(wide.nominal, plain.nominal)
    assert 0.1 * step < moved < 0.3 * step


def test_stride_one_changes_nothing():
    plain = first_landing(LIB, "walk_in", "leader")  # a figure whose first step has no stride
    lib = _with_steps(LIB, ["walk_in.0.leader.stride=1.0", "walk_in.0.follower.stride=1.0"])
    assert first_landing(lib, "walk_in", "leader").nominal == pytest.approx(plain.nominal)


def test_stride_is_bounded_and_only_on_travelling_steps():
    assert RoleStep(foot="LF", action="fwd", stride=1.2).stride == 1.2
    for bad in (
        {"foot": "LF", "action": "fwd", "stride": 1.6},
        {"foot": "LF", "action": "fwd", "stride": 0.4},
        {"foot": "LF", "action": "close", "stride": 1.2},
        {"foot": "LF", "action": "fwd", "stride": 1.2, "place": {"x": 0.4, "y": 0.0}},
    ):
        with pytest.raises(ValueError):
            RoleStep(**bad)
