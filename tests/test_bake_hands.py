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
    assert "her_table(lead, theirs, foll, fp, ff, line, her_cfg)" in SOURCE
    assert 'clear_path(tables, wished["her"], HER_PHIS)' in SOURCE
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
    assert 'self._curl(f"thumb_0{j}_{s}", posed, palm, angle, against, stop)' in SOURCE
    assert "for a0, a1 in chain:" in SOURCE and "def hand_part_depth(" in SOURCE
    assert "def _thumb_out(" in SOURCE
    # 17.10: his map is made with her arm at her home, his hand's height a third side.
    assert "def his_map(" in SOURCE and "HIS_HEIGHTS = (0.0, -0.04, -0.08, -0.12, 0.04)" in SOURCE
    # 17.11: a resting or holding finger that starts inside opens, at most 15 degrees a joint;
    # his home needs clear neighbours in t and phi only.
    assert "FINGER_OPEN_MOST = 15.0" in SOURCE and "if not clear(0.0):" in SOURCE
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
    # what both wrists can do and carried from sample to sample; the lift smoothed over the
    # clip and the hands laid again where it jumps.
    assert (
        "def palm_plane(" in SOURCE
        and "GRIP_TILT_LEAST, GRIP_TILT_MOST, GRIP_TILT_STEP = 60, 90, 5" in SOURCE
        and "carry.update(yaw=yaw, tilt=tilt)" in SOURCE
    )
    assert "def lift_envelope(" in SOURCE and "lay(smooth, elbow_smooth)" in SOURCE
    # The arm too, on the posed mesh as the gate measures it: his elbow opens out of her side
    # (the wrist moves where the point is near it), smoothed over the clip and laid again.
    assert "arm = arm_deepest(me, side, mine, on)" in SOURCE
    assert "elbow_envelope(elbow_found[who], lift_speed / spc, round(spc / 4))" in SOURCE
    # 17.15: at the smoothed lift the last step still lifts while anything of the hand is in
    # (one pass at the smooth lift left his pinky 0.6 cm in her dress), and says how far.
    assert "lift_envelope(found[who], lift_speed / spc, round(spc / 4))" in SOURCE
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
    for fn in ("lift_envelope", "slew_envelope"):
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
    for name in ("CLEAR_TS", "CLEAR_PHIS", "CLEAR_T_COST", "CLEAR_INSIDE_COST", "CLEAR_UNDER_CM"):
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
    """SOLVER 17.8: a clear cell with an inside neighbour is no home; t weighs five of phi;
    phi wraps round the circle; no home at all stops the bake (None)."""
    home = home_function()
    clear, inside, under = (0.0, "", False, 0.7), (0.05, "", False, 0.7), (0.0, "", True, 0.7)
    rows = [[clear] * 24 for _ in range(21)]
    assert home(rows, 0.5) == (10, 0)
    rows[10][1] = inside  # the wished cell's neighbour inside: the wish is not home
    assert home(rows, 0.5) == (10, 23)  # the other way round the circle, phi -15 deg
    rows = [[clear] * 24 for _ in range(21)]
    for j in (23, 0, 1):
        rows[9][j] = under  # under his arm is not clear either
    assert home(rows, 0.5) == (10, 3)  # phi 45 deg (3) before one place of t on (11, 0: 5)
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
