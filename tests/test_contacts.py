"""`tango anim contacts`: the bake's SOLVER 17.2 measures, as one table across clips."""

import json

from tango_sergeant.anim.contacts import HEAD, HEAD_RULE, table

LIMB = {
    "arm": 10.6,
    "arm_at": -1.57,
    "hand": 12.0,
    "hand_at": 7.3,
    "hand_part": "pinky knuckle in the partner's body",
    "tip_off": 10.4,
    "palm_on": 61,
    "off_longest": 4.4,
    "off_most": 7.3,
}


def test_a_row_per_clip_and_the_unmeasured_named(tmp_path):
    doc = {"roles": {}, "contacts": {"her": LIMB, "his": LIMB, "grip": 2.0, "under": 9.2}}
    (tmp_path / "salida-p27.anim.json").write_text(json.dumps(doc), encoding="utf-8")
    (tmp_path / "walk_in-p27.anim.json").write_text(json.dumps({"roles": {}}), encoding="utf-8")
    lines = table(tmp_path, ["salida", "walk_in", "cruzada"], "p27")
    assert lines[:2] == [HEAD, HEAD_RULE]
    assert lines[2].startswith("| salida | 10.6 @ -1.57 | 12.0 @ 7.30 | 61 % (off 4.40 c")
    assert lines[2].endswith("| 2.0 | - | 9.20 c | - | - | - |")
    assert lines[3] == "not measured: walk_in, cruzada"
    assert HEAD.count("|") == HEAD_RULE.count("|") == lines[2].count("|")


def test_the_arch_is_a_column(tmp_path):
    """17.24 item 3: the heel of her hand and her knuckles off his palm, least..most, cm."""
    arch = {"heel": [-0.02, 0.11], "knuckles": [1.71, 2.24]}
    doc = {"contacts": {"her": LIMB, "his": LIMB, "grip": 0.1, "under": 0.0, "arch": arch}}
    (tmp_path / "walk_in-a3.anim.json").write_text(json.dumps(doc), encoding="utf-8")
    line = table(tmp_path, ["walk_in"], "a3")[2]
    assert "| 0.1 | -0.0..0.1; 1.7..2.2 | 0.00 c |" in line
    assert HEAD.count("|") == line.count("|")
