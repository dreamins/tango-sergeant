"""SOLVER 18.4: the free foot's way past the standing foot (solve.detour, beside, goes_over)."""

import math

import pytest

from tango_sergeant.anim import solve as S
from tango_sergeant.anim.solve import CLEAR_SIDE, beside, detour, goes_over

FWD = (math.cos(0.4), math.sin(0.4))


def _frame(v):
    return S._frame(v, FWD)


def _world(x, y):
    left = (-FWD[1], FWD[0])
    return (FWD[0] * x + left[0] * y, FWD[1] * x + left[1] * y)


def _inside(v):
    x, y = _frame(v)
    return -S.CLEAR_BEHIND + 1e-4 < x < S.CLEAR_AHEAD - 1e-4 and abs(y) < CLEAR_SIDE - 1e-4


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ((-0.01, 0.11), (-0.43, -0.07)),  # and back across behind
        ((-0.01, -0.125), (-0.39, 0.13)),  # back cross from collected
        ((-0.40, -0.04), (-0.01, 0.11)),  # forward ocho: from behind, in to the tuck
    ],
)
def test_the_way_round_never_goes_through_the_standing_shoe(a, b):
    a, b = _world(*a), _world(*b)
    assert detour(a, b, FWD, 0.0) == pytest.approx(a)
    assert detour(a, b, FWD, 1.0) == pytest.approx(b)
    for k in range(101):
        assert not _inside(detour(a, b, FWD, k / 100)), k


def test_a_way_that_misses_the_shoe_is_left_to_the_caller():
    assert detour(_world(-0.01, 0.125), _world(0.5, 0.13), FWD, 0.5) is None
    assert not goes_over(_world(-0.01, 0.125), _world(0.5, 0.13), FWD)


def test_in_front_of_the_toes_it_goes_over_not_round():
    for a, b in (
        ((-0.01, -0.125), (0.095, 0.10)),  # into a forward cross
        ((0.41, -0.06), (-0.01, 0.11)),  # back ocho: from in front to the tuck
    ):
        assert detour(_world(*a), _world(*b), FWD, 0.5) is None
        assert goes_over(_world(*a), _world(*b), FWD)


def test_collected_is_beside_the_shoe_and_a_tuck_is_where_it_is_asked():
    x, y = _frame(beside(_world(-0.10, 0.08), FWD, 1))
    assert (x, y) == pytest.approx((-0.10, CLEAR_SIDE))
    x, y = _frame(beside(_world(-0.02, -0.2), FWD, -1, 0.11))
    assert (x, y) == pytest.approx((-0.02, -0.11))
