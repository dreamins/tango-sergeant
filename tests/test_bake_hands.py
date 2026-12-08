"""A resting hand stays where it rests on the partner (the owner: his hand stroked her back, her
hand went inside him). The bake runs inside Blender, so its pure parts are taken from its
source here; the real bake is checked when Blender is present (`pytest -m blender`)."""

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from tango_sergeant.anim import blender_run

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")


def constant(name: str) -> float:
    found = re.search(rf"^{name} = ([0-9.]+)", SOURCE, re.M)
    assert found, name
    return float(found.group(1))


def bake_function(name: str):
    """A function of bake.py, compiled on its own with the bake's constants it reads."""
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    names = {"HAND_SWING": constant("HAND_SWING"), "Vector": object}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names[name]


def path(along: list[float]):
    """A hand's path on the partner's back, a sample every tenth of a count."""
    return [(k / 10, SimpleNamespace(x=0.0, y=y)) for k, y in enumerate(along)]


def test_a_hand_that_rests_has_no_swings():
    moves = bake_function("hand_moves")
    along, across, swings = moves(path([0.0, 0.004, 0.002, 0.006, 0.003]))
    assert swings == [] and along < 0.01 and across == 0.0


def test_a_hand_stroking_up_and_down_her_back_is_caught():
    moves = bake_function("hand_moves")
    stroke = [0.0, 0.015, 0.03, 0.015, 0.0, 0.015, 0.03, 0.015, 0.0]
    along, _, swings = moves(path(stroke))
    assert along == pytest.approx(0.03)
    assert len(swings) == 3 > constant("HAND_SWINGS")


def test_a_hand_that_slides_once_is_not_a_stroke():
    moves = bake_function("hand_moves")
    _, _, swings = moves(path([0.0, 0.01, 0.02, 0.03, 0.03, 0.03]))
    assert swings == []


def test_resting_hands_are_pinned_to_the_partner_and_held_for_the_clip():
    """Their places are set on the partner's body (not from a level frame and the world's up,
    which let her lean move his hand), and the bake's moves of a hand are one per clip (moved
    frame by frame, his hand went 30 degrees round her back and back again)."""
    assert re.search(r'^HAND_KEYS = \("lift", "wrap"\)$', SOURCE, re.M)
    assert "smooth[key_] = [held[key_]] * n" in SOURCE
    assert "spot = round_her(foll.on_body(" in SOURCE
    assert "top = lead.shoulder_top(lp)" in SOURCE
    assert SOURCE.count("onto_surface(") == 3  # defined once, used for both hands


def test_the_worst_still_is_asked_of_blender_and_named(monkeypatch, tmp_path):
    seen = {}
    (tmp_path / "characters.blend").write_bytes(b"")
    monkeypatch.setattr(blender_run, "characters_dir", lambda: tmp_path)
    monkeypatch.setattr(blender_run, "find_blender", lambda: tmp_path / "blender")
    monkeypatch.setattr(blender_run, "frozen_scripts", lambda: tmp_path)
    monkeypatch.setattr(blender_run, "_run", lambda exe, args: seen.setdefault("args", args) and "")
    files = blender_run.bake(
        tmp_path / "x.poses.json", tmp_path / "x", mp4=False, view="embrace", worst_still=True
    )
    args = seen["args"]
    assert "--worst-still" in args and args[args.index("--view") + 1] == "embrace"
    assert "--stills" not in args
    assert [f.name for f in files] == ["x.embrace.worst.png"]


def _blender() -> bool:
    try:
        blender_run.find_blender()
        return (blender_run.characters_dir() / "characters.blend").exists()
    except Exception:
        return False


@pytest.mark.blender
@pytest.mark.skipif(not _blender(), reason="needs Blender and the characters")
@pytest.mark.parametrize("figure", ["cruzada", "travelling_back_ochos"])
def test_baked_resting_hands_stay_on_the_partner(figure):
    from typer.testing import CliRunner

    from tango_sergeant.cli import app

    result = CliRunner().invoke(
        app, ["anim", "render", figure, "--no-mp4", "--tag", "pytest_hands"]
    )
    try:
        out = result.output
        moves = re.findall(
            r"(leader|follower) hand on the back moves: ([\d.]+) cm along the spine, "
            r"[\d.]+ cm across; (\d+) swings",
            out,
        )
        depths = re.findall(
            r"(leader|follower) hand on the back: fingertip deepest into it ([\d.]+)", out
        )
        assert len(moves) == 2 and len(depths) == 2, out[-2000:]
        for role, along, swings in moves:
            assert float(along) <= constant("HAND_RANGE") * 100, (role, along)
            assert int(swings) <= constant("HAND_SWINGS"), (role, swings)
        for role, depth in depths:
            # Before the fix her fingers were 7 cm inside him.
            assert float(depth) <= 3.0, (role, depth)
    finally:
        for f in blender_run.anim_out().glob(f"{figure}-pytest_hands.*"):
            f.unlink()
