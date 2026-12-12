"""`tango anim compare`: the arms' time inside the partner, before and after a change; and two
bakes of a clip bone by bone (SOLVER 17.16, "nothing else changes")."""

import array
import base64
import json
import math

import pytest

from tango_sergeant.anim.compare import arm_times, compare_bones, read_bones, turns, worse

OFF = [
    "  NOTE arm in time, her left: 3.73 counts more than 2 cm into the partner; deepest held "
    "0.25 counts 7.5 cm",
    "  NOTE arm in time, his right: 3.07 counts more than 2 cm into the partner; deepest held "
    "0.25 counts 3.3 cm",
    "  NOTE something else",
]


def test_the_bake_lines_are_read():
    assert arm_times(OFF) == {"her left": (3.73, 7.5), "his right": (3.07, 3.3)}


def test_worse_beyond_the_tolerance_only():
    before = arm_times(OFF)
    assert worse(before, {"her left": (2.33, 3.4), "his right": (1.23, 3.2)}) == []
    assert worse(before, {"her left": (3.80, 7.9), "his right": (3.07, 3.3)}) == []
    found = worse(before, {"her left": (3.9, 7.8), "his right": (3.07, 3.9)})
    assert found == [
        "her left: 3.90 counts into the partner, was 3.73",
        "his right: 3.9 cm held, was 3.3",
    ]
    # More time at the 2 cm line, held no deeper (SOLVER 13.6): not worse.
    assert worse(before, {"her left": (3.73, 7.5), "his right": (3.6, 3.4)}) == []
    assert worse(before, {"her left": (0.0, 0.0)}) == ["his right: not measured"]


def test_the_lines_of_the_one_measure_are_read():
    lines = [
        "  NOTE contact her left arm: deepest 8.8 cm (forearm 100% in the partner's right "
        "upper arm, count 4.80); 1.25 counts over 2 cm, held 0.25 counts 6.1 cm",
        "  NOTE contact his right arm: deepest 1.0 cm (upper arm 40% in the partner's body, "
        "count 2.00); 0.00 counts over 2 cm, held 0.25 counts 0.4 cm",
    ]
    assert arm_times(lines) == {"her left": (1.25, 6.1), "his right": (0.0, 0.4)}


BONES = {
    "leader": ["pelvis", "thigh_l", "ball_r", "spine_03", "lowerarm_r", "hand_r", "index_01_l"],
    "follower": ["pelvis", "foot_l", "upperarm_l", "thumb_02_l", "hand_r", "pinky_03_r"],
}


def anim_file(path, turned: dict | None = None, samples: int = 4, moved: float = 0.0):
    """An anim file whose bones all rest, but ``turned``: (role, bone) -> degrees about z at
    the third sample."""
    turned = turned or {}
    roles = {}
    for role, bones in BONES.items():
        rot = []
        for k in range(samples):
            for b in bones:
                a = math.radians(turned.get((role, b), 0.0)) if k == 2 else 0.0
                rot += [round(c * 32767) for c in (math.cos(a / 2), 0.0, 0.0, math.sin(a / 2))]
        pelvis = [0.0, 0.0, 1.0] * samples
        pelvis[-1] += moved
        roles[role] = {
            "bones": bones,
            "rot": base64.b64encode(array.array("h", rot).tobytes()).decode(),
            "pelvis": base64.b64encode(array.array("f", pelvis).tobytes()).decode(),
        }
    path.write_text(json.dumps({"format": 3, "roles": roles}), encoding="utf-8")
    return path


def groups_of(before, after) -> dict:
    found, moved = compare_bones(before, after)
    return {g.group: g for g in found}, moved


def test_two_bakes_of_one_motion_are_the_same_bone_by_bone(tmp_path):
    a = anim_file(tmp_path / "a.anim.json")
    found, moved = groups_of(a, anim_file(tmp_path / "b.anim.json"))
    assert moved == 0.0
    assert all(g.ok and g.deg < 0.01 and g.samples == 0 for g in found.values())


def test_his_hand_may_differ_by_half_a_degree_and_nothing_else_by_any(tmp_path):
    a = anim_file(tmp_path / "a.anim.json")
    b = anim_file(tmp_path / "b.anim.json", {("leader", "hand_r"): 0.4})
    found, _ = groups_of(a, b)
    hand = found["his resting arm"]
    assert hand.ok and hand.deg == pytest.approx(0.4, abs=0.01)
    assert (hand.bone, hand.role, hand.sample, hand.samples) == ("hand_r", "leader", 2, 1)
    c = anim_file(tmp_path / "c.anim.json", {("leader", "lowerarm_r"): 0.6})
    assert not groups_of(a, c)[0]["his resting arm"].ok
    turned = {
        ("follower", "foot_l"): 0.2,
        ("leader", "ball_r"): 0.2,
        ("follower", "thumb_02_l"): 0.2,
        ("leader", "index_01_l"): 0.2,
        ("follower", "pinky_03_r"): 0.2,
    }
    found, _ = groups_of(a, anim_file(tmp_path / "d.anim.json", turned))
    assert [g for g, d in found.items() if not d.ok] == [
        "feet",
        "her resting arm",
        "his grip hand",
        "her grip hand",
    ]
    assert found["feet"].samples == 1


def test_the_rest_is_reported_and_never_fails(tmp_path):
    a = anim_file(tmp_path / "a.anim.json")
    found, _ = groups_of(a, anim_file(tmp_path / "b.anim.json", {("leader", "spine_03"): 30.0}))
    assert found["the rest"].deg == pytest.approx(30.0, abs=0.01) and found["the rest"].ok
    assert found["the rest"].bone == "spine_03"


def test_the_pelvis_place_is_compared(tmp_path):
    a = anim_file(tmp_path / "a.anim.json")
    _, moved = groups_of(a, anim_file(tmp_path / "b.anim.json", moved=0.01))
    assert moved == pytest.approx(0.01)


def test_bakes_of_different_clips_are_not_compared(tmp_path):
    a = anim_file(tmp_path / "a.anim.json")
    with pytest.raises(ValueError):
        compare_bones(a, anim_file(tmp_path / "b.anim.json", samples=5))


def test_a_bone_turning_between_samples(tmp_path):
    bones = read_bones(anim_file(tmp_path / "a.anim.json", {("leader", "hand_r"): 50.0}))
    assert list(turns(bones["leader"], "hand_r").round(3)) == [0.0, 50.0, 50.0]


def test_the_cli_compares_two_tagged_bakes(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from tango_sergeant.cli import app

    monkeypatch.setenv("TANGO_OUT", str(tmp_path))
    anim = tmp_path / "anim"
    anim.mkdir()
    anim_file(anim / "walk_in-x.anim.json")
    anim_file(anim / "walk_in-y.anim.json", {("leader", "hand_r"): 0.3})
    result = CliRunner().invoke(
        app, ["anim", "compare", "walk_in", "--before", "x", "--after", "y"]
    )
    assert result.exit_code == 0, result.output
    assert "his resting arm: 0.30 deg (limit 0.5)" in result.output
    anim_file(anim / "walk_in.anim.json", {("follower", "foot_l"): 1.0})
    result = CliRunner().invoke(app, ["anim", "compare", "walk_in", "--before", "x"])
    assert result.exit_code == 1 and "feet: 1.00 deg" in result.output
