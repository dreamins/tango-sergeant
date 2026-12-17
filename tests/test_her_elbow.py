"""SOLVER 20.13, item 23: her left elbow comes down. The bake runs inside Blender, so its pure
parts are taken from its source here (as test_bake_hands.py)."""

import ast
import math
import re
from pathlib import Path

from tango_sergeant.anim import contacts

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")


def constant(name: str) -> float:
    found = re.search(rf"^{name} = ([-0-9.]+)", SOURCE, re.M)
    assert found, name
    return float(found.group(1))


def bake_functions(*fns: str, **names) -> dict:
    tree = ast.parse(SOURCE)
    for fn in fns:
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names


def test_her_elbow_is_read_from_her_joints():
    read = bake_functions("elbow_reading", math=math)["elbow_reading"]
    shoulder, his = (0.0, 0.0, 1.40), (0.30, 0.0, 1.46)
    # The owner's complaint: the elbow 18 cm over her shoulder, the forearm falling to the hand.
    down, hers, his_, rise = read(shoulder, (0.20, 0.10, 1.58), (0.30, 0.25, 1.52), his)
    assert 120 < down < 140 and math.isclose(hers, 0.18) and math.isclose(his_, 0.12)
    assert rise < -10
    # The lesson's: the elbow under her shoulder, the forearm rising to the hand.
    down, hers, _, rise = read(shoulder, (0.15, 0.20, 1.32), (0.30, 0.35, 1.40), his)
    assert down < 90 and hers < 0 and rise > 10
    # Hanging straight down: 0 degrees.
    assert math.isclose(read(shoulder, (0.0, 0.0, 1.1), (0.0, 0.0, 0.8), his)[0], 0.0)


def test_her_elbow_summed_up_per_clip():
    fns = bake_functions(
        "elbow_summary", ELBOW_KEYS=("upper", "above_hers", "above_his", "forearm")
    )
    readings = [(-2.0, (99.0, 0.04, -0.02, 21.0)), (1.0, (110.0, 0.08, 0.01, 5.0))]
    s = fns["elbow_summary"](readings)
    assert s["above_hers"] == {
        "least": 4.0,
        "mean": 6.0,
        "most": 8.0,
        "most_at": 1.0,
        "square": 4.0,
    }
    assert s["upper"]["square"] == 99.0 and s["forearm"]["least"] == 5.0
    assert fns["elbow_summary"]([]) == {}
    assert constant("HER_ELBOW_HIGH") == 0.06


def test_contacts_has_her_elbow_column():
    cell = contacts.elbow_cell(
        {
            "above_hers": {"most": 3.5, "most_at": 1.2},
            "upper": {"most": 100.0},
            "forearm": {"least": 19.0},
        }
    )
    assert cell == "+3.5 cm @ 1.20 (upper 100 deg, forearm +19 deg)"
    assert contacts.elbow_cell(None) == "-"
    assert contacts.HEAD.endswith("| her elbow |")
