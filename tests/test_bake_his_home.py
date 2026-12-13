"""His home on his map (SOLVER 17.10, 17.11, 17.20), taken out of the bake's source as
test_bake_hands.py does: the strict rule first, at every height; only when it finds none, the
best cell if it has room on one side."""

import ast
import math
from pathlib import Path

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")
CONSTANTS = (
    "CLEAR_TS",
    "HIS_T_MOST",
    "CLEAR_FAIL_DEPTH",
    "MAP_PHI_STEP",
    "MAP_T_COST",
    "HIS_HEIGHTS",
    "HIS_MAP_TS",
    "HIS_HOME_T_MOST",
)


def bake_functions(*wanted: str) -> dict:
    """The bake's functions ``wanted``, compiled with the constants they read."""
    tree = ast.parse(SOURCE)
    nodes = [
        n
        for n in tree.body
        if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in CONSTANTS for t in n.targets)
        or isinstance(n, ast.FunctionDef)
        and n.name in wanted
    ]
    names: dict = {"math": math}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


F = bake_functions("his_home_cell", "best_his_cell", "his_home_roomy", "his_home_by_height")
TS = F["HIS_MAP_TS"]
NPHI = 360 // F["MAP_PHI_STEP"]

# The two walks' maps at the bakes of e1fdfc0 (out/anim/<clip>.maps.txt), rows t -0.3 to +0.3,
# columns phi 0 to 345 by 15: '.' clear, 'u' her arm under his, 'h' her arm in his, else cm his
# limb in her. The rows not given are deep.
WALK_IN_RIGHT = {
    0.04: """
 6  6  6  7  6  5  8  8  7  6  5  2  u  u  u  u  u  u  u  u  8  7  6  5
 3  5  6  6  7  7  4  3  2  1  6  u  u  u  u  u  u  u  u  u  7  6  5  4
 3  2  4  6  6  7  7  7  7  u  u  u  u  u  u  u  u  u  u  6  5  5  4  4
 3  3  4  6  5  3  7  7  u  u  u  u  u  u  u  u  u  u  u  4  4  4  4  3
 4  4  4  4  4  4  4  4  4  u  u  u  u  u  u  u  u  u  4  4  4  4  4  4
 3  3  4  4  4  5  5  5  5  5  u  u  u  u  u  u  u  5  4  3  3  3  3  3
 5  5  5  5  5  5  5  5  5  6  u  u  u  u  u  u  5  5  5  5  5  5  5  5
""",
    0.0: """
 5  5  7  8  9  7 10 10  9  8  8  2  2  u  u  u  u  u  u  6  5  4  3  4
 3  4  5  7  8  7  5  4  3  3  7  7  u  u  u  u  u  u  7  6  5  3  2  2
 2  3  4  6  4  3  5  4  7  7  7  6  u  u  u  u  u  u  5  4  3  2  2  3
 2  2  3  5  7  2  3  3  2  2  3  u  u  u  u  u  u  5  4  3  2  2  1  1
 .  1  2  4  5  3  3  3  3  4  5  6  u  u  u  u  u  4  3  3  2  1  1  1
 2  2  2  2  4  6  2  3  4  5  6  7  8  u  u  u  4  3  2  2  2  2  2  2
 5  5  5  5  5  5  5  5  5  5  6  6  6  u  u  u  5  5  5  5  5  5  5  5
""",
    -0.04: """
 4  5  5  6  7  9 10 11 10 10 10  7  7  6  6  u  u  u  u  4  4  4  4  4
 3  4  4  5  6  8  9 10 10  7  7  7  6  6  u  u  u  u  5  4  2  3  3  3
 2  2  3  4  5  7  8  9  7  3  3  2  4  u  u  u  u  u  4  2  1  1  1  1
 1  1  2  3  5  7  8  9  3  3  2  3  5  u  u  u  u  4  2  1  .  .  .  .
 .  .  .  2  4  6  7  7  7  1  1  2  4  u  u  u  u  3  1  .  .  .  .  .
 2  2  2  2  3  2  3  4  5  5  2  2  3  5  u  u  u  2  2  2  2  2  2  2
 6  6  6  6  6  6  6  6  6  6  6  6  6  u  u  u  u  6  6  6  6  6  6  6
""",
    -0.08: """
 3  4  4  5  5  6  7  8  9 10 11 11  7  6  6  u  u  u  4  4  3  3  3  3
 1  2  3  3  4  5  6  7  9  9 10  7  6  6  5  u  u  u  3  2  1  1  1  1
 .  .  1  2  3  4  5  7  8  9  9  6  5  5  u  u  u  u  2  .  .  .  .  .
 .  .  .  1  3  3  5  7  8  8  5  5  3  4  u  u  u  3  1  .  .  .  .  .
 1  1  1  1  1  2  2  3  4  7  7  5  1  3  u  u  u  u  1  1  1  1  1  1
 .  .  .  .  .  3  3  3  4  5  4  2  1  3  u  u  u  2  .  .  .  .  .  .
 .  .  .  .  1  3  4  3  3  3  2  2  2  4  u  u  u  1  .  .  .  .  .  .
""",
    -0.12: """
 2  2  2  3  3  4  2  4  6  8  9  9  9  9  5  5  u  u  u  2  2  2  2  2
 1  1  1  1  2  2  4  4  4  7  8  8  8  8  4  u  u  u  u  1  1  1  1  1
 2  2  2  2  2  2  2  3  4  4  4  8  8  8  4  3  u  u  u  2  2  2  2  2
 2  2  2  2  2  2  2  2  3  4  3  4  7  7  3  3  u  u  u  2  2  2  2  2
 1  1  1  1  1  1  2  3  3  4  7  8  8  8  4  3  u  u  u  1  1  1  1  1
 .  .  .  .  .  1  2  3  3  4  6  6  6  4  3  u  u  u  3  .  .  .  .  .
 .  .  .  .  .  1  2  4  3  4  4  2  3  3  3  u  u  u  1  .  .  .  .  .
""",
}
# walk_in differs at -8 cm in the row t +0.1 (clear at phi 0 to 45 and 285 to 345) and a few
# cells elsewhere that do not touch the home.
WALK_IN = dict(WALK_IN_RIGHT)
WALK_IN[-0.08] = """
 3  4  4  5  5  6  7  9 10 10 11 11 11  6  6  u  u  u  5  4  3  3  3  3
 1  2  3  3  4  5  6  8  9 10 10  7  6  6  5  u  u  u  4  2  1  1  1  1
 .  .  1  2  3  4  5  7  8  9  9  6  5  5  u  u  u  u  2  .  .  .  .  .
 .  .  .  1  3  3  5  7  8  9  5  5  3  4  u  u  u  u  1  .  .  .  .  .
 .  .  .  .  1  3  2  3  4  7  7  5  4  2  u  u  u  u  1  .  .  .  .  .
 .  .  .  .  1  3  3  4  4  5  4  2  1  3  u  u  u  3  .  .  .  .  .  .
 .  .  .  .  1  3  4  3  3  3  2  2  2  4  u  u  u  1  .  .  .  .  .  .
"""


def cells_of(rows: dict) -> dict:
    """A map's cells, (his limb's depth in her, m; her arm's in him; her arm under his), from
    its printed marks."""
    first = min(range(len(TS)), key=lambda i: abs(TS[i] + 0.3))
    cells = {}
    for h in F["HIS_HEIGHTS"]:
        for i in range(len(TS)):
            for j in range(NPHI):
                cells[h, i, j] = (0.1, -0.01, False)
        for k, line in enumerate(rows[h].split("\n")[1:-1]):
            for j, mark in enumerate(line.split()):
                cells[h, first + k, j] = {
                    ".": (-0.01, -0.01, False),
                    "u": (-0.01, -0.01, True),
                    "h": (-0.01, 0.01, False),
                }.get(mark, (int(mark) / 100 if mark.isdigit() else 0.0, -0.01, False))
    return cells


def home(cells: dict) -> tuple | None:
    """As find_his_home takes it (17.21): the highest height with a home, each height by the
    strict rule and then by room on one side."""
    found = F["his_home_by_height"](cells, 0.0)
    return None if found is None else found[0]


def at(h: float, t: float, phi: int) -> tuple[float, int, int]:
    return h, min(range(len(TS)), key=lambda i: abs(TS[i] - t)), phi // F["MAP_PHI_STEP"]


def test_the_heights_are_tried_from_the_top():
    assert list(F["HIS_HEIGHTS"]) == sorted(F["HIS_HEIGHTS"], reverse=True)


def test_both_walks_take_the_same_home_4_cm_higher():
    # 17.21 B2: walk_in's strict home at -8 cm (17.20) gives way to the one-sided cell at -4.
    for rows in (WALK_IN, WALK_IN_RIGHT):
        cells = cells_of(rows)
        found, other = F["his_home_by_height"](cells, 0.0)
        assert found == at(-0.04, 0.0, 330)
        assert abs(TS[other] + 0.1) < 1e-9  # the row t -0.1 is not clear: room on one side


def test_a_strict_home_at_the_top_height_is_taken():
    cells = cells_of(WALK_IN)
    for t in (-0.1, 0.0, 0.1):
        for phi in (345, 0, 15):
            cells[at(0.0, t, phi)] = (-0.01, -0.01, False)
    assert F["his_home_by_height"](cells, 0.0) == (at(0.0, 0.0, 0), None)


def test_a_map_with_no_home_stops_the_bake():
    cells = {k: (0.01, -0.01, False) for k in cells_of(WALK_IN)}
    assert F["his_home_by_height"](cells, 0.0) is None


def test_walk_in_keeps_its_strict_cell_at_its_height():
    cells = cells_of(WALK_IN)
    assert F["his_home_cell"](cells, 0.0, (-0.08,)) == at(-0.08, 0.0, 0)


def test_walk_in_right_has_room_on_one_side_at_minus_8():
    cells = cells_of(WALK_IN_RIGHT)
    assert F["his_home_cell"](cells, 0.0, (-0.08,)) is None
    found, other = F["his_home_roomy"](cells, at(-0.08, 0.0, 0))
    assert found == at(-0.08, 0.0, 0)
    assert abs(TS[other] - 0.1) < 1e-9  # the row that failed, his hand 0.5 to 1.5 cm in her


def test_a_best_cell_without_room_on_a_side_gives_none():
    cells = cells_of(WALK_IN_RIGHT)
    roomy = F["his_home_roomy"]
    assert roomy(cells, at(-0.08, 0.0, 15)) is None  # neither row of t clear
    assert roomy(cells, at(-0.08, 0.0, 30)) is None  # its neighbour at phi 45 in her
    cells[at(-0.08, -0.1, 345)] = (0.01, -0.01, False)
    assert roomy(cells, at(-0.08, 0.0, 0)) is None  # the row t -0.1 now fails too
    assert home(cells) != at(-0.08, 0.0, 0)
