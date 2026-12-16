"""His resting right hand (SOLVER 17.22, 17.23), taken out of the bake's source as
test_bake_hands.py does: where it stays in one cell it is laid on its fingers (eight points, then
a shift and a pitch that put the lowest knuckle and the lowest fingertip just off her)."""

import ast
import math
from collections.abc import Callable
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
    # 20.13, item 15: read by hand_read, for the probe and the posed mesh alike
    assert 'palm = min(g for g, part in rows if "knuckle" in part)' in SOURCE
    assert 'hand_read(rows, FINGER_RADIUS[role], who == "his" and ON_FINGERS[0])' in SOURCE
    assert "HEEL_OFF_MOST = 0.03" in SOURCE


def test_his_hand_is_on_its_fingers_only_where_it_keeps_one_cell():
    """17.23: the walks keep one place and one swing; a turn moves one or the other."""
    stays = bake_functions("hand_stays")["hand_stays"]
    assert stays([0.0] * 5, [5.76] * 5)
    assert not stays([0.0, 0.0, -0.1, 0.0], [5.76] * 4)
    assert not stays([0.0] * 4, [5.76, 5.76, 6.02, 5.76])
    assert 'ON_FINGERS[0] = hand_stays(*paths["his"])' in SOURCE


def test_his_resting_wrist_bends_to_70_in_every_clip():
    """17.24 item 2: WRIST_REST for his right hand in every clip, laid on its fingers or by its
    wrist (17.23: only on its fingers); WRIST_BEND for the grip's two hands and her left."""
    most = bake_functions("wrist_most")["wrist_most"]
    assert math.degrees(most("leader", "right")) == pytest.approx(70.0)
    for role, side in (("leader", "left"), ("follower", "right"), ("follower", "left")):
        assert math.degrees(most(role, side)) == pytest.approx(55.0)
    assert "most = wrist_most(self.role, side)" in SOURCE
    assert "ON_FINGERS[0]" not in SOURCE.split("def wrist_most(")[1].split("\ndef ")[0]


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


def test_out_of_reach_his_hand_goes_on_round_to_her_flank():
    # SOLVER 20.11, item 2 (b): where his arm does not reach the place wished on her back, the
    # first place on along his track toward her left flank that it reaches; at the flank if
    # none does (and only then is the wrist pulled toward his elbow, off her back).
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if getattr(n, "name", "") == "first_in_reach")
    names: dict = {"Callable": Callable}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    first = names["first_in_reach"]

    def far(t):  # shoulder to wrist: 0.60 m at home, nearer toward the flank at t = 0.25
        return 0.60 - 0.4 * t

    assert first(far, 0.0, 0.25, 0.62) == 0.0  # in reach: where wished
    assert first(far, 0.0, 0.25, 0.545) == pytest.approx(0.1375, abs=1e-3)
    assert first(far, 0.0, 0.25, 0.45) == 0.25  # not even at the flank
    assert first(far, -0.4, 0.25, 0.80) == -0.4  # the back end, in reach
    assert first(far, -0.4, 0.25, 0.70) == pytest.approx(-0.25, abs=1e-3)  # on toward home
    assert "first_in_reach(" in SOURCE.split("def embrace(")[1]
    assert "def slide_on_back(" not in SOURCE


def test_the_neck_keeps_the_head_over_the_chest():
    # SOLVER 20.11, item 10: the lean over the closed lean (her hips out) carries the neck's base
    # forward of where the upper spine takes it; the neck tilts back so that the head comes back
    # by as much (the head turned forward as far, upright), and not at all without it.
    tree = ast.parse(SOURCE)
    nodes = [
        n
        for n in tree.body
        if (isinstance(n, ast.FunctionDef) and n.name == "neck_back")
        or (
            isinstance(n, ast.Assign)
            and any(getattr(t, "id", "") == "NECK_BACK_MOST" for t in n.targets)
        )
    ]
    names: dict = {"math": math}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    back = names["neck_back"]

    class V(tuple):
        def __sub__(self, o):
            return V(a - b for a, b in zip(self, o, strict=True))

        def dot(self, o):
            return sum(a * b for a, b in zip(self, o, strict=True))

    lean, out, neck = math.radians(13), math.radians(6), 0.10
    toward = V((1.0, 0.0, 0.0))
    beta = back(V((0.05, 0.0, 0.2)), V((0.02, 0.0, 0.2)), toward, lean, out, neck)
    # The neck's base 3 cm further on than the upper spine takes it, and the neck itself
    # leaning half of the out-share further: both come back.
    shift = 0.03 + neck * (math.sin(lean / 2) - math.sin((lean - out) / 2))
    assert neck * (math.sin(lean / 2) - math.sin(lean / 2 - beta)) == pytest.approx(shift)
    assert back(V((0.02, 0.0, 0.2)), V((0.02, 0.0, 0.2)), toward, lean, 0.0, neck) == 0.0
    huge = back(V((0.5, 0.0, 0.2)), V((0.0, 0.0, 0.2)), toward, lean, out, neck)
    assert huge == math.radians(40)
    body = SOURCE.split("def pose_body(")[1].split("\n    def ")[0]
    assert "neck_back(" in body
    # Upright: the out-share of what the head's turn leaves tilted is taken out, nothing in
    # the closed figures (out is 0 there).
    assert "stood_up(posed[NECK[1]], self.rest[NECK[1]], min(out / lean, 1.0))" in body
    assert body.index("if out > 1e-6:\n            # 20.11, item 10: the head") > 0


def test_finger_joints_left_inside_are_counted_as_keyed():
    # SOLVER 20.11, item 12 (17.24's): the warning counts each resting hand as keyed, the last
    # try of the last laying (and the second look's curl); the tries the last step lifted the
    # wrist out of are printed beside it, not warned of. 17.24's wrist (WRIST_REST in every
    # clip) laid more first tries with the knuckles in, so that count rose fifteenfold.
    after_lift = SOURCE.split("for _ in range(CLEAR_LIFTS + 1 + ELBOW_TRIES):")[1]
    assert "FINGERS_SHORT_KEPT[who, k] = list(me.short[ARMS[side]])  # as keyed" in after_lift
    second_look = SOURCE.split("def recheck_arm(")[1].split("\n        def ")[0]
    assert "FINGERS_SHORT_KEPT[who, k] = list(me.short[ARMS[side]])" in second_look
    assert "NOTE warn: finger joints still inside after opening 15 degrees as keyed" in SOURCE
    assert "NOTE warn: finger joints still inside after opening 15 degrees (the" not in SOURCE
    assert "WRIST_REST if (role, side) == RESTING_HIS else WRIST_BEND" in SOURCE
