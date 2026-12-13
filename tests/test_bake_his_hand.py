"""His resting right hand (SOLVER 17.22, 17.23), taken out of the bake's source as
test_bake_hands.py does: where it stays in one cell it is laid on its fingers (eight points, then
a shift and a pitch that put the lowest knuckle and the lowest fingertip just off her)."""

import ast
import math
from pathlib import Path

import pytest

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")
CONSTANTS = {"FINGERS", "WRIST_BEND", "WRIST_REST", "RESTING_HIS"}


def bake_functions(*wanted: str) -> dict:
    """The bake's functions ``wanted``, compiled with the constants they read."""
    tree = ast.parse(SOURCE)
    nodes = []
    for n in tree.body:
        if isinstance(n, ast.Assign):
            names = {t.id for t in n.targets if isinstance(t, ast.Name)}
            if names & CONSTANTS:
                nodes.append(n)
        elif isinstance(n, ast.FunctionDef) and n.name in wanted:
            nodes.append(n)
    names: dict = {"math": math}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


WANT = 0.009 + 0.0015  # his FINGER_RADIUS + FINGER_PRESS
REACH = [0.095, 0.10, 0.095, 0.08]  # knuckle to tip, index to little finger


def _after(knuckles, tips, reach, shift, pitch):
    return (
        [g + shift for g in knuckles],
        [g + shift + r * math.sin(pitch) for g, r in zip(tips, reach, strict=True)],
    )


def test_a_hand_with_its_fingers_in_her_is_lifted_and_pitched_up():
    """The walk's case: the heel's foot far below (it is not one of the eight), the knuckles
    0.3 cm in, the tips 0.5 cm in: the hand comes out by the knuckles, then the tips rise."""
    shift_pitch = bake_functions("hand_shift_pitch")["hand_shift_pitch"]
    knuckles = [-0.003, -0.002, -0.001, 0.0]
    tips = [-0.005, -0.004, -0.002, 0.001]
    shift, pitch = shift_pitch(knuckles, tips, REACH, WANT)
    assert shift == pytest.approx(WANT + 0.003)
    assert pitch > 0
    k, t = _after(knuckles, tips, REACH, shift, pitch)
    assert min(k) == pytest.approx(WANT)
    assert min(t) == pytest.approx(WANT, abs=1e-9)


def test_tips_standing_off_her_pitch_the_hand_down():
    """A back that falls away under the fingers: the tips come down to her."""
    shift_pitch = bake_functions("hand_shift_pitch")["hand_shift_pitch"]
    knuckles = [WANT, WANT + 0.001, WANT + 0.002, WANT + 0.002]
    tips = [0.03, 0.025, 0.028, 0.035]
    shift, pitch = shift_pitch(knuckles, tips, REACH, WANT)
    assert shift == pytest.approx(0.0)
    assert pitch < 0
    _, t = _after(knuckles, tips, REACH, shift, pitch)
    assert min(t) == pytest.approx(WANT, abs=1e-9)


def test_the_lowest_tip_is_the_one_set_not_every_tip():
    shift_pitch = bake_functions("hand_shift_pitch")["hand_shift_pitch"]
    knuckles = [WANT] * 4
    tips = [WANT, WANT + 0.004, WANT + 0.006, WANT + 0.01]
    shift, pitch = shift_pitch(knuckles, tips, REACH, WANT)
    assert shift == pytest.approx(0.0) and pitch == pytest.approx(0.0, abs=1e-9)


def test_the_pitch_is_bounded():
    shift_pitch = bake_functions("hand_shift_pitch")["hand_shift_pitch"]
    _, up = shift_pitch([WANT] * 4, [-1.0] * 4, REACH, WANT)
    _, down = shift_pitch([WANT] * 4, [1.0] * 4, REACH, WANT)
    assert math.degrees(up) == pytest.approx(60.0) and math.degrees(down) == pytest.approx(-60.0)


def test_his_hand_is_laid_on_eight_points_in_both_layings_and_read_at_the_knuckles():
    assert "return nine_points(me, side, wrist, palm, fingers)[1:]" in SOURCE
    assert "want = FINGER_RADIUS[me.role] + FINGER_PRESS" in SOURCE
    assert "LAY_FINGERS_TRIES = 2" in SOURCE
    assert SOURCE.count("wrist, palm, fingers = lay_on_fingers(") == 2
    assert SOURCE.count('who == "his" and ON_FINGERS[0]:  # 17.22: laid on its fingers') == 2
    assert 'palm = min(r[0] for r in hand if "knuckle" in r[1])' in SOURCE
    assert "HEEL_OFF_MOST = 0.03" in SOURCE


def test_his_hand_is_on_its_fingers_only_where_it_keeps_one_cell():
    """17.23: the walks keep one place and one swing; a turn moves one or the other."""
    stays = bake_functions("hand_stays")["hand_stays"]
    assert stays([0.0] * 5, [5.76] * 5)
    assert not stays([0.0, 0.0, -0.1, 0.0], [5.76] * 4)
    assert not stays([0.0] * 4, [5.76, 5.76, 6.02, 5.76])
    assert 'ON_FINGERS[0] = hand_stays(*paths["his"])' in SOURCE


def test_his_resting_wrist_bends_to_70_only_on_its_fingers():
    """17.23: WRIST_REST for his right hand where it is laid on its fingers; WRIST_BEND for it
    in a clip where it travels, and for the grip's two hands and her left in every clip."""
    most = bake_functions("wrist_most")["wrist_most"]
    assert math.degrees(most("leader", "right", True)) == pytest.approx(70.0)
    assert math.degrees(most("leader", "right", False)) == pytest.approx(55.0)
    for role, side in (("leader", "left"), ("follower", "right"), ("follower", "left")):
        assert math.degrees(most(role, side, True)) == pytest.approx(55.0)
    assert "most = wrist_most(self.role, side, ON_FINGERS[0])" in SOURCE


CAPSULES = [f"palm {i}" for i in range(4)] + [
    f"{f} {j}" for f in ("index", "middle", "ring", "pinky", "thumb") for j in (1, 2, 3)
]


def test_a_hand_without_some_fingers():
    """17.23: his forefinger closes on her hand less her four fingers, they on his less it."""
    without = bake_functions("without_fingers")["without_fingers"]
    assert without(CAPSULES, ("index",)) == CAPSULES[:4] + CAPSULES[7:]
    four = without(CAPSULES, ("index", "middle", "ring", "pinky"))
    assert four == CAPSULES[:4] + ["thumb 1", "thumb 2", "thumb 3"]


def test_only_her_fingers_and_his_forefinger_close_past_each_other():
    crossed = bake_functions("grip_crossed")["grip_crossed"]
    pairs = {
        (hers, his)
        for i, hers in enumerate(CAPSULES)
        for j, his in enumerate(CAPSULES)
        if crossed(i, j)
    }
    assert len(pairs) == 12 * 3
    assert all(his.startswith("index") for _, his in pairs)
    assert not any(hers.startswith(("palm", "thumb")) for hers, _ in pairs)
    assert "if grip_crossed(i, j):  # 17.23: reported, not GRIP_IN" in SOURCE
