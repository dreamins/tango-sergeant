"""SOLVER 13.8: an arm never flips between samples. Her forearm turned 179 degrees and his hand
89 in one sample of forward_ochos: the palm's roll wrapped past half a turn, and the rules that
place a resting hand switched. The bake runs inside Blender, so its pure parts are taken from
its source here; the real bake's clips are held to the publish gate's 45 degrees."""

import ast
import math
from pathlib import Path

import pytest

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")


def bake_functions(*names: str) -> dict:
    tree = ast.parse(SOURCE)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    scope = {"math": math, "ROLL_MAX": math.radians(210), "Matrix": object, "Vector": object}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), scope)
    return scope


F = bake_functions("nearest_roll", "limit_shift", "limit_turn")


def test_the_roll_takes_the_turn_nearest_the_last_one_past_half_a_turn():
    roll = F["nearest_roll"]
    # Wished -179 after +179: the nearest turn is +181, not 358 degrees back.
    assert math.degrees(roll(math.radians(-179), math.radians(179))) == pytest.approx(181)
    assert roll(0.3, None) == 0.3


def test_the_roll_never_goes_past_its_limit():
    roll = F["nearest_roll"]
    assert math.degrees(roll(math.radians(-100), math.radians(205))) == pytest.approx(210)


def test_a_hand_target_moves_at_most_its_step():
    shift = F["limit_shift"]
    assert shift((0, 0, 0), (0.01, 0, 0), 0.03) == (0.01, 0, 0)
    moved = shift((0, 0, 0), (0.1, 0, 0), 0.03)
    assert moved == pytest.approx((0.03, 0, 0))


@pytest.mark.parametrize("towards", [(0, 1, 0), (0, -1, 0.0001), (-1, 0, 0)])
def test_a_palm_turns_at_most_its_step_even_toward_the_opposite(towards):
    turn = F["limit_turn"]
    out = turn((1, 0, 0), towards, math.radians(20))
    assert math.sqrt(sum(c * c for c in out)) == pytest.approx(1)
    assert math.degrees(math.acos(out[0])) == pytest.approx(20, abs=1e-6)


def test_a_small_turn_is_kept_whole():
    turn = F["limit_turn"]
    out = turn((1, 0, 0), (math.cos(0.1), math.sin(0.1), 0), math.radians(20))
    assert out == pytest.approx((math.cos(0.1), math.sin(0.1), 0))
