"""The joined hands' candidates (SOLVER 17.15, 17.21 A1 and A2), taken out of the bake's source
as test_bake_hands.py does: his hand a shelf, not a wall, and one candidate a clip."""

import ast
import collections
import math
from pathlib import Path

import pytest

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")
CONSTANTS = {
    "GRIP_TILT_LEAST",
    "GRIP_YAW_MOST",
    "GRIP_TILT_WISH",
    "GRIP_SHELF_MOST",
    "GRIP_ROLL_MOST",
    "GRIP_HALF",
}


def bake_functions(*wanted: str) -> dict:
    """The bake's functions ``wanted``, compiled with the grip's constants."""
    tree = ast.parse(SOURCE)
    nodes = []
    for n in tree.body:
        if isinstance(n, ast.Assign):
            names = {
                e.id
                for t in n.targets
                for e in (t.elts if isinstance(t, ast.Tuple) else [t])
                if isinstance(e, ast.Name)
            }
            if names & CONSTANTS:
                nodes.append(n)
        elif isinstance(n, ast.FunctionDef) and n.name in wanted:
            nodes.append(n)
    names: dict = {"math": math, "collections": collections}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


F = bake_functions("grip_candidates", "grip_near", "grip_dirs", "grip_choice")
ACROSS, UP, RIGHT = (1.0, 0.0, 0.0), (0.0, 0.0, 1.0), (0.0, -1.0, 0.0)


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _deg(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(a, b)))))


def test_the_candidates_are_the_plane_the_tilt_the_shelf_and_the_roll():
    cands = F["grip_candidates"]()
    assert len(cands) == 7 * 7 * 4 * 9
    assert {c[2] for c in cands} == {0, 15, 30, 45}
    assert {c[3] for c in cands} == set(range(-60, 61, 15))
    assert min(cands, key=F["grip_near"]) == (0, 90, 30, 0)  # the wish (20.13 item 25: 90)
    # shelf and roll weigh half: 15 of shelf costs what 7.5 of tilt does
    assert F["grip_near"]((0, 90, 45, 0)) == pytest.approx(7.5)
    assert F["grip_near"]((0, 85, 30, 15)) == pytest.approx(12.5)


def test_a_wall_at_no_shelf_and_no_roll():
    normal, his, toward, hers = F["grip_dirs"](ACROSS, UP, RIGHT, (0, 75, 0, 0))
    assert normal == pytest.approx(ACROSS)
    assert his == pytest.approx(UP)
    assert toward == pytest.approx(RIGHT)
    assert _deg(hers, his) == pytest.approx(75.0)
    assert _deg(hers, toward) == pytest.approx(15.0)


def test_the_shelf_lifts_his_palm_and_tips_his_fingers_back():
    normal, his, _, _ = F["grip_dirs"](ACROSS, UP, RIGHT, (0, 75, 30, 0))
    assert _deg(normal, UP) == pytest.approx(60.0)  # the palm 30 above level, toward her
    assert normal[0] > 0
    assert _dot(normal, his) == pytest.approx(0.0, abs=1e-12)
    assert _deg(his, UP) == pytest.approx(30.0)
    assert his[0] < 0  # the fingers lean back toward him


def test_the_roll_turns_his_fingers_about_his_palms_normal():
    normal0, his0, _, _ = F["grip_dirs"](ACROSS, UP, RIGHT, (0, 75, 30, 0))
    normal, his, toward, hers = F["grip_dirs"](ACROSS, UP, RIGHT, (0, 75, 30, 45))
    assert normal == pytest.approx(normal0)
    assert _deg(his, his0) == pytest.approx(45.0)
    assert _dot(his, normal) == pytest.approx(0.0, abs=1e-12)
    assert _dot(toward, normal) == pytest.approx(0.0, abs=1e-12)
    assert _dot(hers, normal) == pytest.approx(0.0, abs=1e-12)
    assert _deg(hers, his) == pytest.approx(75.0)


def test_one_candidate_a_clip_the_free_one_taken_most_often():
    a, b, c = (0, 75, 30, 0), (0, 75, 15, 0), (10, 70, 30, 15)
    samples = [{a: 0.1, b: 0.0, c: 0.0}] * 3 + [{a: 0.0, b: 0.0, c: 0.0}] * 2
    kept, free, most, taken = F["grip_choice"](samples)
    # a is the wish but has excess in three samples; b is taken there (nearer than c)
    assert kept == b and free == 5 and most == 0.0 and taken == 2


def test_with_no_free_candidate_the_least_excess_over_the_clip():
    a, b = (0, 75, 30, 0), (0, 60, 0, 0)
    samples = [{a: 0.3, b: 0.0}, {a: 0.0, b: 0.2}, {a: 0.0, b: 0.2}]
    kept, free, most, _ = F["grip_choice"](samples)
    assert kept == a and free == 2 and most == pytest.approx(0.3)


def test_the_bake_keeps_one_candidate_and_no_hold_filter():
    assert "kept, free, most, taken = grip_choice(excess)" in SOURCE
    assert 'GRIP_KEPT["choice"],' in SOURCE
    assert "carry.update(" not in SOURCE
