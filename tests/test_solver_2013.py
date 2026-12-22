"""SOLVER 20.13: item 3, his hand's place moves along his track before his wrist turns; item 4,
her hand keeps one place while the embrace is open. The bake runs inside Blender, so its pure
parts are taken from its source here (as test_bake_hands.py)."""

import ast
import math
import re
from pathlib import Path

import numpy as np

BAKE = Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
SOURCE = BAKE.read_text(encoding="utf-8")


def constant(name: str) -> float:
    found = re.search(rf"^{name} = ([-0-9.]+)", SOURCE, re.M)
    assert found, name
    return float(found.group(1))


def bake_functions(*fns: str) -> dict:
    tree = ast.parse(SOURCE)
    names: dict = {}
    for fn in fns:
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names


def test_turned_samples_in_runs():
    runs = bake_functions("sample_runs")["sample_runs"]
    assert runs([3, 4, 5, 9, 20, 21], 4) == [[3, 4, 5, 9], [20, 21]]
    assert runs([], 4) == []


def test_the_places_tried_toward_her_side_first():
    """Along his track, never past HIS_T_MOST (17.17) nor the back end; each way nearest first."""
    places = bake_functions("place_candidates")["place_candidates"]
    assert places(0.0, 0.1, -1.0, 0.2)[:5] == [0.1, 0.2, -0.1, -0.2, -0.3]
    got = places(0.2, 0.1, -1.0, 0.2)  # at her side's end: only back
    assert got[:3] == [0.1, 0.0, -0.1] and got[-1] == -1.0 and max(got) <= 0.2
    assert len(places(-0.03, 0.1, -1.0, 0.2)) == 11  # 0.07, 0.17 and nine toward the back


def test_the_fingertip_off_as_contacts_reads_it():
    """The furthest fingertip but the thumb's, while the palm is on; on its fingers, the palm is
    read at the knuckles."""
    off = bake_functions("tip_off")["tip_off"]
    rows = [(0.01, "wrist"), (0.03, "index knuckle"), (0.05, "index tip"), (0.09, "thumb tip")]
    assert abs(off(rows, 0.01, False, 0.02) - 0.06) < 1e-9
    assert off(rows, 0.01, True, 0.02) is None  # the knuckles 3 cm off: the palm is off
    assert off([(0.03, "wrist"), (0.0, "middle tip")], 0.01, False, 0.02) is None


def test_each_run_tries_the_next_place_while_its_wrist_turns_or_its_tip_is_off():
    fns = bake_functions("run_states", "runs_scored", "runs_next", "elbow_may")
    fns["ELBOW_WINS_BY"] = int(constant("ELBOW_WINS_BY"))
    alone = fns["run_states"](False, 2)
    assert alone == [("alone", -1), ("alone", 0), ("alone", 1)]  # item 3 alone, as before
    run_a = {"lo": 10, "hi": 14, "at": 0, "states": alone, "scores": {}, "places": [0.1, -0.1]}
    run_b = {"lo": 40, "hi": 41, "at": 0, "states": alone, "scores": {}, "places": [0.1, -0.1]}
    runs = [run_a, run_b]
    # At the table's places: both turn; a sample near neither is told apart.
    tips = {12: 0.02, 40: 0.08}
    outside = fns["runs_scored"](runs, [8, 11, 12, 41, 70], tips, 3, 0.03)
    assert outside == [70] and run_a["scores"] == {("alone", -1): (3, 0.02)}
    assert not run_a["done"]
    assert fns["runs_next"](runs, 0.005) and run_a["at"] == 1 and run_b["at"] == 1
    # At the next places: a no longer turns, its tip within 3 cm, and is done; b no longer turns
    # but its fingertip is 5 cm off, and it goes on.
    fns["runs_scored"](runs, [], {12: 0.01, 40: 0.05}, 3, 0.03)
    assert run_a["done"] and not run_b["done"] and run_b["scores"]["alone", 0] == (0, 0.05)
    assert fns["runs_next"](runs, 0.005) and run_a["at"] == 1 and run_b["at"] == 2
    # b has no place left: each run at its best, once: a where it stopped; b where it did not
    # turn, its tip 5 cm off.
    fns["runs_scored"](runs, [41], {40: 0.01}, 3, 0.03)
    assert fns["runs_next"](runs, 0.005) and run_a["at"] == 1 and run_b["at"] == 1
    assert not fns["runs_next"](runs, 0.005)
    # Tips as near as 5 mm count as equal: the first tried wins.
    scores = {("alone", -1): (0, 0.051), ("alone", 0): (0, 0.049)}
    run_c = {"lo": 0, "hi": 0, "at": 1, "states": alone[:2], "places": [0.1], "scores": scores}
    run_c["done"] = True
    assert fns["runs_next"]([run_c], 0.005) and run_c["at"] == 0


def test_each_run_keeps_the_way_that_leaves_fewer_samples_turned():
    """Item 17: a run his elbow would swing for is laid with his elbow first (at the table's
    place, then item 3's), then with item 3's places alone; it keeps the way with fewer samples
    turned, then the fingertip nearer, then item 3 alone. The elbow is given near the runs that
    are laid with it, and nowhere else."""
    fns = bake_functions(
        "run_states",
        "runs_scored",
        "runs_next",
        "run_elbow",
        "elbow_needs",
        "state_text",
        "elbow_may",
        "way_best",
        "elbow_kept",
    )
    fns["ELBOW_WINS_BY"] = int(constant("ELBOW_WINS_BY"))
    fns["TIP_EQUAL"] = constant("TIP_EQUAL")
    fns["math"] = math
    states = fns["run_states"](True, 2)
    assert states == [
        ("alone", -1),
        ("elbow", -1),
        ("alone", 0),
        ("elbow", 0),
        ("alone", 1),
        ("elbow", 1),
    ]
    first = {
        11: (0.2, 1.3, 1.2, 0.5, []),
        12: (0.0, 1.3, 1.3, 0.5, []),
        40: (-0.1, 1.3, 1.2, 0, []),
    }
    assert fns["run_elbow"](10, 14, 2, first) == [11]
    assert fns["run_elbow"](30, 33, 2, first) == []
    run = {"lo": 10, "hi": 14, "at": 0, "states": states, "scores": {}, "places": [0.1, -0.1]}
    other = {"lo": 40, "hi": 40, "at": 0, "states": states[:1], "scores": {}, "places": [0.1]}
    turned_per_try = [[11, 12, 13], [11], [11, 12], [11], []]  # alone -0.1 clears it
    for k, turned in enumerate(turned_per_try):
        fns["runs_scored"]([run], turned, {12: 0.02}, 2, 0.03)
        need = fns["elbow_needs"]([run, other], 2, first, 50)
        laid_with_elbow = run["states"][run["at"]][0] == "elbow"
        assert need[11] == (0.2 if laid_with_elbow else 0.0) and need[12] == need[40] == 0.0
        moved = fns["runs_next"]([run], 0.005)
        if k < 4:
            assert moved and run["at"] == k + 1  # each way in turn: the elbow way never done
        if k == 4:
            assert run["done"] and not moved and run["at"] == 4  # done at alone -0.1: kept
    assert not fns["runs_next"]([run], 0.005)
    assert fns["state_text"](run, ("elbow", 1)) == "elbow -0.1"
    assert fns["state_text"](run, ("alone", -1)) == "table"
    # Equal samples turned and fingertips: item 3 alone.
    tie = {"lo": 0, "hi": 0, "at": 1, "states": states[:2], "places": [], "done": True}
    tie["scores"] = {("alone", -1): (1, 0.02), ("elbow", -1): (1, 0.021)}
    assert fns["runs_next"]([tie], 0.005) and tie["at"] == 0
    tie = {"lo": 0, "hi": 0, "at": 0, "states": states[:2], "places": [], "done": False}
    tie["scores"] = {("alone", -1): (2, 0.02)}
    assert fns["runs_next"]([tie], 0.005) and tie["at"] == 1
    tie["scores"]["elbow", -1] = (1, 0.04)
    assert fns["runs_next"]([tie], 0.005) and tie["at"] == 0  # item 19: one fewer is not enough
    kept = fns["elbow_kept"]([tie], 1, {0: (0.1, 1.3, 1.2, 0.0, [])}, 30.0, 0.0)
    assert kept == [
        "0.00 to 0.00 keeps table, turned 2 tip 2.0 (best with his elbow first: elbow table "
        "turned 1 tip 4.0; neither clear nor 2 fewer, item 19)"
    ]
    for elbow, alone in (((0, 0.04), (1, 0.02)), ((1, 0.04), (3, 0.02))):  # clear, or two fewer
        tie = {"lo": 0, "hi": 0, "at": 0, "states": states[:2], "places": [], "done": False}
        tie["scores"] = {("alone", -1): alone, ("elbow", -1): elbow}
        tie["at"] = 1
        assert not fns["runs_next"]([tie], 0.005) and tie["at"] == 1
    kept = fns["elbow_kept"]([tie], 1, {0: (math.radians(10), 1.3, 1.2, 0.0, [])}, 30.0, 0.0)
    assert kept[0].startswith(
        "0.00 to 0.00 keeps elbow table, turned 1 tip 4.0 (best alone: table turned 3 tip 2.0) "
        "(swung in 1 samples by up to +10 deg"
    )
    assert "ELBOW_FIRST.update(ELBOW_NEED)" in SOURCE
    assert "need = elbow_needs(runs, gap, ELBOW_FIRST, n)" in SOURCE
    assert "while his_try + 1 < 2 * HIS_PLACE_TRIES + 3 + extra_try[0]:" in SOURCE


def test_the_place_moves_at_hold_shift_and_comes_back():
    """Never short of the need, at most the speed a sample each way, set off before it is needed
    and back after."""
    shift = bake_functions("slew_envelope", "place_shift")["place_shift"]
    need = [0.0, 0.0, 0.0, -0.3, -0.3, 0.0, 0.0, 0.0, 0.0]
    got = shift(need, 0.1, 0.1)
    assert [round(v, 6) for v in got] == [0.0, -0.1, -0.2, -0.3, -0.3, -0.2, -0.1, 0.0, 0.0]
    assert shift([0.0] * 5, 0.1, 0.1) == [0.0] * 5  # no need, no move: the clip as it was
    up = shift([0.0, 0.0, 0.15, 0.0], 0.1, 0.1)
    assert [round(v, 6) for v in up] == [0.0, 0.05, 0.15, 0.05]


def test_the_counts_as_runs():
    spans = bake_functions("spans_text")["spans_text"]
    assert spans([0, 1, 2, 5, 7, 8], 10.0, 1.0) == "1.00 to 1.20, 1.50, 1.70 to 1.80"
    assert spans([], 10.0, 0.0) == ""


def test_the_bake_tries_his_place_before_the_wrist_turns():
    """The arms and hands are laid again with his place moved where the last laying turned his
    wrist, at most HIS_PLACE_TRIES places a run and once more at each run's best; a clip whose
    wrist never turns is laid once. The place moves at hold_shift along his whole track. Item
    9: the places are scored on the laying that searches item 6's closing (the second), and a
    try that moves them ends there."""
    assert constant("HIS_PLACE_TRIES") == 2 and constant("HIS_PLACE_STEP") == 0.1
    assert "while his_try + 1 < 2 * HIS_PLACE_TRIES + 3 + extra_try[0]:" in SOURCE
    assert "contacts = arms_and_hands(place_moved)" in SOURCE
    assert "moved = DECIDED[0] if DECIDED else place_moved(contacts)" in SOURCE
    assert "if place_moved is not None and laying == 2:" in SOURCE
    assert 'PLACE_RATES[:] = [hold["shift"] / spc / legs] * 2' in SOURCE
    assert "shift = place_shift(place_need, *PLACE_RATES)" in SOURCE
    assert "[min(max(t + s, -1.0), HIS_T_MOST) for t, s in zip(his_t0, shift, strict=True)]" in (
        SOURCE
    )


def test_her_place_one_value_a_stretch_while_open():
    """Item 4: each stretch where `open` or `hips_out` is in force at the mean of the reach
    rule's place over it; her give's line elsewhere."""
    fns = bake_functions("true_runs", "kept_places")
    assert fns["true_runs"]([False, True, True, False, True]) == [(1, 2), (4, 4)]
    assert fns["true_runs"]([]) == []
    places = [0.5, 0.6, 0.9, 0.7, 0.5, 0.4]
    bases = [0.5, 0.6, 1.0, 0.8, 0.5, 0.3]
    on = [False, True, True, True, False, True]
    got = fns["kept_places"](places, bases, on)
    assert [round(v, 6) for v in got] == [0.5, 0.8, 0.8, 0.8, 0.5, 0.3]
    assert fns["kept_places"](places, bases, [False] * 6) == places  # no opening: as it was
    # Item 5: a stretch whose arm needs a greater place keeps the greatest it needs.
    needs = [0.0, 0.7, 0.85, 0.6, 0.0, 0.1]
    got = fns["kept_places"](places, bases, on, needs)
    assert [round(v, 6) for v in got] == [0.5, 0.85, 0.85, 0.85, 0.5, 0.3]


def test_the_bake_keeps_her_place_from_the_opening():
    assert "places = kept_places(places, bases, on, needs)" in SOURCE
    assert "her_wish_place(foll, fp, line, fit)" in SOURCE
    assert 'keep = poses.get("keep_place")' in SOURCE


def _clip(name: str):
    from tango_sergeant.anim.params import load_motion
    from tango_sergeant.anim.solve import solve_drill, solve_figure
    from tango_sergeant.choreo import load_library

    lib, motion = load_library(), load_motion()
    if name in lib.sequences:
        couple = solve_drill(lib.sequences[name], lib, motion)
    else:
        couple = solve_figure(lib.figures[name], motion, lib=lib)
    spc = motion.samples_per_count
    u = -float(couple.first_window) + np.arange(couple.total_counts * spc + 1) / spc
    return couple, u, motion


def test_her_place_kept_only_in_the_figures_listed():
    """Item 7: a stretch where the embrace is open keeps her place only where the step that
    opens it belongs to a figure in `embrace.keep_place` (in a drill, the figure the step came
    from); with the list empty, no clip keeps it, as before item 4."""
    from tango_sergeant.anim.pose import hips_out_in_force, keep_place, open_in_force

    listed = ("forward_ochos", "travelling_forward_ochos")  # item 7's list
    for name in ("forward_ochos", "travelling_forward_ochos", "seq1", "turns1", "back_ochos"):
        couple, u, _ = _clip(name)
        opening = open_in_force(couple, u) + hips_out_in_force(couple, u)
        kept = keep_place(couple, u, listed)
        assert keep_place(couple, u, ()) is None
        if name == "seq1":
            # seq1 opens only in its forward ochos, 40.23 to 48.77, and keeps it there.
            on = u[kept > 0.0]
            assert 40.2 < on.min() < 40.3 and 48.7 < on.max() < 48.8
            assert np.array_equal(kept, opening)
            # A stretch opened by a step of another figure is not kept.
            others = keep_place(couple, u, ("molinete_left",))
            assert others is None
        elif name in listed:
            assert np.array_equal(kept, opening)
        else:
            assert np.any(opening > 0.0) and kept is None


def test_his_knuckle_closes_until_the_tip_lies_on_her():
    """Item 6: the knuckle closes a degree at a time until the tip touches, never pressing a
    joint in deeper than the press allowed, at most to FINGER_MOST's first joint."""
    closed = bake_functions("knuckle_closed")["knuckle_closed"]

    def flat(curl):  # the tip comes down 1 mm a degree from 4 cm off at 8 degrees
        tip = 0.04 - 0.001 * (curl - 8.0)
        return tip, tip

    assert closed(flat, 8.0, 35.0, 1.0, 0.0015) == 35.0  # 1.3 cm off at the most it may close
    assert closed(lambda c: (0.02 - 0.001 * (c - 8.0),) * 2, 8.0, 35.0, 1.0, 0.0015) == 28.0

    def knuckle_in(curl):  # the middle joint goes in past the press at 13 degrees
        return 0.03 - 0.001 * (curl - 8.0), (-0.002 if curl >= 13.0 else 0.001)

    assert closed(knuckle_in, 8.0, 35.0, 1.0, 0.0015) == 12.0
    assert closed(flat, 35.0, 35.0, 1.0, 0.0015) == 35.0  # at the most already: as it was


def test_his_closing_kept_within_curl_speed():
    """Item 6 with 17.18: the closing a search laying found, given to the next within
    CURL_SPEED: never more than a finger could close, and where none needs it only the way in
    and out of where one does."""
    fns = bake_functions("slew_envelope", "closing_given")
    fns["FINGERS"] = ("index", "middle", "ring", "pinky")
    could = {("his", k): {"middle": 6.0, "ring": 6.0} for k in range(11)}
    closed = {("his", 5): {"middle": 6.0}}
    got = fns["closing_given"](closed, could, 11, 1.5)
    middle = [got.get(("his", k), {}).get("middle", 0.0) for k in range(11)]
    assert middle == [0.0, 0.0, 1.5, 3.0, 4.5, 6.0, 4.5, 3.0, 1.5, 0.0, 0.0]
    assert all("ring" not in v for v in got.values())  # no ring finger needed closing
    # A finger that can close less beside the need holds the closing back there.
    could["his", 6] = {"middle": 2.0}
    got = fns["closing_given"](closed, could, 11, 1.5)
    middle = [got.get(("his", k), {}).get("middle", 0.0) for k in range(11)]
    assert middle == [0.0, 0.0, 0.0, 0.5, 2.0, 3.5, 2.0, 0.5, 0.0, 0.0, 0.0]
    assert fns["closing_given"]({}, could, 11, 1.5) == {}


def test_the_knuckle_and_its_closing_change_within_curl_speed_together():
    """Items 6 and 8 with 17.18: the closing is given on the knuckle's held curl, so the two
    together change at most CURL_SPEED a sample (the release's finger gate: a finger joint at
    most FINGER_JUMP_DEG against its parent in a sample). Each at the step alone turned the
    knuckle twice the step: her pinky in forward_ochos, 6 degrees at 4.47."""
    fns = bake_functions("slew_envelope", "closing_given", "knuckle_curls")
    fns.update(
        FINGERS=("index", "middle", "ring", "pinky"),
        RESTING={"his": ("leader", "right"), "her": ("follower", "left")},
        ARMS={"left": "l", "right": "r"},
    )
    curl = [0.0, 0.0, 1.5, 3.0, 4.5, 6.0, 6.0, 6.0, 6.0, 6.0, 6.0]  # 17.18 at the step
    held = {("follower", "l"): [{"pinky_01_l": c, "pinky_02_l": 9.0} for c in curl]}
    knuckles = fns["knuckle_curls"](held)
    assert knuckles["her", 3] == {"index": 0.0, "middle": 0.0, "ring": 0.0, "pinky": 3.0}
    assert all(who == "her" for who, _ in knuckles)
    could = {("her", k): {"pinky": 6.0} for k in range(11)}
    closed = {("her", 5): {"pinky": 6.0}}
    alone = fns["closing_given"](closed, could, 11, 1.5)
    turn = [c + alone.get(("her", k), {}).get("pinky", 0.0) for k, c in enumerate(curl)]
    assert max(abs(b - a) for a, b in zip(turn, turn[1:], strict=False)) == 3.0  # the jump
    got = fns["closing_given"](closed, could, 11, 1.5, knuckles)
    closing = [got.get(("her", k), {}).get("pinky", 0.0) for k in range(11)]
    turn = [c + d for c, d in zip(curl, closing, strict=True)]
    assert max(abs(b - a) for a, b in zip(turn, turn[1:], strict=False)) <= 1.5 + 1e-9
    assert closing[5] == 6.0  # the need is met
    assert all(0.0 <= d <= 6.0 for d in closing)  # never more than the finger could close
    assert fns["closing_given"](closed, could, 11, 1.5, {}) == alone
    assert "closing_given(CLOSE_NEED, CLOSE_BOUND, n, step, CLOSE_KNUCKLES)" in SOURCE
    assert "CLOSE_KNUCKLES.update(knuckle_curls(held))" in SOURCE


def test_the_back_ochos_keep_their_place_at_the_mean():
    """Item 10: the back ochos join the list; `back_ochos` is kept at the mean of the reach
    rule's place alone (`embrace.keep_place_mean`), `travelling_back_ochos` at item 5's."""
    from tango_sergeant.anim.params import load_motion
    from tango_sergeant.anim.pose import hips_out_in_force, keep_place, mean_kept, open_in_force

    motion = load_motion()
    assert motion.embrace.keep_place == (
        "forward_ochos",
        "travelling_forward_ochos",
        "back_ochos",
        "travelling_back_ochos",
    )
    assert mean_kept(motion) == ("back_ochos",)
    for name in ("back_ochos", "travelling_back_ochos"):
        couple, u, _ = _clip(name)
        opening = open_in_force(couple, u) + hips_out_in_force(couple, u)
        assert np.array_equal(keep_place(couple, u, motion.embrace.keep_place), opening)
        mean = keep_place(couple, u, mean_kept(motion))
        if name == "back_ochos":
            assert np.array_equal(mean, opening)
        else:
            assert mean is None


def test_a_pressing_finger_is_let_off_within_curl_speed():
    """Item 8: where the laying closed a finger less than it was given (it opened back from a
    press), what it may close there is lowered to what it closed, and the closing made again
    ramps in and out of it within CURL_SPEED; the bake lays again while any is let off."""
    fns = bake_functions("slew_envelope", "closing_given", "let_off")
    fns["FINGERS"] = ("index", "middle", "ring", "pinky")
    need = {("his", 5): {"middle": 6.0}}
    bound = {("his", k): {"middle": 6.0} for k in range(11)}
    given = fns["closing_given"](need, bound, 11, 1.5)
    laid = {key: dict(v) for key, v in given.items()}
    laid["his", 5]["middle"] = 1.0  # opened back from 6.0: a press
    assert fns["let_off"](given, laid, need, bound) == 1
    assert need["his", 5]["middle"] == 1.0 and bound["his", 5]["middle"] == 1.0
    again = fns["closing_given"](need, bound, 11, 1.5)
    middle = [again.get(("his", k), {}).get("middle", 0.0) for k in range(11)]
    assert middle == [0.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert all(abs(a - b) <= 1.5 for a, b in zip(middle, middle[1:], strict=False))
    # Laid as given: nothing to let off.
    assert fns["let_off"](again, {k: dict(v) for k, v in again.items()}, need, bound) == 0
    assert "let = let_off(CLOSE_GIVEN, CLOSED, CLOSE_NEED, CLOSE_BOUND)" in SOURCE
    assert "len(CLOSE_LET) < CLOSE_LETS" in SOURCE


def test_what_holds_a_fingertip_off():
    """Item 11: a fingertip over FINGER_OFF is held off by (v) the palm off, (i) the closing's
    pace (it would lie on her further closed, no joint pressing), (iii) FINGER_PRESS (a joint
    presses first), (ii) the knuckle at FINGER_MOST or (iv) nothing under it in its sweep."""
    fns = bake_functions("hold_cause")
    fns.update(PALM_ON=0.02, FINGER_PRESS=0.0015, CURL_OPEN_STEP=1.0, FINGER_MOST=(35.0,))
    fns["math"] = __import__("math")
    cause = fns["hold_cause"]
    sweep = [(1.0, 0.03, 0.01), (2.0, 0.01, 0.0), (3.0, -0.001, -0.001)]
    got = cause(0.03, sweep, 20.0)
    assert got[0] == "v" and got[1].startswith("the palm 3.00 cm off") and "alone: (i)" in got[1]
    assert cause(0.0, sweep, 20.0)[0] == "i"
    pressed = [(1.0, 0.03, 0.0), (2.0, 0.02, -0.002), (3.0, -0.001, -0.004)]
    got = cause(0.0, pressed, 20.0)
    assert got[0] == "iii" and "2 deg further closed" in got[1]
    assert cause(0.0, [], 0.5)[0] == "ii"
    away = [(1.0, 0.05, 0.01), (2.0, 0.04, 0.01), (3.0, 0.045, 0.01)]
    got = cause(0.0, away, 3.0)
    assert got[0] == "iv" and "nearest 4.0 cm, 2 deg" in got[1]
    assert 'print("NOTE " + hold_line(who, name, tip, off, tc, self.u0, spc))' in SOURCE
    assert "diag = me.hold_report(side, mine, on.gap, closed_)" in SOURCE


def test_each_laying_is_noted_with_what_asked_for_it():
    """Item 9: the bake notes each laying, per try of item 3's places, what asked for it and
    its seconds."""
    fns = bake_functions("laying_why", "layings_note")
    why = fns["laying_why"]
    assert why(False, False, False, []) == []
    assert why(True, True, True, []) == [
        "17.18's curls again",
        "17.24's lift again",
        "item 6's closing given",
    ]
    assert why(False, False, True, [4]) == ["item 8's letting off"]
    note = fns["layings_note"](
        [(1, "the first (17.18)", 600.0), (1, "x", 700.4), (2, "the first (17.18)", 610.0)]
    )
    assert note == (
        "NOTE layings (20.13, item 9): 3 in 2 tries of item 3's places, 1910 s; try 1: 1 the "
        "first (17.18) 600 s, 2 x 700 s; try 2: 1 the first (17.18) 610 s"
    )


def test_the_bake_compiles():
    """Blender ends without baking, and without an error the CLI can show, on a script that
    does not compile; `ast` alone passes a `nonlocal` with no binding, `compile` does not."""
    compile(SOURCE, "bake.py", "exec")


def test_the_fingertip_line_says_what_the_laying_saw():
    """Item 11: the line under a FINGER_OFF warning gives the cause at that sample of the last
    laying, and says so where the laying read the tip within FINGER_OFF (item 6 leaves it)."""
    fns = bake_functions("hold_line")
    fns.update(FINGER_OFF=0.03, CLOSED={("her", 30): {"ring": 5.0}}, CLOSE_GIVEN={})
    fns["HOLD_DIAG"] = {
        ("her", 30): {"ring": (0.05, "iv", "nothing")},
        ("her", 60): {"ring": (0.025, "i", "on her")},
    }
    line = fns["hold_line"]
    got = line("her", "her left", "ring tip", 0.06, 1.0, 0.0, 30)
    assert got.endswith(": (iv) nothing; the laying's tip 5.0 cm off, closed 5 deg (given 0)")
    got = line("her", "her left", "ring tip", 0.038, 2.0, 0.0, 30)
    assert "not seen: the laying reads the tip within FINGER_OFF, so item 6 leaves it; (i)" in got
    assert line("her", "her left", "ring tip", 0.04, 3.0, 0.0, 30).endswith(
        "the last laying found it on the partner there"
    )


def test_where_the_readings_part_is_one_line():
    """Item 12: a warned fingertip and its palm at each stage of the last laying, on the posed
    mesh as keyed, and as Contacts reads it, in one line."""
    fns = bake_functions("parting_line")
    fns["STAGE_NAMES"] = {"search": "the closing's search", "after his look": "after his look"}
    reading = {"palm": (0.01, "shirt"), "ring": (0.025, "shirt")}
    keyed = {
        "posed": ((0.026, "shirt"), (0.012, "shirt")),
        "probe": ((0.06, "right upper arm"), (0.015, "body")),
    }
    line = fns["parting_line"](
        "her left", "ring tip", 5.53, {"search": reading, "after his look": reading}, "ring", keyed
    )
    assert line == (
        "where the readings part (20.13, item 12): her left ring tip at 5.53: the closing's "
        "search tip 2.5 (shirt), palm 1.0 (shirt); after his look tip 2.5 (shirt), palm 1.0 "
        "(shirt); as keyed, the posed mesh tip 2.6 (shirt), palm 1.2 (shirt); Contacts (the "
        "probe) tip 6.0 (right upper arm), palm 1.5 (body)"
    )
    assert 'TRACE12[who, k] = {"search": me.hand_reading(side, mine, on)}' in SOURCE
    assert "self.posed_rows = found" in SOURCE


def test_the_fingertip_the_palm_and_the_depth_are_read_by_one_reader():
    """Item 15: FINGER_OFF, palm_on and the hand's depth are read on the partner's posed mesh,
    by the reader the laying and posed_measure use; the probe's readings stay beside them."""
    fns = bake_functions("hand_read")
    rows = [
        (0.004, "wrist"),
        (0.012, "palm (index)"),
        (0.001, "index knuckle"),
        (0.02, "index tip"),
        (0.031, "ring tip"),
        (0.05, "thumb tip"),
    ]
    palm, heel, tip = fns["hand_read"](rows, 0.008, False)
    assert palm == 0.001 and heel is None and tip == (0.031 + 0.008, "ring tip")
    palm, heel, tip = fns["hand_read"](rows, 0.009, True)  # on its fingers: the knuckles
    assert palm == 0.001 and heel == 0.004
    # One reader: posed_measure reads the hand's spheres every sample on PosedSurface, as it
    # reads the depth rows, and Contacts takes the palm and the fingertip from those.
    measure = re.search(r"def posed_measure\(.*?\n    return out\n", SOURCE, re.S).group(0)
    assert "on(who).nearest(point)[0] - radius, part" in measure
    assert "g, _, mesh, trusted = on(who).nearest(point)" in measure
    assert "self.posed_hands()  # 20.13, item 15" in SOURCE
    assert "self.take_hand(who, role[who], self.u0 + k / self.spc, rows)" in SOURCE
    assert "contacts.posed(posed_measure(dancers, contacts))" in SOURCE


def test_his_elbow_gives_before_his_wrist_turns():
    """Item 14: where his wrist turns for a forearm steeper than WRIST_REST, his elbow swings
    first: the least swing that brings the forearm to WRIST_REST, else the one that brings it
    lowest; eased as the table's path, never short of the need; one try before item 3's."""
    fns = bake_functions("running_mean", "elbow_choice", "elbow_shift", "elbow_note", "spans_text")
    fns["math"] = math
    rad = math.radians
    choice = fns["elbow_choice"]
    scans = [(rad(5), rad(74)), (rad(10), rad(71)), (rad(15), rad(69)), (rad(-5), rad(69.5))]
    assert choice(scans, rad(70), rad(76)) == (rad(-5), rad(69.5))  # the least swing that does
    assert choice(scans[:2], rad(70), rad(76)) == (rad(10), rad(71))  # else the lowest
    assert choice(scans[:2], rad(70), rad(70.5)) == (0.0, rad(70.5))  # none lower: no swing
    assert choice([], rad(70), rad(76)) == (0.0, rad(76))
    need = [0.0] * 11
    need[5] = 0.3
    got = fns["elbow_shift"](need, 2)
    assert got[5] == 0.3 and got[0] == 0.0 and got[10] == 0.0
    assert all(abs(a - b) < 0.3 for a, b in zip(got, got[1:], strict=False))  # eased in and out
    assert all(g >= 0.0 for g in got)
    need[5] = -0.3
    assert fns["elbow_shift"](need, 2)[5] == -0.3
    left = {7: (rad(10), rad(76), rad(72), rad(55), ["the 60 degrees (phi +65)", "the table"])}
    note = fns["elbow_note"](["0.10 to 0.20 keeps elbow table"], left, [7], 30.0, 0.0)
    assert note == (
        "NOTE his elbow before his wrist (20.13, items 14, 17 and 19): 0.10 to 0.20 keeps elbow "
        "table; his wrist still turned as keyed in 1 samples: 0.23 (e 76, the elbow's scan down "
        "to 72 at +10 deg more from phi +55; stopped by the 60 degrees (phi +65) one way, the "
        "table the other)"
    )
    assert fns["elbow_note"]([], {}, [], 30.0, 0.0).endswith("turned as keyed in no sample")
    assert "ELBOW_NEED[k] = elbow_scan(" in SOURCE


def test_the_first_lift_keeps_one_direction():
    """SOLVER 20.13 item 21: the first pass's lift takes the later layings' window and hold, so
    a lift of steady length whose deepest sphere turns between samples keeps one direction."""
    from test_bake_hands import Vec

    names: dict = {"Vector": Vec, "CLEAR_LIFT_MOST": constant("CLEAR_LIFT_MOST")}
    names["LIFT_HOLD"] = constant("LIFT_HOLD")
    tree = ast.parse(SOURCE)
    for fn in ("lift_envelope", "slew_envelope", "held_sizes", "first_lift"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    spc = 30.0
    # 5 cm out, turning 40 degrees one way and back on alternate samples, as molinete_right's.
    flips = [Vec(0.05 * math.cos(a), 0.05 * math.sin(a)) for a in [0.35, -0.35] * 20]
    plain = names["lift_envelope"](flips, 0.005)
    first = names["first_lift"](flips, 0.005, spc)
    step = [abs(a.y - b.y) for a, b in zip(first, first[1:], strict=False)]
    flip = max(abs(a.y - b.y) for a, b in zip(plain, plain[1:], strict=False))
    assert flip > 0.03
    # Away from the ends, where the window is cut short: what is left is the one sample more of
    # one side than the other in the window, a fifteenth of the flip.
    assert max(step[8:-8]) < flip / 10
    for got, need in zip(first, flips, strict=True):
        assert got.length >= need.length - 1e-9  # never less than what was needed
    assert 'lifts = {who: first_lift(raw[who], hold["shift"] / spc, spc) for who in RESTING}' in (
        SOURCE
    )
