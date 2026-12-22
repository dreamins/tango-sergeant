"""A resting hand stays where it rests on the partner (the owner: his hand stroked her back, her
hand went inside him). The bake runs inside Blender, so its pure parts are taken from its
source here; the real bake is checked when Blender is present (`pytest -m blender`)."""

import ast
import math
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


def test_resting_hands_are_pinned_to_the_partner_and_solved_clear():
    """Their places are set on the partner's body (not from a level frame and the world's up,
    which let her lean move his hand) and held steady on it (13.8); the per-clip lift and wrap
    and the per-sample nudges are gone (17.5): the arms are solved clear (17.3)."""
    assert "spot = round_her(foll.on_body(" in SOURCE
    assert "top = lead.shoulder_top(lp)" in SOURCE
    assert (
        "steady_hold(" in SOURCE
        and "clear_paths(\n                lead, foll, n, spc, gives" in SOURCE
    )
    # 17.9: her table runs about the home of 17.8's map, with its own turns of the elbow.
    # 20.13 item 23: her table marks where her elbow is high, her path moves t before phi up.
    assert "her_table(lead, theirs, foll, fp, ff, line, her_cfg, HER_BASE[ks[m]], highs[-1])" in (
        SOURCE
    )
    assert (
        'clear_path(\n        tables,\n        wished["her"],\n        HER_PHIS,\n'
        "        up_cost=HER_UP_COST,\n        high=marks,\n        hold=hold,\n"
        "        rises=highs,\n        shut=shut,\n    )" in SOURCE
    )
    assert "lay_hand(" in SOURCE and "clear=True" in SOURCE
    # Until 17.3 meets 17.6 the passes before it stay the default, the solve on trial only.
    assert 'clear_solve = os.environ.get("TANGO_CLEAR_SOLVE") in ("1", "2")' in SOURCE
    # "2" is the check of 17.7: her forearm's wish built on his arm, no search, no lift.
    assert 'wish_only = os.environ.get("TANGO_CLEAR_SOLVE") == "2"' in SOURCE
    assert "def find_her_home(" in SOURCE and "range(0 if wish_only else CLEAR_LIFTS)" in SOURCE
    # The probe leaves the arm out: a shoulder-top hit below the joint fell into the armpit.
    assert "hit[0].z > shoulder.z" in SOURCE
    # The probe knows the rim where the arm was cut out: under the surface near it, in doubt.
    assert "rim.update(base + i for i in kept & cut)" in SOURCE
    assert "if self.rim.find(loc)[2] < CAPSULE_NEAR:" in SOURCE
    # A thumb stops at contact too (a holding one at the hand it holds, 17.12), laid toward the
    # index if it starts inside; every joint keeps the whole finger beyond it clear.
    assert "self._curl(bone, posed, palm, angle, against, stop, start, hinge)" in SOURCE
    assert "for a0, a1 in chain:" in SOURCE and "def hand_part_depth(" in SOURCE
    assert "def _thumb_out(" in SOURCE
    # 17.10: his map is made with her arm at her home, his hand's height a third side; 17.21:
    # the heights from the top, his fingers across and a little up.
    assert "def his_map(" in SOURCE and "HIS_HEIGHTS = (0.04, 0.0, -0.04, -0.08, -0.12)" in SOURCE
    assert "LEAD_FINGERS_UP = 0.20" in SOURCE
    assert "found = his_home_by_height(cells, t_wish)" in SOURCE
    # 17.11: a resting or holding finger that starts inside opens, at most 15 degrees a joint;
    # his home needs clear neighbours in t and phi only.
    # 17.19 B: only where it is pressed in deeper than FINGER_PRESS, a degree at a time; a
    # given finger is tested where the wrist would be lifted.
    assert "FINGER_OPEN_MOST = 15.0" in SOURCE and "if not clear(0.0, FINGER_PRESS):" in SOURCE
    assert "FINGER_PRESS = 0.0015" in SOURCE and "FINGER_OPEN_STEP = 1.0" in SOURCE
    assert "depth = CLEAR_FAIL_DEPTH / 2" in SOURCE
    # 17.12: what is reported is measured again on the partner's posed meshes, after the bake.
    assert (
        "def posed_measure(" in SOURCE
        and "contacts.posed(posed_measure(dancers, contacts))" in SOURCE
    )
    # 17.13: the hands are keyed open, then laid against the partner's posed surface, one
    # evaluation a sample; a part read inside with the nearest face over 5 cm is not trusted.
    assert "class PosedSurface:" in SOURCE and "POSED_TRUST = 0.05" in SOURCE
    assert "surface = {d.role: PosedSurface(d, depsgraph) for d in (lead, foll)}" in SOURCE

    # 17.14, 17.15: the grip on one plane read from his bones; the plane and her tilt chosen by
    # what both wrists can do, one for the clip (17.21, test_bake_grip.py); the lift smoothed
    # over the clip and the hands laid again where it jumps.
    assert (
        "def palm_plane(" in SOURCE
        and "GRIP_TILT_LEAST, GRIP_TILT_MOST, GRIP_TILT_STEP = 60, 90, 5" in SOURCE
        and "def grip_choice(" in SOURCE
    )
    assert (
        "def lift_envelope(" in SOURCE
        and "lay(lift_given, elbow_given, held, target_mean)" in SOURCE
    )
    # 17.18: the curls found are kept over a window and the clip is laid again, the fingers
    # given; a third time, once, where a finger had to open further.
    assert "held = keep_all(curl_found)" in SOURCE
    assert "needed = curls_again and any(" in SOURCE and "curls_again = curls_left > 0" in SOURCE
    # 17.24: a lift that still steps is smoothed again from what that laying found, and the
    # clip laid once more, at most twice.
    assert "again = bool(stepping) and len(relaid) < LIFT_RELAYS" in SOURCE
    assert "LIFT_RELAYS = 2" in SOURCE
    # Where jumps are left, the lifts round the worst, with what the last step lifted out of.
    assert "NOTE the lift round the worst jump left (17.24)" in SOURCE
    assert 'why.append(f"arm (lever {lever:.2f}) {depth * 100:.1f}")' in SOURCE
    # The arm too, on the posed mesh as the gate measures it: his elbow opens out of her side
    # (the wrist moves where the point is near it), smoothed over the clip and laid again.
    assert "arm = arm_deepest(me, side, mine, on, keep_)" in SOURCE
    assert "unspiked(elbow_found[who]), lift_speed / spc, round(spc / 4)" in SOURCE
    # 17.15: at the smoothed lift the last step still lifts while anything of the hand is in
    # (one pass at the smooth lift left his pinky 0.6 cm in her dress), and says how far.
    assert "unspiked(found[who]), lift_speed / spc, lift_around, hold=lift_hold" in SOURCE
    assert "lift_around = lift_hold // 2" in SOURCE
    assert "LIFT_EXTRA[who] = max(LIFT_EXTRA[who], (wrist - smooth_at).length)" in SOURCE
    assert "clear(h, i + a, j + b) for a in (-1, 0, 1) for b in (-1, 0, 1)" in SOURCE
    assert "arm_under(foll, her_posed, lead, posed)" in SOURCE
    assert "smooth[key_] = [held[key_]] * n" in SOURCE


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
    # Several views in one bake (20.13 item 23's stills): each view's stills, named as alone.
    seen.clear()
    files = blender_run.bake(
        tmp_path / "x.poses.json", tmp_path / "x", mp4=False, stills=[1, 2.5], view="embrace,side"
    )
    assert seen["args"][seen["args"].index("--view") + 1] == "embrace,side"
    assert [f.name for f in files] == [
        "x.embrace.c1.png",
        "x.embrace.c2.5.png",
        "x.c1.png",
        "x.c2.5.png",
    ]
    assert 'for one in ["side"] if auto else view.split(","):' in SOURCE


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
        depths = re.findall(r"contact (her left|his right) hand: deepest ([\d.]+) cm", out)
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


class Vec:
    """Enough of mathutils.Vector for lift_envelope: 2D is plenty."""

    def __init__(self, x: float = 0.0, y: float = 0.0):
        self.x, self.y = x, y

    def __add__(self, o):
        return Vec(self.x + o.x, self.y + o.y)

    __radd__ = __add__

    def __mul__(self, k: float):
        return Vec(self.x * k, self.y * k)

    @property
    def length(self) -> float:
        return math.hypot(self.x, self.y)

    def normalized(self):
        return self * (1 / self.length)


def envelope_function():
    tree = ast.parse(SOURCE)
    names: dict = {"Vector": Vec, "CLEAR_LIFT_MOST": constant("CLEAR_LIFT_MOST")}
    for fn in ("lift_envelope", "slew_envelope", "held_sizes"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["lift_envelope"]


def test_the_lift_is_smoothed_as_a_vector():
    """SOLVER 17.15: the length never below what was needed and changing at most ``speed`` a
    sample; with ``around`` the direction is the length-weighted mean of its neighbours', so a
    lift that flips between two directions no longer pops."""
    envelope = envelope_function()
    raw = [Vec(), Vec(0.02, 0.0), Vec(), Vec(), Vec()]
    smooth = envelope(raw, 0.005)
    assert [round(v.length, 4) for v in smooth] == [0.015, 0.02, 0.015, 0.01, 0.005]
    flips = [Vec(0.01, 0.001 * (-1) ** k) for k in range(6)]
    plain = envelope(flips, 0.005)
    mean = envelope(flips, 0.005, around=2)
    assert max(abs(a.y - b.y) for a, b in zip(plain, plain[1:], strict=False)) > 0.0015
    assert max(abs(a.y - b.y) for a, b in zip(mean, mean[1:], strict=False)) < 0.001
    for got, need in zip(mean, flips, strict=True):
        assert got.length >= need.length - 1e-12


def test_a_lift_that_still_steps_is_smoothed_again_from_what_was_found():
    """SOLVER 17.24: the hand whose lift steps gets the envelope of the lifts the last laying
    found (the smooth lift plus what its last step added); the other keeps what it was given."""
    tree = ast.parse(SOURCE)
    names: dict = {"Vector": Vec, "CLEAR_LIFT_MOST": constant("CLEAR_LIFT_MOST")}
    for fn in ("lift_envelope", "slew_envelope", "held_sizes", "relift", "jumpy_hands"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    jumps = [(7.2, "his", 0.011), (7.3, "his", 0.0105)]
    assert names["jumpy_hands"](jumps) == {"his"} and names["jumpy_hands"]([]) == set()
    given = {"his": [Vec(0.01, 0.0)] * 5, "her": [Vec(0.0, 0.005)] * 5}
    # The last step added 1.5 cm at one sample: a step of 1.5 cm in, 1.5 cm out.
    found = {"his": [Vec(0.01, 0.0)] * 2 + [Vec(0.025, 0.0)] + [Vec(0.01, 0.0)] * 2}
    found["her"] = given["her"]
    again = names["relift"](given, found, {"his"}, 0.005, 0)
    assert again["her"] is given["her"]
    lengths = [round(v.length, 4) for v in again["his"]]
    assert lengths == [0.015, 0.02, 0.025, 0.02, 0.015]
    steps = [abs(a - b) for a, b in zip(lengths, lengths[1:], strict=False)]
    assert max(steps) <= 0.005 + 1e-9
    assert all(a >= f.length - 1e-12 for a, f in zip(lengths, found["his"], strict=True))


def test_a_lift_does_not_come_down_for_less_than_half_a_count():
    """SOLVER 17.24 item 5: her lift in back_ochos at 3.83 to 4.00 (cm) sawed, down and up
    again every second sample. Closed over LIFT_HOLD (half a count, 15 samples at 30 a count)
    it stays at the lower of the heights it falls from and rises to; a fall longer than the
    span is kept; never below what was found."""
    tree = ast.parse(SOURCE)
    names: dict = {"Vector": Vec, "CLEAR_LIFT_MOST": constant("CLEAR_LIFT_MOST")}
    for fn in ("lift_envelope", "slew_envelope", "held_sizes", "relift"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    held, envelope = names["held_sizes"], names["lift_envelope"]
    span = round(constant("LIFT_HOLD") * 30)
    assert span == 15
    saw = [1.13, 0.66, 1.65, 0.66, 1.16]
    # Alone, no step down between its ends.
    alone = held(saw, span)
    assert all(b >= a - 1e-12 for a, b in zip(alone, alone[1:], strict=False))
    # Among lower lifts: the two valleys filled to the lower side, the peak between kept.
    inside = held([1.0] * 10 + saw + [1.0] * 10, span)[10:15]
    assert inside == [1.13, 1.13, 1.65, 1.16, 1.16]
    assert held(saw, 0) == saw
    # A valley shorter than the span is filled to the lower side; a longer one is kept.
    short = held([2.0] * 10 + [0.0] * 10 + [1.0] * 10, span)
    assert short[10:20] == [1.0] * 10 and short[:10] == [2.0] * 10
    long = held([1.0] * 5 + [0.0] * 20 + [1.0] * 5, span)
    assert long[12:18] == [0.0] * 6
    for got, need in zip(held(saw * 6, span), saw * 6, strict=True):
        assert got >= need
    # In the envelope (m) at 0.67 cm a sample: without the hold it saws (down to 0.98 and up
    # again, twice); with it, it goes down once, after the peak, and never up again within.
    raw = [Vec(0.01)] * 10 + [Vec(v / 100) for v in saw] + [Vec(0.0116)] * 10
    sawed = [round(v.length * 100, 4) for v in envelope(raw, 0.0067, 8)]
    assert sawed[10:15] == [1.13, 0.98, 1.65, 0.98, 1.16]
    smooth = [round(v.length * 100, 4) for v in envelope(raw, 0.0067, 8, hold=span)]
    assert smooth[10:15] == [1.13, 1.13, 1.65, 1.16, 1.16]
    again = names["relift"]({"her": raw}, {"her": raw}, {"her"}, 0.0067, 8, span)
    assert [round(v.length * 100, 4) for v in again["her"]] == smooth


def test_the_longest_stretch_off_the_partner():
    stretches = bake_function("stretches")
    assert stretches([]) == 0
    assert stretches([False, True, True, False, True, True, True, False]) == 3


def test_the_worst_still_takes_its_view_from_the_bake(monkeypatch, tmp_path):
    """SOLVER 17.2: with no --view, the bake picks the view that shows the worst part."""
    seen = {}
    (tmp_path / "characters.blend").write_bytes(b"")
    worst = tmp_path / "x.behind_leader.worst.png"
    monkeypatch.setattr(blender_run, "characters_dir", lambda: tmp_path)
    monkeypatch.setattr(blender_run, "find_blender", lambda: tmp_path / "blender")
    monkeypatch.setattr(blender_run, "frozen_scripts", lambda: tmp_path)

    def run(exe, args):
        seen["args"] = args
        return f"NOTE worst still at count 4.87: her left hand 11.5 cm in\nPNG {worst}\n"

    monkeypatch.setattr(blender_run, "_run", run)
    files = blender_run.bake(
        tmp_path / "x.poses.json", tmp_path / "x", mp4=False, view="auto", worst_still=True
    )
    assert seen["args"][seen["args"].index("--view") + 1] == "auto"
    assert files == [worst]


def test_the_one_measure_counts_the_partners_arms_and_the_whole_hand():
    """SOLVER 17.2: the body a limb is measured against has both arms and hands as capsules,
    and a hand is measured by its palm, knuckles, joints and tips, not its fingertips only."""
    assert "class Body:" in SOURCE and "class Contacts:" in SOURCE
    for name in ("ARM_INTO", "FINGER_IN", "FINGER_OFF", "GRIP_IN", "ARM_UNDER", "HAND_OFF"):
        assert f'f"{name} ' in SOURCE, name
    assert 'f"{side} hand"' in SOURCE and '"thumb base"' in SOURCE


def clear_names() -> dict:
    """The table's constants of bake.py, evaluated."""
    names: dict = {"math": __import__("math")}
    for name in (
        "CLEAR_TS",
        "CLEAR_PHIS",
        "CLEAR_T_COST",
        "CLEAR_INSIDE_COST",
        "CLEAR_UNDER_CM",
        "CLEAR_STEEP_COST",
        "HIS_T_MOST",
        "HIS_TS",
        "HER_UP_COST",
        "HER_MARK_COST",
        "HER_HOLD_COST",
        "HER_PATH_HIGH",
        "HER_LAST_HIGH",
        "HER_OUT_COST",
        "HER_HIGH_COST",
    ):
        line = re.search(rf"^{name} = (.+?)(  #.*)?$", SOURCE, re.M)
        assert line, name
        names[name] = eval(line.group(1), names)
    return names


def path_function():
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "clear_path")
    names = clear_names()
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["clear_path"], names


def test_the_path_keeps_to_the_wish_where_everything_is_clear():
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    clear = [[(0.0, False)] * nphi for _ in range(nt)]
    found = path([clear] * 4, [0.0, 0.0, 0.2, 0.2])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    assert [j for _, j in found] == [mid] * 4  # the elbow is not swung for nothing
    assert found[0][0] == home and found[-1][0] == home + 1


def test_the_path_swings_the_elbow_round_what_is_in_the_way_before_moving_the_hand():
    """17.3: phi is tried before t; a cell that is not clear is entered only when nothing clear
    can be reached, and her arm under his is never clear."""
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    blocked = [[(0.0, False)] * nphi for _ in range(nt)]
    blocked[home] = [(0.03, False)] * nphi
    blocked[home][mid + 2] = (0.0, False)  # clear with the elbow swung 20 degrees
    blocked[home][mid - 2] = (0.0, True)  # clear but under his arm
    found = path([blocked], [0.0])
    assert found == [(home, mid + 2)]
    walled = [[(0.05, False)] * nphi for _ in range(nt)]
    walled[home + 1][mid] = (0.0, False)
    assert path([walled], [0.0]) == [(home + 1, mid)]


def test_her_path_moves_her_hand_before_her_elbow_turns_up_and_keeps_her_elbow_down():
    """SOLVER 20.13, item 23: on her path a cell of phi above the wish (her elbow turned up)
    costs HER_UP_COST, five cells of t; turned down, as before. A cell with her elbow high is
    taken only where no clear cell without it is at hand."""
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    assert names["HER_UP_COST"] == 5 * names["CLEAR_T_COST"]
    her = {"up_cost": names["HER_UP_COST"]}
    up = [[(0.0, False)] * nphi for _ in range(nt)]
    up[home] = [(0.03, False)] * nphi
    up[home][mid + 2] = (0.0, False)  # clear with the elbow turned up two cells
    assert path([up], [0.0]) == [(home, mid + 2)]  # his weighing: the elbow turns
    ((i, j),) = path([up], [0.0], **her)
    assert abs(i - home) == 1 and j == mid  # hers: the hand moves on, a place either way
    down = [[(0.0, False)] * nphi for _ in range(nt)]
    down[home] = [(0.03, False)] * nphi
    down[home][mid - 2] = (0.0, False)  # clear with the elbow turned down two cells
    assert path([down], [0.0], **her) == [(home, mid - 2)]  # down: the elbow turns, as before
    clear = [[(0.0, False)] * nphi for _ in range(nt)]
    high = [[False] * nphi for _ in range(nt)]
    for i in range(nt):
        high[i][mid] = True  # her elbow high wherever it is not turned
    assert path([clear], [0.0], high=[high], **her) == [(home, mid - 1)]
    everywhere = [[True] * nphi for _ in range(nt)]
    assert path([clear], [0.0], high=[everywhere], **her) == [(home, mid)]  # nothing else
    # A cell inside still costs more than a high one.
    inside = [[(0.01, False)] * nphi for _ in range(nt)]
    inside[home][mid] = (0.0, False)
    assert path([inside], [0.0], high=[high], **her) == [(home, mid)]
    assert names["HER_MARK_COST"] < names["CLEAR_INSIDE_COST"] * 1.0


def test_her_path_holds_the_kept_place_in_an_open_stretch():
    """SOLVER 20.13, item 23, step 6: in an open stretch the path keeps the row of t 0 (the kept
    place), and only phi answers, down first."""
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    her = {"up_cost": names["HER_UP_COST"]}
    table = [[(0.0, False)] * nphi for _ in range(nt)]
    table[home] = [(0.03, False)] * nphi
    table[home][mid + 2] = (0.0, False)  # clear at the kept place only with the elbow up
    ((i, _),) = path([table], [0.0], **her)
    assert i != home  # free, the hand moves on
    assert path([table], [0.0], hold=[True], **her) == [(home, mid + 2)]  # held: phi answers
    table[home][mid - 3] = (0.0, False)
    assert path([table], [0.0], hold=[True], **her) == [(home, mid - 3)]  # down first


def step6_functions() -> dict:
    tree = ast.parse(SOURCE)
    wanted = ("high_marks", "clear_low", "pivot_need", "place_failures", "held_changes")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    names = {"CLEAR_TS": (-0.2, 0.0, 0.2, 0.4)}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


def test_step_6_finds_the_place_the_pivots_need():
    """SOLVER 20.13, item 23, step 6: per sample, the nearest place no nearer his back than the
    table's own with a clear cell whose elbow is under the line; per place, the samples
    without one; the path's changes of row."""
    f = step6_functions()
    clear, inside, under = (0.0, False), (0.02, False), (0.0, True)
    rises = [
        [[0.0, 0.0], [0.07, 0.03], [0.02, 0.02], [0.0, 0.0]],  # the low cell at t 0 is inside
        [[0.0, 0.0], [0.07, 0.07], [0.07, 0.02], [0.0, 0.0]],
    ]
    marks = f["high_marks"](rises, [0.05, 0.05])
    assert marks[0][1] == [True, False] and marks[1][2] == [True, False]
    tables = [
        [[clear, clear], [clear, inside], [clear, clear], [clear, clear]],
        [[clear, clear], [clear, clear], [under, clear], [clear, clear]],
    ]
    need = f["pivot_need"](tables, marks, [0.8, 0.8])
    assert need == [pytest.approx(0.84), pytest.approx(0.84)]
    assert f["place_failures"](tables, marks, 0, 1) == [(0.0, 2), (0.2, 0), (0.4, 0)]
    none = [[[inside, inside]] * 4] * 2
    assert f["pivot_need"](none, marks, [0.8, 0.8]) == [None, None]
    assert f["high_marks"](rises, [0.10, 0.05])[0][1] == [False, False]  # the last resort's line
    assert f["held_changes"]([(5, 6), (5, 7), (6, 7), (5, 6), (5, 6)], 0, 4) == 2


def test_step_6_in_the_clear_solve():
    """Step 6 runs inside clear_paths: never nearer his back than home, at most two passes,
    the floor out of the held stretches, the last resort's line printed sample by sample."""
    assert 'places[lo : hi + 1] = [max(x, HER_HOME["t"]) for x in places[lo : hi + 1]]' in SOURCE
    assert "for pass_ in range(2):" in SOURCE
    assert "rise = [0.0 if m in held else max(f - given[ks[m]], 0.0)" in SOURCE
    assert "lifted_spans = raised_lines(last_, ks, spc, HER_PATH_HIGH, HER_LAST_HIGH)" in SOURCE
    assert re.search(r"^HER_PATH_HIGH = 0\.05", SOURCE, re.M)
    assert re.search(r"^HER_LAST_HIGH = 0\.10", SOURCE, re.M)


def test_step_7_her_elbow_never_over_10_cm_and_shut_spans_weigh_height():
    """Step 7 (rulings 2 and 3): a cell with her elbow over HER_LAST_HIGH is out, whatever else
    is; where no cell is clear, a cm of depth weighs as two of elbow over HER_PATH_HIGH."""
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    her = {"up_cost": names["HER_UP_COST"]}
    assert names["HER_LAST_HIGH"] == 0.10 and names["HER_HIGH_COST"] == 0.5
    table = [[(0.02, False)] * nphi for _ in range(nt)]
    table[home][mid + 4] = (0.0, False)  # the only clear cell, its elbow 12 cm up
    rises = [[0.03] * nphi for _ in range(nt)]
    rises[home][mid + 4] = 0.12
    ((i, j),) = path([table], [0.0], rises=[rises], **her)
    assert rises[i][j] <= 0.10  # out: a cell 2 cm in is taken instead
    # The molinete's span: phi +45 at 1 cm in (elbow 8 cm) before phi 0 at 5 cm in (3 cm), and
    # never phi +90 (12 cm), however shallow.
    shut = [[(0.08, False)] * nphi for _ in range(nt)]
    tall = [[0.03] * nphi for _ in range(nt)]
    shut[home][mid] = (0.05, False)
    shut[home][mid + 3], tall[home][mid + 3] = (0.01, False), 0.08
    shut[home][mid + 6], tall[home][mid + 6] = (0.0, False), 0.12
    assert path([shut], [0.0], rises=[tall], shut=[True], **her) == [(home, mid + 3)]
    shut[home][mid + 3] = (0.04, False)  # 4 cm + 1.5 > 5: now the low one at 5 cm
    assert path([shut], [0.0], rises=[tall], shut=[True], **her) == [(home, mid)]


def step7_functions() -> dict:
    tree = ast.parse(SOURCE)
    wanted = (
        "index_runs",
        "raised_lines",
        "held_over",
        "held_samples",
        "early_kept",
        "rested_least",
        "off_arm",
        "mix_values",
    )
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    names = {
        "math": math,
        "ARM_PARTS": tuple(range(8)),
        "HER_REST_ON": frozenset(("right upper arm", "right forearm")),
        "HER_RAISE_EASE": 0.5,
        "HER_RAISE_JOIN": 1.0,
        "HER_ARM_NEAR": 0.03,
    }
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


def test_step_7a_the_raised_line_is_an_envelope():
    f = step7_functions()
    ks = list(range(0, 100, 2))
    flags = [k in (40, 42, 44) or k == 60 for k in ks]
    lines, spans = f["raised_lines"](flags, ks, 20.0, 0.05, 0.10)
    assert spans == [(40, 60)]  # 16 samples apart, under a count of 20: one span
    at = dict(zip(ks, lines, strict=True))
    assert at[40] == at[50] == at[60] == pytest.approx(0.10)
    assert at[36] == pytest.approx(0.08) and at[64] == pytest.approx(0.08)  # on the way up
    assert at[30] == at[70] == pytest.approx(0.05)
    lines, spans = f["raised_lines"](flags, ks, 10.0, 0.05, 0.10)
    assert spans == [(40, 44), (60, 60)]  # 16 samples are over a count of 10


def test_step_7_his_laying_is_held_over_the_span():
    f = step7_functions()
    values = [float(k) for k in range(20)]
    spans = [(8, 10, 9, 2, "7a")]
    out = f["held_over"](values, spans, lambda a, b, w: a + (b - a) * w)
    assert out[8:11] == [9.0, 9.0, 9.0]
    assert out[6] == 6.0 and out[7] == pytest.approx(7.0 + (9.0 - 7.0) * 0.5)
    assert out[12] == 12.0 and out[11] == pytest.approx(11.0 + (9.0 - 11.0) * 0.5)
    assert f["held_samples"](spans, 20) == set(range(6, 13))
    assert 'raw["his"] = held_over(raw["his"], HIS_HELD' in SOURCE
    assert 'out["his"] = tuple(held_over(v, HIS_HELD, mix_values) for v in out["his"])' in SOURCE
    assert f["mix_values"](1.0, 3.0, 0.25) == 1.5
    # ... and his laying there reads her body, not her arm (ruling 3).
    assert SOURCE.count("keep_ = not_her_arm(other, ") == 2
    assert "arm = arm_deepest(me, side, mine, on, keep_)" in SOURCE
    assert "arm = arm_deepest(me, side, mine, theirs, keep_)" in SOURCE
    # His path held there too (clear_paths' answer); item 3's place and item 17's swing not.
    assert SOURCE.count('paths["his"] = tuple(held_over(v, HIS_HELD, mix_values)') == 0
    # His table reads her arm at home as main (17.10); his holds built and off (back to Fable).
    assert re.search(r"^HIS_TABLE_READS_HER_ARM = True$", SOURCE, re.M)
    assert re.search(r"^HIS_HOLDS = False$", SOURCE, re.M)
    # Fable's rows: what in his table stopped his elbow's scan (his own depth, her arm at home).
    assert 'said += f", her arm at home {max(hers_in, 0.0) * 100:.1f} in him"' in SOURCE
    assert 'stop = f"the table ({at}{why_(phi0 + d)}; here {why_(phi0)[2:]})"' in SOURCE
    assert "HIS_HELD[:] = spans_ if HIS_HOLDS else []" in SOURCE
    assert 'arm_table("his", dancers, lp, lf, theirs, per_t, hers_, steep, HIS_TABLE_WHY)' in SOURCE


class V:
    def __init__(self, *xs):
        self.xs = xs

    def __add__(self, o):
        return V(*(a + b for a, b in zip(self.xs, o.xs, strict=True)))

    def __sub__(self, o):
        return V(*(a - b for a, b in zip(self.xs, o.xs, strict=True)))

    def __mul__(self, w):
        return V(*(a * w for a in self.xs))

    def dot(self, o):
        return sum(a * b for a, b in zip(self.xs, o.xs, strict=True))

    @property
    def length(self):
        return math.sqrt(self.dot(self))

    def angle(self, o, default):
        return math.acos(max(-1.0, min(1.0, self.dot(o) / (self.length * o.length))))


def test_step_7d_the_seat_round_the_largest_opening_is_traced():
    """Step 7d: per sample and laying, the lift given and found, its step and turn, the joint's
    held curl and how far it opened, and what the last step lifted the wrist out of."""
    tree = ast.parse(SOURCE)
    (node,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "seat_rows"]
    names = {"math": math}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    n, h = 10, ("follower", "l")
    given = {"her": [V(0.0, 0.01 * k, 0.0) for k in range(n)]}
    found = {"her": [V(0.0, 0.01 * k, 0.0) for k in range(n)]}
    found["her"][5] = V(0.02, 0.05, 0.0)
    held = {h: [{"pinky_02_l": -2.0} for _ in range(n)]}
    extra = {h: [{} for _ in range(n)]}
    extra[h][5] = {"pinky_02_l": 7.0}
    why = {("her", 5): ["index tip in the partner's tie 5.0"]}
    seats = [
        (2, given, given, {}, held, {h: [{} for _ in range(n)]}),
        (3, given, found, why, held, extra),
    ]
    joint, most, at, rows = names["seat_rows"](seats, "her", h, 0.0, 30.0, n)
    assert (joint, most, at) == ("pinky_02_l", 7.0, pytest.approx(5 / 30))
    assert [k for k, _, _ in rows] == [3, 4, 5, 6, 7]
    five = rows[2][2]
    assert five[0].startswith("laying 2 given 5.00 found 5.00 step 1.00 turn 0")
    assert "laying 3 given 5.00 found 5.39 step 2.24" in five[1]
    assert five[1].endswith("held -2 opened 7 [index tip in the partner's tie 5.0]")
    seats[-1] = (3, given, found, why, held, {h: [{} for _ in range(n)]})
    assert names["seat_rows"](seats, "her", h, 0.0, 30.0, n) is None
    assert "seat = seat_rows(seats, who, resting_hand(who)" in SOURCE


def test_step_7_her_elbow_is_capped_in_the_laying_and_shut_spans_keep_her_place():
    """Ruling 2: her elbow never over 10 cm above her shoulder joint, whatever the laying's
    elbow moves; 7b: where no cell is clear her path keeps its row of t."""
    tree = ast.parse(SOURCE)
    (node,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "elbow_excess"]
    names = {"ARMS": {"left": "l", "right": "r"}}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)

    class Bone:
        def __init__(self, z):
            self.translation = (0.0, 0.0, z)

    posed = {"upperarm_l": Bone(1.40), "lowerarm_l": Bone(1.52)}
    assert names["elbow_excess"](posed, "left", 0.10) == pytest.approx(0.02)
    assert names["elbow_excess"](posed, "left", 0.15) == 0.0
    assert SOURCE.count("me.pose_arm(side, mine, fwd, wrist, elbows[side])") == 0
    assert SOURCE.count("me.pose_arm(side, mine, fwd, targets[side], elbows[side])") == 0
    assert SOURCE.count("pose_arm_capped(me, who, side, mine, fwd, ") == 6  # item 28: settled
    assert "hold = [h or s for h, s in zip(hold, shut, strict=True)]" in SOURCE


def test_step_7_his_points_at_her_arm_are_left_out():
    off = step7_functions()["off_arm"]
    arm = [(V(0.0, 0.0, 0.0), 0.05), (V(0.3, 0.0, 0.0), 0.04)]
    assert not off(V(0.15, 0.08, 0.0), 0.01, arm)  # 8 cm from the axis: 2.5 cm off her skin
    assert off(V(0.15, 0.12, 0.0), 0.01, arm)  # 6.5 cm off it
    assert off(V(-0.10, 0.0, 0.0), 0.01, arm)  # past her shoulder's end: 4 cm off


def test_step_7e_and_ruling_2_helpers():
    f = step7_functions()
    ks = list(range(0, 40, 2))
    places = [0.6] * 10 + [0.8] * 10
    out = f["early_kept"](places, ks, [(10, 19)], 10.0, 0.5)
    assert out[8:10] == [0.8, 0.8] and out[7] == 0.6  # 5 samples, half a count, earlier
    gaps = [(-0.007, "right upper arm")] + [(0.01, "body")] * 7 + [(-0.004, "right upper arm")]
    assert f["rested_least"](gaps, 0.005) == pytest.approx(-0.004)  # the hand is not rested
    assert f["rested_least"](gaps, 0.0) == pytest.approx(-0.007)


def test_her_table_and_path_are_written_out_with_the_trace():
    """SOLVER 20.11, item 16's look: with --trace the bake writes her clear table and her path
    beside the anim file (<name>.her_table.json), to be looked at without Blender."""
    assert 'if trace and "path" in MAP_FILE:' in SOURCE
    assert '.replace(".maps.txt", ".her_table.json")' in SOURCE


def item19_functions():
    tree = ast.parse(SOURCE)
    nodes = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in ("no_clear_spans", "explain_spans")
    ]
    names = {**clear_names(), "Vector": float}  # a number is place enough for a straight line
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names["no_clear_spans"], names["explain_spans"], names


def test_the_spans_where_no_cell_is_clear_are_found_and_explained():
    """SOLVER 20.11, item 19: a stretch where no cell of a table is clear is found with the
    best cell's depth past the limit; its movement, over the path's excursion that holds it and
    a pad either side, is taken as explained (the hand goes straight across it)."""
    spans_of, explain, names = item19_functions()
    ts, phis = names["CLEAR_TS"], names["CLEAR_PHIS"]
    nt, nphi = len(ts), len(phis)
    home, mid = ts.index(0.0), nphi // 2
    clear = [[(0.0, False)] * nphi for _ in range(nt)]
    shut = [[(0.03, False)] * nphi for _ in range(nt)]
    shut[home + 2] = [(0.01, False)] * nphi  # the best cell, 1 cm past the limit
    deeper = [[(0.03, False)] * nphi for _ in range(nt)]
    deeper[home + 2] = [(0.027, False)] * nphi
    tables = [clear] * 5 + [shut, deeper] + [clear] * 5
    ks = [2 * m for m in range(len(tables))]
    path = [(home, mid)] * 4 + [(home + 1, mid + 1), (home + 2, mid), (home + 2, mid)]
    path += [(home + 1, mid)] + [(home, mid)] * 4
    found = spans_of(tables, path, [0.0] * len(tables), ks, ts, mid, 3)
    assert len(found) == 1
    k0, k1, a, b, lo, hi = found[0]
    assert (k0, k1) == (10, 12)
    assert (a, b) == (8 - 3, 14 + 3)  # the excursion, 8 to 14, and the pad
    assert lo == pytest.approx(0.01) and hi == pytest.approx(0.027)
    assert spans_of([clear] * 4, [(home, mid)] * 4, [0.0] * 4, ks[:4], ts, mid, 3) == []
    under = [[(0.0, True)] * nphi for _ in range(nt)]
    assert math.isinf(spans_of([under], [(home, mid)], [0.0], [0], ts, mid, 3)[0][5])
    hand = [(c / 10, 0.0) for c in range(0, 30)]
    hand = [(c, 0.03 if 1.0 <= c <= 1.4 else y) for c, y in hand]
    flat = explain(hand, [(0.95, 1.45)])
    assert max(y for _, y in flat) == 0.0  # the excursion is gone
    ramp = [(c / 10, c / 100) for c in range(0, 30)]
    straight = [y for _, y in explain(ramp, [(1.0, 1.5)])]
    assert straight == pytest.approx([y for _, y in ramp])  # a straight line stays
    assert explain(ramp, [(0.0, 0.5)])[0][1] == pytest.approx(0.06)  # held at the clip's end


def test_his_path_stays_on_her_back_whatever_is_clear_past_his_tracks_end():
    """SOLVER 17.17: his track ends at HIS_T_MOST. On a table whose only clear cells lie past
    it, his path keeps to the rows given, however deep they are; with every row given it is
    the path as before, up the leg to her upper arm."""
    path, names = path_function()
    ts, his = names["CLEAR_TS"], names["HIS_TS"]
    assert his == tuple(t for t in ts if t <= names["HIS_T_MOST"] + 1e-9)
    assert names["HIS_T_MOST"] == pytest.approx(0.2) and len(his) == 7 and 0.0 in his
    nt, nphi = len(ts), len(names["CLEAR_PHIS"])
    home = ts.index(0.0)
    beyond = [[(0.0 if ts[i] > 0.5 else 0.03, False)] * nphi for i in range(nt)]
    wish = [0.0] * 8
    found = path([beyond] * 8, wish, ts=his)
    assert all(i < len(his) for i, _ in found)
    assert all(i == home for i, _ in found)  # nothing clear to buy: it stays at the wish
    everything = path([beyond] * 8, wish)
    assert max(ts[i] for i, _ in everything) > 0.5  # the leg, as before 17.17
    assert everything == path([beyond] * 8, wish, ts=ts)


def held_functions():
    """SOLVER 17.18's held curl and thumb lay, compiled out of the bake."""
    tree = ast.parse(SOURCE)
    names: dict = {}
    for fn in ("slew_envelope", "held_curls", "held_lays"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["held_curls"], names["held_lays"]


def _changes(values):
    return max((abs(b - a) for a, b in zip(values, values[1:], strict=False)), default=0.0)


def test_a_held_curl_is_never_above_what_was_found_and_moves_slowly():
    held, _ = held_functions()
    found = [30, 35, 10, 40, 40, 5, 38, 30, 25, 50, 12, 45] * 4
    for window in (None, 0, 3, 10):
        out = held([float(f) for f in found], window, 1.5)
        assert all(h <= f + 1e-12 for h, f in zip(out, found, strict=True))
        assert _changes(out) <= 1.5 + 1e-12


def test_a_rise_shorter_than_the_window_leaves_the_curl_flat():
    held, _ = held_functions()
    found = [20.0] * 10 + [35.0] * 4 + [20.0] * 10
    assert held(found, 6, 1.5) == [20.0] * 24
    assert held([12.0] * 30, 6, 1.5) == [12.0] * 30  # a constant stays
    assert held([12.0] * 30, None, 1.5) == [12.0] * 30


def test_the_clip_as_window_gives_one_curl():
    held, _ = held_functions()
    found = [float(20 + 10 * math.sin(k / 3)) for k in range(60)]
    out = held(found, None, 1.5)
    assert len(set(out)) == 1 and out[0] == pytest.approx(min(found))


def test_an_opening_under_straight_inside_the_window_is_the_value_kept():
    """17.19 A: a joint opened to -6 at one sample is held at -6 over the window either side,
    reached and left at 1.5 a sample outside it; with the clip as window, -6 throughout."""
    held, _ = held_functions()
    found = [6.0] * 20 + [-6.0] + [6.0] * 20
    out = held(found, 8, 1.5)
    assert out[12:29] == [-6.0] * 17
    assert out[11] == -4.5 and out[29] == -4.5 and out[3] == 6.0 and out[37] == 6.0
    assert _changes(out) <= 1.5 + 1e-12
    assert held(found, None, 1.5) == [-6.0] * len(found)


def test_a_draped_thumb_keeps_its_greatest_lay():
    """The thumb's turn toward the index: the greatest over the window, never less than found,
    changed at most the step a sample."""
    _, lays = held_functions()
    found = [0.0] * 10 + [26.0] + [0.0] * 10 + [13.0] * 3 + [0.0] * 20
    for window in (None, 4):
        out = lays(found, window, 1.5)
        assert all(o >= f for o, f in zip(out, found, strict=True))
        assert _changes(out) <= 1.5 + 1e-12
    assert lays(found, None, 1.5) == [26.0] * len(found)
    out = lays(found, 4, 1.5)
    assert out[6:15] == [26.0] * 9 and out[0] == 26.0 - 6 * 1.5
    assert lays([5.0] * 12, 4, 1.5) == [5.0] * 12


def keep_functions():
    """SOLVER 17.18's window and kept curls of a hand, compiled out of the bake."""
    tree = ast.parse(SOURCE)
    names: dict = {"math": math, "THUMB_LAY": "thumb_lay"}
    for name in ("CURL_HOME", "CURL_WINDOW"):
        names[name] = constant(name)
    for fn in ("slew_envelope", "held_curls", "held_lays", "keep_curls", "curl_window"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names


def test_a_hand_at_home_keeps_one_curl_and_a_travelling_one_a_window():
    names = keep_functions()
    window = names["curl_window"]
    assert window(None, 30) == (None, None)  # the grip: the clip
    still = [(0.1 + 0.001 * (k % 3), 0.2, 0.3) for k in range(40)]
    assert window(still, 30)[0] is None and window(still, 30)[1] < names["CURL_HOME"]
    away = still + [(0.15, 0.2, 0.3)]
    w, most = window(away, 30)
    assert w == round(names["CURL_WINDOW"] * 30) and most == pytest.approx(0.05)


def test_a_hands_curls_are_kept_joint_by_joint_and_the_thumb_lays_the_other_way():
    names = keep_functions()
    found = [{"index_01_r": 20.0 + (k % 2) * 5, "thumb_lay": 10.0 * (k == 5)} for k in range(12)]
    kept = names["keep_curls"](found, None, 1.5)
    assert {d["index_01_r"] for d in kept} == {20.0}
    assert kept[5]["thumb_lay"] == 10.0 and kept[0]["thumb_lay"] == 10.0  # the greatest, held


def test_a_direction_that_shakes_reads_its_turn_and_its_there_and_backs():
    """17.19, 4d's print: a palm turning 4 degrees one way and back each sample; a steady turn
    of 1 degree a sample reads 1, nothing over 2, no there-and-back."""
    tree = ast.parse(SOURCE)
    names: dict = {"math": math}
    node = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "direction_moves"
    )
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    moves = names["direction_moves"]

    def at(deg):
        return (math.cos(math.radians(deg)), math.sin(math.radians(deg)), 0.0)

    big, k, share, backs = moves([at(4 * (i % 2)) for i in range(9)])
    assert big == pytest.approx(4.0) and share == 1.0 and backs == 7
    big, k, share, backs = moves([at(i) for i in range(9)])
    assert big == pytest.approx(1.0) and share == 0.0 and backs == 0
    big, k, share, backs = moves([at(4 * (i % 2)) for i in range(9)], 2)
    assert big == pytest.approx(0.0, abs=1e-6)  # every other sample: the same direction


def test_a_shaking_laid_target_is_held_at_its_mean():
    """17.19, 4d: a palm shaking 4 degrees each sample is given its mean, unit, and the fingers
    stay square to it; a steady target stays as it is."""
    tree = ast.parse(SOURCE)
    names: dict = {"math": math}
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "mean_targets")
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    mean = names["mean_targets"]
    assert constant("HOLD_AROUND") == 0.25

    def palm(deg):
        r = math.radians(deg)
        return (0.0, math.sin(r), -math.cos(r))

    targets = [((0.1, 0.2, 0.3), palm(4 * (k % 2)), (1.0, 0.0, 0.0)) for k in range(31)]
    out = mean(targets, 7)
    for wrist, p, f in out[7:-7]:
        assert wrist == pytest.approx((0.1, 0.2, 0.3))
        assert math.sqrt(_dot(p, p)) == pytest.approx(1.0)
        assert abs(_dot(p, f)) < 1e-9 and math.sqrt(_dot(f, f)) == pytest.approx(1.0)
        assert _deg(p, palm(2)) < 0.2  # the mean of 0 and 4, within an odd window's lean
    steady = [((0.0, 0.0, 0.0), (0.0, 0.0, -1.0), (1.0, 0.0, 0.0))] * 9
    assert mean(steady, 3) == steady


def test_a_steep_forearm_costs_the_path_nothing():
    """SOLVER 17.17, ruling 4: 17.16's steep cost is withdrawn. The table still measures how
    steep each cell's forearm is, and the path is the one it takes without that measure."""
    path, names = path_function()
    assert names["CLEAR_STEEP_COST"] == 0.0
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    home, mid = names["CLEAR_TS"].index(0.0), nphi // 2
    clear = [[(0.0, False)] * nphi for _ in range(nt)]
    steep = [[[0.0] * nphi for _ in range(nt)]]
    steep[0][home] = [20.0] * nphi
    steep[0][home - 1] = [20.0] * nphi
    assert path([clear], [0.0], steep=steep) == [(home, mid)] == path([clear], [0.0])


def hinge_functions():
    """SOLVER 17.18's hinge, compiled out of the bake."""
    tree = ast.parse(SOURCE)
    names: dict = {"math": math}
    for fn in ("finger_hinge", "curl_chain"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["finger_hinge"], names["curl_chain"]


def test_a_finger_closes_about_one_hinge():
    """SOLVER 17.18: joints given 70, 60 and 40 turn the fingertip 170 degrees one way, in one
    plane. Taken joint by joint across the bone as carried, the third joint's axis flips once
    the bone has passed the palm's normal, and it bends back: 90."""
    hinge, chain = hinge_functions()
    palm = (0.0, 0.0, -1.0)  # out of the palm: the finger closes toward -z
    straight = [(0.0, 0.0, 0.0), (0.04, 0.0, 0.0), (0.07, 0.0, 0.0), (0.095, 0.0, 0.0)]
    axis = hinge((1.0, 0.0, 0.0), palm)
    curled = chain(straight, axis, (70.0, 60.0, 40.0))
    last = tuple(b - a for a, b in zip(curled[2], curled[3], strict=True))
    assert _deg(last, (1.0, 0.0, 0.0)) == pytest.approx(170.0, abs=1e-6)
    assert all(abs(_dot(p, axis)) < 1e-12 for p in curled)  # in the plane across the hinge
    assert curled[1][2] < 0  # toward the palm
    # Today: each joint about its own bone across the palm.
    old = [tuple(p) for p in straight]
    for j, deg in enumerate((70.0, 60.0, 40.0)):
        bone = tuple(b - a for a, b in zip(old[j], old[j + 1], strict=True))
        old = old[:j] + chain(old[j:], hinge(bone, palm), (deg,))
    last = tuple(b - a for a, b in zip(old[2], old[3], strict=True))
    assert _deg(last, (1.0, 0.0, 0.0)) == pytest.approx(90.0, abs=1e-6)


def test_a_fingers_hinge_is_the_hand_s_whatever_the_curls():
    """The hinge is taken from the first bone straight as the hand carries it: the same hand
    pose gives the same axis, however the finger was curled before."""
    hinge, chain = hinge_functions()
    palm = _unit((0.2, -0.1, -1.0))
    along = _unit((1.0, 0.3, 0.1))
    axis = hinge(along, palm)
    assert abs(_dot(axis, along)) < 1e-12 and abs(_dot(axis, palm)) < 1e-12
    for curls in ((0.0, 0.0, 0.0), (35.0, 50.0, 30.0), (-15.0, 0.0, 0.0)):
        straight = [tuple(c * t for c in along) for t in (0.0, 0.04, 0.07, 0.095)]
        chain(straight, axis, curls)
        assert hinge(along, palm) == axis
    assert hinge(palm, palm) is None


def test_the_publish_gate_refuses_a_clip_left_inside_the_partner(tmp_path):
    import json

    from tango_sergeant import release

    (tmp_path / "ok.anim.json").write_text(json.dumps({"roles": {}}), encoding="utf-8")
    fail = {"samples": 3, "deepest_cm": 1.2, "where": "her: ring tip in the partner's body"}
    (tmp_path / "bad.anim.json").write_text(
        json.dumps({"roles": {}, "clear_fail": fail}), encoding="utf-8"
    )
    found = release.uncleared_clips(tmp_path, ["ok", "bad"])
    assert len(found) == 1 and found[0].startswith("bad: 3 samples") and "--without bad" in found[0]


def home_function():
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "map_home")
    names = {"math": math}
    for name in ("MAP_T_COST", "CLEAR_FAIL_DEPTH"):
        line = re.search(rf"^{name} = (.+?)(  #.*)?$", SOURCE, re.M)
        names[name] = eval(line.group(1), names)
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["map_home"]


def test_home_is_the_clear_cell_with_clear_neighbours_nearest_the_wish():
    """SOLVER 17.8: a clear cell with an inside neighbour is no home; phi wraps round the
    circle; no home at all stops the bake (None). 20.13 item 23: her elbow first, a step of phi
    weighing five places of t (17.8 had the reverse)."""
    home = home_function()
    clear, inside, under = (0.0, "", False, 0.7), (0.05, "", False, 0.7), (0.0, "", True, 0.7)
    rows = [[clear] * 24 for _ in range(21)]
    assert home(rows, 0.5) == (10, 0)
    rows[10][1] = inside  # the wished cell's neighbour inside: the wish is not home
    assert home(rows, 0.5) == (8, 0)  # two places of t (2) before phi -15 deg (10, 23: 5)
    rows = [[clear] * 24 for _ in range(21)]
    for j in (23, 0, 1):
        rows[9][j] = under  # under his arm is not clear either
    assert home(rows, 0.5) == (11, 0)  # one place of t on (1) before phi 45 deg (10, 3: 15)
    rows = [[clear] * 24 for _ in range(21)]
    for i in range(21):
        rows[i][1] = inside  # every place: her elbow must turn, the least way round
    assert home(rows, 0.5) == (10, 23)  # phi -15 deg (5), at the wished place
    assert home([[inside] * 24 for _ in range(21)], 0.5) is None


def test_each_shoe_vertex_counts_for_the_nearer_foot_flat_or_tipped():
    # SOLVER 18.4, 1: both shoes are one mesh; a vertex goes to the nearer ball in plan.
    import numpy as np

    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "shoe_lows")
    names = {"SHOE_TIPPED": math.radians(10), "math": math}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    feet = {
        "LF": {"ball": [[0.0, 0.1, 0.0]], "pitch": [0.0]},
        "RF": {"ball": [[0.0, -0.1, 0.02]], "pitch": [-math.radians(35)]},
    }
    co = np.array([[0.02, 0.1, -0.001], [0.0, 0.12, 0.01], [0.05, -0.1, -0.006]])
    lows = names["shoe_lows"](co, feet, 0)
    assert lows["flat"] == pytest.approx(-0.001)
    assert lows["tipped"] == pytest.approx(-0.006)


def test_the_hand_pushed_out_at_the_second_look_is_the_hand_and_fingers_of_one_side():
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "hand_bones")
    pattern = re.search(r'^HAND_BONE = re\.compile\((r".*")\)$', SOURCE, re.M)
    assert pattern
    names = {"HAND_BONE": re.compile(ast.literal_eval(pattern.group(1)))}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    posed = dict.fromkeys(
        ["hand_r", "thumb_01_r", "index_03_r", "pinky_02_r", "hand_l", "middle_01_l"]
        + ["lowerarm_r", "upperarm_r", "spine_03", "handle_r"]
    )
    assert sorted(names["hand_bones"](posed, "r")) == [
        "hand_r",
        "index_03_r",
        "pinky_02_r",
        "thumb_01_r",
    ]
    assert sorted(names["hand_bones"](posed, "l")) == ["hand_l", "middle_01_l"]


def toe_flat():
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "toe_flat")
    names = {"TOE_FLAT_BAND": constant("TOE_FLAT_BAND"), "TOE_EASE": int(constant("TOE_EASE"))}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["toe_flat"]


def test_the_toes_leave_the_floor_over_several_samples():
    """The ball leaves the floor in two samples; the toes ease from flat to rigid over
    TOE_EASE, never more than a share of the way in one sample."""
    flat = toe_flat()
    zs = [0.0] * 20 + [0.01, 0.02] + [0.03] * 20
    w = [flat(zs, k) for k in range(len(zs))]
    assert w[0] == 1.0 and w[19] == 1.0 and w[-1] == 0.0
    steps = [abs(b - a) for a, b in zip(w, w[1:], strict=False)]
    assert max(steps) <= 1.0 / (constant("TOE_EASE") + 1) + 1e-9
    assert all(b <= a for a, b in zip(w[19:], w[20:], strict=False))


def test_toes_flat_on_a_still_ball_and_rigid_in_the_air():
    flat = toe_flat()
    assert flat([0.0] * 5, 2) == 1.0
    assert flat([0.05] * 5, 2) == 0.0
    assert flat([0.005] * 30, 15) == pytest.approx(0.5)


def toe_lift():
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "toe_lift")
    found = re.search(r"^TOE_PITCH_RATE = math\.radians\(([0-9.]+)\)", SOURCE, re.M)
    assert found
    names = {"math": math, "TOE_PITCH_RATE": math.radians(float(found.group(1)))}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["toe_lift"], names["TOE_PITCH_RATE"]


def test_the_toes_come_down_from_a_tip_toe_over_several_samples():
    """molinete_right: as the ball left the floor her toes' need fell from 70 degrees to none in
    one sample (48 degrees in one anim sample); their pitch now changes by TOE_PITCH_RATE a
    sample at most, either way, the toes only ever kept up: they come down later, and go up
    earlier."""
    lift, rate = toe_lift()
    pitches = [math.radians(60)] * 10 + [math.radians(-40)] * 30
    up = [lift(pitches, k, pitches[k]) for k in range(len(pitches))]
    assert up[:10] == pitches[:10] and up[-1] == pitches[-1]
    assert all(u >= p for u, p in zip(up, pitches, strict=True))
    falls = [a - b for a, b in zip(up, up[1:], strict=False)]
    assert max(falls) <= rate + 1e-12
    rises = list(reversed(pitches))
    up = [lift(rises, k, rises[k]) for k in range(len(rises))]
    assert up[-10:] == rises[-10:] and all(u >= p for u, p in zip(up, rises, strict=True))
    assert max(b - a for a, b in zip(up, up[1:], strict=False)) <= rate + 1e-12


def test_steady_toes_are_left_as_they_are():
    lift, rate = toe_lift()
    slow = [math.sin(k / 10) * 0.5 for k in range(60)]  # at most 0.05 rad a sample
    assert rate > 0.05
    assert [lift(slow, k, slow[k]) for k in range(60)] == slow
    # The pitch as posed is the bake's own, the others read from the poses.
    assert lift([0.0, 0.0, 0.0], 1, 0.3) == 0.3


def fingers_from_arm():
    """SOLVER 17.16's rule (ruling after item 0), compiled out of the bake with its values."""
    tree = ast.parse(SOURCE)
    node = next(
        n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "fingers_from_arm"
    )
    names = {"math": math, "WISH_FULL": constant("WISH_FULL")}
    for name in ("WRIST_SIDE", "WRIST_BEND", "WRIST_POLE"):
        found = re.search(rf"^{name} = math\.radians\(([0-9.]+)\)", SOURCE, re.M)
        assert found, name
        names[name] = math.radians(float(found.group(1)))
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    return names["fingers_from_arm"], names


def _dot(a, b):
    return sum(x * y for x, y in zip(a, b, strict=True))


def _unit(v):
    n = math.sqrt(_dot(v, v))
    return tuple(c / n for c in v)


def _deg(a, b):
    return math.degrees(math.acos(max(-1.0, min(1.0, _dot(_unit(a), _unit(b))))))


OUT = (0.0, 0.0, 1.0)  # the surface z = 0, its outside up


def _forearm(elevation: float, heading: float = 0.0) -> tuple:
    """A forearm ``elevation`` degrees off the surface, heading ``heading`` degrees round from
    +x, going into the surface (as his does into her back)."""
    e, h = math.radians(elevation), math.radians(heading)
    return (math.cos(e) * math.cos(h), math.cos(e) * math.sin(h), -math.sin(e))


def _on_surface(heading: float) -> tuple:
    h = math.radians(heading)
    return (math.cos(h), math.sin(h), 0.0)


def _psi(fingers, axis) -> float:
    """The fingers' angle on the surface from the forearm's projection, about OUT, degrees."""
    u = _unit((axis[0], axis[1], 0.0))
    across = (-u[1], u[0], 0.0)
    return math.degrees(math.atan2(_dot(across, fingers), _dot(u, fingers)))


def _clamped(axis, fingers, most):
    """The fingers as pose_hand points them: brought to ``most`` of the forearm, no further."""
    a, f = _unit(axis), _unit(fingers)
    bend = math.acos(max(-1.0, min(1.0, _dot(a, f))))
    if bend <= most:
        return f
    ortho = _unit(tuple(x - y * _dot(a, f) for x, y in zip(f, a, strict=True)))
    return tuple(math.cos(most) * x + math.sin(most) * y for x, y in zip(a, ortho, strict=True))


@pytest.mark.parametrize(
    ("elevation", "wish", "share"),
    [(0, 0, 1.0), (10, -30, 0.5), (20, 70, 0.8), (38, 74.9, 1.0), (45, -74.9, 0.6), (55, 60, 1)],
)
def test_his_fingers_are_the_laid_fingers_where_the_wrist_reaches_them(elevation, wish, share):
    """17.16, ruling, acceptance 1: in reach (|D| at most 75, share at least 0.5, elevation at
    most 55) the function returns the vector it is given, equal, not near."""
    rule, _ = fingers_from_arm()
    laid = _on_surface(wish + 20)  # the forearm heads 20 degrees round
    fingers, palm, e, bend = rule(_forearm(elevation, 20), OUT, laid, share)
    assert fingers is laid
    assert math.degrees(e) == pytest.approx(elevation)
    assert math.degrees(bend) == pytest.approx(_deg(_forearm(elevation, 20), laid))


def test_the_square_pose_is_in_reach():
    """Item 0's numbers at the square pose: e 38.5, D -50, share 0.97: the hand at home is
    today's."""
    rule, _ = fingers_from_arm()
    laid = _on_surface(-50)
    assert rule(_forearm(38.5), OUT, laid, 0.97)[0] is laid


def _laid_on(out, rng):
    """A random direction laid on the surface across ``out``."""
    while True:
        v = tuple(rng.gauss(0, 1) for _ in range(3))
        v = tuple(x - c * _dot(v, out) for x, c in zip(v, out, strict=True))
        if _dot(v, v) > 1e-6:
            return _unit(v)


def _any_unit(rng):
    while True:
        v = tuple(rng.gauss(0, 1) for _ in range(3))
        if _dot(v, v) > 1e-6:
            return _unit(v)


def test_his_fingers_are_never_more_than_a_right_angle_from_his_forearm():
    """17.16, ruling, acceptance 1: below WRIST_POLE, for any forearm, surface, laid fingers and
    share, so that pose_hand's clamp always has a defined turn."""
    import random

    rule, names = fingers_from_arm()
    rng = random.Random(1716)
    seen = 0
    for _ in range(20000):
        axis, out = _any_unit(rng), _any_unit(rng)
        fingers, palm, e, bend = rule(axis, out, _laid_on(out, rng), rng.random())
        if fingers is None:
            assert e > names["WRIST_POLE"] and bend is None
            continue
        seen += 1
        assert _deg(axis, fingers) <= 90 + 1e-9
        assert _deg(axis, fingers) == pytest.approx(math.degrees(bend), abs=1e-6)
    assert seen > 15000


def test_fingers_laid_just_either_side_of_behind_the_forearm_give_the_same_hand():
    """17.16, ruling, acceptance 1: the flip. Laid 179 and 181 degrees round from the forearm,
    the two hands as pose_hand clamps them are within 2 degrees, at any elevation and share."""
    rule, names = fingers_from_arm()
    worst = 0.0
    for elevation in range(0, 80, 2):
        for share in (1.0, 0.8, 0.5, 0.2):
            axis = _forearm(elevation)
            a = rule(axis, OUT, _on_surface(179), share)[0]
            b = rule(axis, OUT, _on_surface(181), share)[0]
            most = names["WRIST_BEND"]
            worst = max(worst, _deg(_clamped(axis, a, most), _clamped(axis, b, most)))
    assert worst <= 2.0


@pytest.mark.parametrize(("lowest", "highest", "most"), [(0, 55, 3.2), (55, 70, 5.0)])
def test_a_degree_of_forearm_turns_his_hand_a_few_degrees(lowest, highest, most):
    """17.16, ruling, acceptance 1: the forearm turned 1 degree any way: the clamped fingers at
    most 3.2 degrees from where they were up to 55 of elevation, at most 5 up to 70."""
    import random

    rule, names = fingers_from_arm()
    rng = random.Random(lowest)
    limit = names["WRIST_BEND"]
    worst = 0.0
    tried = 0
    while tried < 20000:
        e = rng.uniform(lowest, highest)
        axis = _forearm(e, rng.uniform(-180, 180))
        laid = _on_surface(rng.uniform(-180, 180))
        share = rng.choice((1.0, 0.97, 0.8, 0.66, 0.5, 0.3, 0.1))
        k = _any_unit(rng)  # a degree about any axis (Rodrigues)
        c, s = math.cos(math.radians(1)), math.sin(math.radians(1))
        kx = (k[1] * axis[2] - k[2] * axis[1], k[2] * axis[0] - k[0] * axis[2])
        kx = (*kx, k[0] * axis[1] - k[1] * axis[0])
        turned = tuple(
            a * c + x * s + kk * _dot(k, axis) * (1 - c)
            for a, x, kk in zip(axis, kx, k, strict=True)
        )
        if math.degrees(math.asin(min(1.0, abs(turned[2])))) > highest:
            continue
        tried += 1
        f1 = _clamped(axis, rule(axis, OUT, laid, share)[0], limit)
        f2 = _clamped(turned, rule(turned, OUT, laid, share)[0], limit)
        worst = max(worst, _deg(f1, f2))
    assert worst <= most


def test_a_wish_standing_on_the_surface_gives_the_forearm_laid_on_it():
    """17.16, ruling, acceptance 1: a share of 0 gives the forearm's projection."""
    rule, _ = fingers_from_arm()
    fingers, _, _, bend = rule(_forearm(30, 50), OUT, _on_surface(-100), 0.0)
    assert fingers == pytest.approx(_on_surface(50), abs=1e-9)
    assert math.degrees(bend) == pytest.approx(30)


@pytest.mark.parametrize(
    ("elevation", "d", "share", "psi"), [(28, 139, 0.79, 29.0), (8, -110, 0.66, -50.0)]
)
def test_the_two_worst_samples_of_item_0(elevation, d, share, psi):
    """back_ochos at count 2.40 and molinete_right at 5.90: psi 29 and -50 (within 1 degree);
    the asked bend 40 and 50, was 130 and 166."""
    rule, _ = fingers_from_arm()
    axis = _forearm(elevation)
    fingers, _, _, bend = rule(axis, OUT, _on_surface(d), share)
    assert _psi(fingers, axis) == pytest.approx(psi, abs=1.0)
    assert math.degrees(bend) == pytest.approx(
        math.degrees(math.acos(math.cos(math.radians(elevation)) * math.cos(math.radians(psi)))),
        abs=1.0,
    )


def test_the_palm_comes_back_as_given():
    rule, _ = fingers_from_arm()
    out = (0.1, -0.2, 0.9)
    for laid in (_on_surface(0), _on_surface(170)):
        assert rule(_forearm(30), out, laid, 0.9)[1] == (-0.1, 0.2, -0.9)


@pytest.mark.parametrize("elevation", [56, 62, 70, 79])
def test_a_steep_forearm_brings_the_fingers_toward_it(elevation):
    """Over WRIST_BEND of elevation the fingers are at most 90 * (90 - e) / (90 - WRIST_BEND)
    degrees from the forearm: 90 at the edge, a straight wrist at 90."""
    rule, names = fingers_from_arm()
    axis = _forearm(elevation)
    cap = 90 * (90 - elevation) / (90 - math.degrees(names["WRIST_BEND"]))
    for d in (0, 40, 75, 120):
        fingers, _, _, bend = rule(axis, OUT, _on_surface(d), 1.0)
        assert _deg(axis, fingers) <= cap + 1e-9
        assert _deg(axis, fingers) == pytest.approx(math.degrees(bend), abs=1e-6)


def test_above_the_pole_the_hand_keeps_its_turn():
    rule, _ = fingers_from_arm()
    fingers, palm, _, bend = rule(_forearm(85), OUT, _on_surface(0), 1.0)
    assert fingers is None and bend is None and palm == (-0.0, -0.0, -1.0)


def test_her_place_is_one_line_of_how_far_her_shoulder_is_from_his():
    # SOLVER 20.11, item 11: her hand's place along her track follows her give, the distance of
    # her shoulder joint from his, by one straight line over the clip: the reach rule's places
    # fitted, never back toward his back as she goes out, level when the shoulders stay put.
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "give_line")
    names = {"GIVE_STILL": constant("GIVE_STILL")}
    exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    line = names["give_line"]
    dists = [0.30 + 0.01 * k for k in range(20)]
    a, b = line(
        dists, [0.5 + 2.0 * (d - 0.30) + (0.03 if k % 2 else -0.03) for k, d in enumerate(dists)]
    )
    assert b == pytest.approx(2.0, abs=0.1) and a + b * 0.30 == pytest.approx(0.5, abs=0.03)
    a, b = line(dists, [0.9 - (d - 0.30) for d in dists])
    assert b == 0.0 and a == pytest.approx(0.9 - 0.095)
    a, b = line([0.30, 0.301, 0.299] * 5, [0.6, 0.7, 0.5] * 5)
    assert (a, b) == (pytest.approx(0.6), 0.0)
    assert "eased(resample(ks, early, n), spc, HER_EASE if not runs else HER_KEPT_EASE)" in SOURCE
    assert (
        "unexplained.append(" in SOURCE and "what neither her give nor her floor explains" in SOURCE
    )


def test_her_floor_holds_her_hand_out_of_him():
    # SOLVER 20.11, item 14 (ruled): in the ochos her hand's clearance wins over her give. Her
    # place is the give's line held no nearer his back than the least place her clear table
    # allows; that floor rises ahead of a close pivot and falls after it, never under itself.
    tree = ast.parse(SOURCE)
    wanted = ("floor_place", "running_max", "running_mean", "eased_floor")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    ts = tuple(i / 5 - 1 for i in range(11))
    names = {"CLEAR_TS": ts}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    floor_place, eased_floor = names["floor_place"], names["eased_floor"]
    clear, inside, under = (0.0, False), (0.02, False), (0.0, True)
    rows = [[clear] * 3 for _ in ts]
    assert floor_place(rows, 0.6) == 0.0  # her give's place is clear: no floor
    rows = [[inside, under, inside] if t < 0.3 else [inside, clear, inside] for t in ts]
    assert floor_place(rows, 0.6) == pytest.approx(0.6 + 0.4 * 0.4)  # the first clear row out
    assert floor_place([[clear] * 3 if t < 0 else [inside] * 3 for t in ts], 0.6) == 0.0
    raw = [0.0] * 120
    raw[60:66] = [0.8] * 6  # one close pivot
    eased = eased_floor(raw, 30, 0.5)
    assert all(e >= r - 1e-9 for e, r in zip(eased, raw, strict=True))
    assert eased[54] > 0.0 and eased[71] > 0.0 and eased[30] == 0.0 and eased[100] == 0.0
    top = eased.index(max(eased))
    assert all(a <= b + 1e-12 for a, b in zip(eased[:top], eased[1 : top + 1], strict=True))
    assert all(a >= b - 1e-12 for a, b in zip(eased[top:-1], eased[top + 1 :], strict=True))
    assert "floor_place(rows, given[ks[m]])" in SOURCE
    assert "rise = [0.0 if m in held else max(f - given[ks[m]], 0.0) for m, f in" in SOURCE
    assert "HER_BASE[:] = [min(b + f, 1.0) for b, f in zip(given, floor, strict=True)]" in SOURCE


def test_an_untrusted_reading_is_not_the_worst_arm():
    """SOLVER 17.13 and 20.11, item 15: a part read inside the partner with the nearest face
    over POSED_TRUST away counts neither way, in the worst arm and hand as well; it is named
    beside the arm's line as left out. back_ochos' 8.6 cm at 3.70 was such a reading: the
    renders show his forearm on her, and the probe had it 0.4 cm."""
    tree = ast.parse(SOURCE)
    node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "Contacts")
    parts_node = next(
        n
        for n in tree.body
        if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", None) == "ARM_PARTS"
    )
    names: dict = {"math": math, "CLEAR_FAIL_DEPTH": constant("CLEAR_FAIL_DEPTH")}
    exec(compile(ast.Module([parts_node, node], []), str(BAKE), "exec"), names)
    parts = names["ARM_PARTS"]
    contacts = names["Contacts"](30.0, 0.0)
    clear = [(0.02, p, "body", 0.02, True) for p in parts] + [(0.0, "palm", "body", 0.0, True)]
    flash = list(clear)
    k = parts.index(next(p for p in parts if p.startswith("forearm")))
    flash[k] = (-0.086, parts[k], "body", -0.004, False)  # read inside, the side in doubt
    shallow = list(clear)
    shallow[k] = (-0.006, parts[k], "body", -0.004, True)
    contacts.posed({(0, "his"): clear, (1, "his"): flash, (2, "his"): shallow})
    assert contacts.worst_arm["his"][0] == pytest.approx(0.006)  # the trusted reading
    assert contacts.arm_doubt["his"][0] == pytest.approx(0.086)
    assert len(contacts.untrusted) == 1
    assert [round(f[3], 3) for f in contacts.fails] == [0.006]


def test_the_heads_nearness_is_held():
    # SOLVER 20.11, items 13 and 17 (ruled): no head nearer the partner than 2 cm anywhere, one
    # tier. The collect before the neck (1.7 cm) warns; the right molinete's 3.0 cm on her
    # forward step and the back ochos' 3.6 cm in the close embrace do not.
    tree = ast.parse(SOURCE)
    nodes = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef) and n.name in ("step_at", "head_floor")
    ]
    names = {"HEAD_NEAR": constant("HEAD_NEAR")}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    head_floor, step_at = names["head_floor"], names["step_at"]
    steps = [
        {"land": 9.0, "what": "molinete_right step 6, side"},
        {"land": 10.0, "what": "molinete_right step 7, fwd"},
        {"land": 14.0, "what": "molinete_right step 10, close"},
        {"land": 16.0, "what": "rest step, close"},
    ]
    far = [(c / 10, -0.08) for c in range(80, 160)]

    def at(count: float, depth: float) -> list:
        return [(c, depth if abs(c - count) < 1e-9 else d) for c, d in far]

    assert head_floor(at(10.0, -0.030)) == ((pytest.approx(-0.030), 10.0), None)
    assert head_floor(at(12.0, -0.036))[1] is None
    assert head_floor(at(14.1, -0.017))[1] == (14.1, pytest.approx(0.017))  # the old collect
    assert head_floor(at(10.0, 0.002))[1] == (10.0, pytest.approx(-0.002))  # inside
    assert step_at(steps, 14.1) == "rest step, close"
    assert step_at(steps, 9.5) == "molinete_right step 7, fwd"
    assert "head_floor(head_near[role])" in SOURCE and "HEAD_NEAR_STEP" not in SOURCE


def step8_functions() -> dict:
    tree = ast.parse(SOURCE)
    wanted = ("sample_runs", "room_spans", "blend_in", "path_out", "resample", "running_mean")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    names = {"math": math, "CLEAR_TS": tuple(i / 5 - 1 for i in range(11))}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


def test_step_8_his_room_is_the_runs_widened_and_his_path_eased_into_it():
    f = step8_functions()
    # Runs a count (here 10 samples) or less apart are one; widened by 5 each side.
    runs, rooms = f["room_spans"]([20, 21, 22, 30, 31, 60], 10, 5, 70)
    assert runs == [(20, 31), (60, 60)]
    assert rooms == [(15, 36), (55, 65)]
    _, rooms = f["room_spans"]([2, 66], 10, 5, 70)
    assert rooms == [(0, 7), (61, 69)]
    runs, rooms = f["room_spans"]([10, 21], 10, 5, 70)  # widened, they meet: one room
    assert runs == [(10, 10), (21, 21)] and rooms == [(5, 26)]
    base, other = [0.0] * 20, [1.0] * 20
    out = f["blend_in"](base, other, [(8, 10)], 3)
    assert out[8:11] == [1.0, 1.0, 1.0]
    assert out[7] == 0.75 and out[6] == 0.5 and out[5] == 0.25 and out[4] == 0.0
    assert out[11] == 0.75 and out[14] == 0.0
    assert f["blend_in"](base, other, [], 3) == base
    # path_out is clear_paths' own conversion of a path's cells to every sample.
    phis = tuple(math.radians(10 * j - 60) for j in range(13))
    t, phi = f["path_out"]([(5, 6), (5, 8)], [0.0, 0.0], [0, 2], 3, 0, phis)
    assert t == [0.0, 0.0, 0.0]
    assert phi == pytest.approx([0.0, math.radians(10), math.radians(20)])


def test_step_8_her_arm_blocks_his_scan_and_a_run_is_his_room_by_its_most():
    tree = ast.parse(SOURCE)
    wanted = ("her_arm_blocks", "room_runs", "sample_runs")
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    f: dict = {"HER_BLOCKS": 0.001}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), f)
    blocks = f["her_arm_blocks"]

    def row(*cm):
        return [(x / 100, False) for x in cm]

    # A cell anywhere below his own, 0.1 cm or more deeper with her arm, no deeper than his
    # own without it.
    assert blocks(row(0.4, 0.4, 0.4), row(0.4, 0.4, 0.4), 2) is False  # 0.4/0.4: not her arm
    assert blocks(row(0.9, 0.4, 0.4), row(0.4, 0.4, 0.4), 2) is True  # two columns down
    assert blocks(row(0.45, 0.4), row(0.4, 0.4), 1) is False  # under 0.1 cm deeper
    assert blocks(row(0.9, 0.4), row(0.6, 0.4), 1) is False  # deeper than his own without
    assert blocks([(0.0, True), (0.0, False)], row(0.0, 0.0), 1) is True  # her arm under his
    assert blocks(row(0.9), row(0.4), 0) is False  # nothing below
    # Past a cell deeper than his own without her arm the scan does not reach.
    assert blocks(row(0.9, 0.6, 0.4), row(0.4, 0.6, 0.4), 2) is False
    # Hundredths of a millimetre over his own do not stop the scan.
    assert blocks(row(0.9, 0.4, 0.4), row(0.4, 0.405, 0.4), 2) is True
    # A run is his room when more than half its samples qualify.
    turned = [1, 2, 3, 4, 20, 21, 22]
    assert f["room_runs"](turned, {1, 2, 3, 20}, 5) == [[1, 2, 3, 4]]
    assert f["room_runs"](turned, {1, 2}, 5) == []
    # (i) A run his own swing lays at every sample is not his room.
    assert f["room_runs"](turned, {1, 2, 3, 20}, 5, {1, 2, 3, 4}) == []
    assert f["room_runs"](turned, {1, 2, 3, 20}, 5, {1, 2, 3}) == [[1, 2, 3, 4]]


def test_step_8_is_wired_through_his_scan():
    assert "out[who] = path_out(path, wished[who], ks, n, w, HER_PHIS if who" in SOURCE
    assert "room = his_room(turned, his_t0, his_phi0, cured)" in SOURCE
    assert "cured = {k for k, v in ELBOW_NEED.items() if v[2] <= WRIST_REST}" in SOURCE
    assert "HIS_ROOM_SCAN.update(inside)" in SOURCE
    assert "moved = runs_next(runs, TIP_EQUAL) or (his_try < 2 and room_now[0])" in SOURCE
    # In his room his scan reads the table without her arm and leaves her arm out of her mesh.
    assert 'rows = CLEAR_STATE["bare"][0][m_]' in SOURCE
    assert "not_her_arm(other, theirs) if k in HIS_ROOM_SCAN else None," in SOURCE
    assert "if arm_deepest(me, side, posed, on, keep) is not None:" in SOURCE
    # 20.13 item 27: her path read in the rooms room_settled keeps.
    assert 'add, extent, her_kept = room_settled(room["runs"], before, his_t0, n, spc, gap)' in (
        SOURCE
    )
    # His table without her arm leaves her left arm's capsules out.
    assert 'shape = (shape[0], [c for c in shape[1] if not c[3].startswith(f"{rest_side} ")])' in (
        SOURCE
    )
    # In his room her elbow at most HER_ELBOW_HIGH; where none, the sample is bad (item 27).
    assert "d <= 0.0 and not u and h <= HER_ELBOW_HIGH + 1e-9" in SOURCE
    assert "if h <= HER_LAST_HIGH + 1e-9" not in SOURCE
    assert "lines[m] = HER_PATH_HIGH" in SOURCE


class V3:
    """Enough of mathutils.Vector for step 9's frame."""

    def __init__(self, x, y, z):
        self.v = (float(x), float(y), float(z))

    def __add__(self, o):
        return V3(*(a + b for a, b in zip(self.v, o.v, strict=True)))

    def __sub__(self, o):
        return V3(*(a - b for a, b in zip(self.v, o.v, strict=True)))

    def __mul__(self, k):
        return V3(*(a * k for a in self.v))

    def __neg__(self):
        return self * -1.0

    def dot(self, o):
        return sum(a * b for a, b in zip(self.v, o.v, strict=True))

    def cross(self, o):
        a, b = self.v, o.v
        return V3(a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    @property
    def length(self):
        return self.dot(self) ** 0.5

    def normalized(self):
        return self * (1.0 / self.length)


def test_step_9_her_hand_keeps_its_lie_in_his_frame():
    """SOLVER 20.13 item 23, step 9: her fingers' pitch and heading are read in a frame blended
    from his upper arm and his upper back, and lie_line puts them back exactly."""
    names: dict = {"math": math, "HER_LIE_CAP": constant("HER_LIE_CAP")}
    tree = ast.parse(SOURCE)
    for fn in ("lie_frame", "lie_read", "lie_line"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    frame, read, line = names["lie_frame"], names["lie_read"], names["lie_line"]
    shoulder, elbow = V3(0, 0, 1.4), V3(-0.25, 0, 1.2)
    back, up = V3(0, 1, 0), V3(0, 0, 1)
    on_back = frame(shoulder, elbow, V3(0.1, 0.1, 1.4), back, up)
    on_arm = frame(shoulder, elbow, V3(-0.15, 0.05, 1.3), back, up)
    assert on_back[2] == 0.0 and on_arm[2] == 1.0
    for normal, ref, _ in (on_back, on_arm):
        for pitch, heading in ((0.1, 0.5), (-0.2, -2.0), (0.0, 3.0)):
            p, h = read(line(normal, ref, pitch, heading), normal, ref)
            assert p == pytest.approx(pitch) and h == pytest.approx(heading)
    assert constant("HER_LIFT_MOST") == 0.01 and constant("HER_LIE_TURN") == 45.0
    assert constant("HER_LIE_SHIFT") == 0.10
    assert "fingers = lie_line(normal, ref, *HER_LIE_REF)" in SOURCE
    assert "if lie_ and deepest[0] < -HER_LIE_DEPTH:" in SOURCE
    assert "curls_left = 2 if HER_LIE else 1" in SOURCE  # her presses held once more
    # Her fingers turn at most HER_FINGER_STEP a solver sample as keyed (the release gate: 6 an
    # anim sample, two solver samples).
    assert constant("HER_FINGER_STEP") * 2 < 6.0
    assert "finger_slew(fp, foll.parent, HER_FINGER_PREV, math.radians(HER_FINGER_STEP))" in SOURCE


def test_step_9_as_baked_her_heading_and_slide_are_read_along_her_track():
    """SOLVER 20.13 item 23, step 9 as baked (Fable): her place along her track and its
    direction (arc_on); the heading's share within 15 degrees, its furthest and its change an
    anim sample; the slide from home and its turns, a turn once she comes back 1.5 cm."""
    names: dict = {"math": math, "HER_HEADING_LINES": (15.0, 25.0, 3.0)}
    tree = ast.parse(SOURCE)
    for fn in ("arc_on", "lie_summary"):
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == fn)
        exec(compile(ast.Module([node], []), str(BAKE), "exec"), names)
    at, direction = names["arc_on"]([V3(0, 0, 0), V3(1, 0, 0), V3(1, 1, 0)], V3(1.1, 0.4, 0))
    assert at == pytest.approx(1.4) and direction.v == pytest.approx((0, 1, 0))
    r = 0.1
    heading = [0.0, 0.0, math.radians(10), math.radians(10), math.radians(30), 0.0]
    place = [0.0, 0.05, 0.03, 0.05, 0.02, 0.0]  # out 5 cm, back 2, out 2, back 5
    got = names["lie_summary"](heading, place, 2, 0.015)
    assert got["within"] == pytest.approx(5 / 6) and got["most"] == pytest.approx(30.0)
    assert got["step"] == pytest.approx(20.0) and got["slide"] == pytest.approx(0.05)
    assert got["turns"] == 3
    assert r and constant("HER_HEEL_MOST") == 0.03 and constant("HER_SWING") == 0.015


def item27_functions(*extra: str) -> dict:
    tree = ast.parse(SOURCE)
    wanted = {"swing_envelope", "swing_steep", "room_extent", "room_kept", "pinned_outs"}
    wanted |= {"her_lift_cut", "running_mean", "true_runs", "lie_set_note", *extra}
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
    names: dict = {"math": math, "HER_LIE_WARN": (10.0, 15.0)}
    exec(compile(ast.Module(nodes, []), str(BAKE), "exec"), names)
    return names


def test_item_27_his_swing_enters_and_leaves_a_room_at_a_speed():
    """SOLVER 20.13 item 27, step 3: never under a need, never over a reach, no step over the
    rate where no reach cuts, zero outside every need's cone, the two ways apart."""
    f = item27_functions()
    env, steep = f["swing_envelope"], f["swing_steep"]
    rate, w, n = 2.0, 4, 120
    need = [0.0] * n
    need[40:46] = [30.0, 32.0, 35.0, 35.0, 33.0, 30.0]
    need[90] = -20.0
    add = env(need, rate, w)
    assert all(a >= v - 1e-9 for a, v in zip(add, need, strict=True) if v > 0)
    assert all(a <= v + 1e-9 for a, v in zip(add, need, strict=True) if v < 0)
    assert max(abs(add[k] - add[k - 1]) for k in range(1, n)) <= rate + 1e-9
    assert steep(add, rate) == []
    # Zero outside the cone of every need (its length at the rate, with the ease each side).
    assert add[40 - 35 // 2 - 2 * w - 1] == 0.0 and add[45 + 35 // 2 + 2 * w + 1] == 0.0
    assert add[0] == 0.0 and add[n - 1] == 0.0
    # The two ways apart: the swing down does not cancel the swing up nearby.
    assert add[42] >= 35.0 - 1e-9 and add[90] <= -20.0 + 1e-9
    # Never over a reach where the scan was stopped short; a cut that steps is reported.
    reach = [(math.inf, math.inf)] * n
    reach[38] = (31.0, math.inf)
    cut = env(need, rate, w, reach)
    assert cut[38] <= 31.0 + 1e-9 and cut[42] >= 35.0 - 1e-9
    reach2 = [(math.inf, math.inf)] * n
    reach2[36] = (0.0, math.inf)
    assert 37 in steep(env(need, rate, w, reach2), rate)


def test_item_27_the_room_is_where_the_swing_is_added_and_she_can_give_way():
    f = item27_functions()
    extent, kept = f["room_extent"], f["room_kept"]
    add = [0.0] * 50
    add[10:15] = [1.0] * 5
    add[22:24] = [-1.0] * 2
    assert extent(add, 4, 50) == [(6, 27)]  # widened, they meet: one room
    assert extent(add, 2, 50) == [(8, 16), (20, 25)]
    add[0], add[49] = 1.0, 1.0
    rooms = extent(add, 3, 50)
    assert rooms[0][0] == 0 and rooms[-1][1] == 49  # inside the clip
    # A bad sample is taken out with its margin; pieces under ``least`` are dropped; a room
    # with no bad sample is kept as it is.
    assert kept([(10, 40)], [], 5, 8) == [(10, 40)]
    assert kept([(10, 40)], [25], 5, 8) == [(10, 19), (31, 40)]
    assert kept([(10, 40)], [17], 5, 8) == [(23, 40)]  # 10 to 11 is under 8
    assert kept([(10, 20), (30, 60)], [12], [5, 5], 4) == [(18, 20), (30, 60)][1:]
    assert kept([(10, 20), (30, 60)], [12], [1, 9], 3) == [(14, 20), (30, 60)]


def test_item_27_a_path_solved_again_is_pinned_outside_its_rooms():
    """Step 4: one cell open at each outside sample, nothing out inside; clear_path with it
    returns the pinned cells and steps one cell at the edge."""
    f = item27_functions()
    path, names = path_function()
    nt, nphi = len(names["CLEAR_TS"]), len(names["CLEAR_PHIS"])
    mid, home = nphi // 2, names["CLEAR_TS"].index(0.0)
    cells = [(home, mid)] * 3 + [(home, mid + 2)] * 3
    outs = f["pinned_outs"](cells, [2, 3], nt, nphi)
    assert outs[2] is None and outs[3] is None
    for m in (0, 1, 4, 5):
        assert (
            sum(not x for row in outs[m] for x in row) == 1
            and not outs[m][cells[m][0]][cells[m][1]]
        )
    clear = [[(0.0, False)] * nphi for _ in range(nt)]
    got = path([clear] * 6, [0.0] * 6, names["CLEAR_PHIS"], out=outs)
    assert got[:2] == cells[:2] and got[4:] == cells[4:]
    steps = [abs(a[1] - b[1]) + abs(a[0] - b[0]) for a, b in zip(got, got[1:], strict=False)]
    assert max(steps) <= 2  # within the path's own step at the edge


def test_item_27_her_lift_cut_and_lie():
    """Step 5: a lift under the cap alone, cut to the cap with no arm part, to the cap plus the
    arm part with one. Step 1: the couple's lie, the first reading printed and warned of."""
    f = item27_functions()
    cut = f["her_lift_cut"]
    assert cut(0.006, 0.0, 0.01) == 0.006
    assert cut(0.04, 0.0, 0.01) == 0.01
    assert cut(0.04, 0.02, 0.01) == pytest.approx(0.03)
    assert cut(0.025, 0.02, 0.01) == 0.025
    held = [math.radians(6), math.radians(36)]
    note = f["lie_set_note"](held, [math.radians(8), math.radians(41)])
    assert "pitch +6, heading +36" in note and "warn" not in note
    assert "warn" in f["lie_set_note"](held, [math.radians(37), math.radians(106)])
    assert "her_lie_pitch: null" in (BAKE.parents[4] / "choreo/motion.yaml").read_text()


def test_item_27_is_wired():
    assert "her_room(extent, runs_, his_t, phi, before, ease)" in SOURCE
    assert "kept = room_kept(whole, bad, [way_out(r) for r in whole], pad)" in SOURCE
    assert "add = swing_envelope(need, rate, w, reach)" in SOURCE
    assert 'outs: list = pinned_outs(st["her_cells"], inside, len(CLEAR_TS), len(HER_PHIS))' in (
        SOURCE
    )
    assert "best = min(cand)" not in SOURCE  # step 8's last-resort cell is gone
    assert "HER_LIE_REF[:] = HER_LIE_SET or HER_LIE_READ" in SOURCE
    assert "her_lift_cut(lift_.length, cap_ - HER_LIFT_MOST, HER_LIFT_MOST)" in SOURCE


def test_item_28_stages_caps_and_spikes():
    """SOLVER 20.13 item 28: step_stage names the first stage that steps, none when none does;
    settle_cap leaves a short move alone and keeps a longer one's direction at the cap;
    despiked takes out a lone spike, leaves a step that stays, a ramp and the ends alone;
    swing_envelope with a reach of None is not cut."""
    f = item27_functions("step_stage", "settle_cap", "despiked")
    stage = f["step_stage"]
    order = ("target", "lifted", "out", "look", "keyed")
    at = {s: ((0.0, 0.0, 0.0), (0.0, 0.0, 0.0)) for s in order}
    assert stage(at, at, order, 0.01, 0.03) is None
    now = dict(at)
    now["look"] = ((0.05, 0.0, 0.0), (0.0, 0.0, 0.0))
    now["keyed"] = ((0.05, 0.0, 0.0), (0.0, 0.0, 0.0))
    got = stage(at, now, order, 0.01, 0.03)
    assert got[:2] == ("look", "wrist") and got[2] == pytest.approx(0.05)
    now["out"] = ((0.0, 0.0, 0.0), (0.0, 0.04, 0.0))
    assert stage(at, now, order, 0.01, 0.03)[:2] == ("out", "elbow")
    cap = f["settle_cap"]
    assert cap((0.001, 0.0, 0.0), 0.003) == (0.001, 0.0, 0.0)
    got = cap((0.03, 0.04, 0.0), 0.005)
    assert got == pytest.approx((0.003, 0.004, 0.0))
    spike = f["despiked"]
    p = [(0.0, 0.0, x) for x in (0.0, 0.0, 0.1, 0.0, 0.0)]
    assert spike(p, 0.02)[2] == (0.0, 0.0, 0.0)
    step = [(0.0, 0.0, x) for x in (0.0, 0.0, 0.1, 0.1, 0.1)]
    assert spike(step, 0.02) == step
    ramp = [(0.0, 0.0, x / 100) for x in range(5)]
    assert spike(ramp, 0.02) == ramp
    ends = [(0.0, 0.0, x) for x in (0.1, 0.0, 0.0, 0.0, 0.1)]
    assert spike(ends, 0.02) == ends
    env = f["swing_envelope"]
    need = [0.0] * 40
    need[20] = 30.0
    reach = [(math.inf, math.inf)] * 40
    reach[18] = (None, None)
    assert env(need, 2.0, 2, reach) == env(need, 2.0, 2)
