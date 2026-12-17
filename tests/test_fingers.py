"""SOLVER 17.18, item 1: finger joints read against their parents, from an anim file."""

import base64
import json
import math

import numpy as np
import pytest

from tango_sergeant.anim.fingers import arm_moves, clip_moves, joints

QUANT = 32767


def about_z(deg: float) -> list[float]:
    h = math.radians(deg) / 2
    return [math.cos(h), 0.0, 0.0, math.sin(h)]


def about_x(deg: float) -> list[float]:
    h = math.radians(deg) / 2
    return [math.cos(h), math.sin(h), 0.0, 0.0]


def qmul(a, b):
    aw, ax, ay, az = a
    bw, bx, by, bz = b
    return [
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ]


def anim_file(tmp_path, frames: list[dict[str, list[float]]]):
    """A made-up anim file: the leader's right hand and its finger joints, per sample their
    world turn from rest (w, x, y, z); joints not given stay as their hand."""
    names = ["hand_r"] + [j for j, _ in joints("r")]
    rot = []
    for frame in frames:
        for name in names:
            rot += [round(v * QUANT) for v in frame.get(name, frame["hand_r"])]
    doc = {
        "samples_per_count": 15,
        "u0": 0.0,
        "roles": {
            "leader": {
                "bones": names,
                "rot": base64.b64encode(np.array(rot, dtype="<i2").tobytes()).decode(),
                "pelvis": base64.b64encode(np.zeros(3 * len(frames), dtype="<f4")).decode(),
            }
        },
    }
    path = tmp_path / "clip.anim.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def arm_file(tmp_path, frames: list[dict[str, list[float]]]):
    """A made-up anim file with the leader's right arm, clavicle to hand."""
    names = ["clavicle_r", "upperarm_r", "lowerarm_r", "hand_r"]
    rot = []
    for frame in frames:
        for name in names:
            rot += [round(v * QUANT) for v in frame.get(name, frame["clavicle_r"])]
    doc = {
        "samples_per_count": 15,
        "u0": 0.0,
        "roles": {
            "leader": {
                "bones": names,
                "rot": base64.b64encode(np.array(rot, dtype="<i2").tobytes()).decode(),
                "pelvis": base64.b64encode(np.zeros(3 * len(frames), dtype="<f4")).decode(),
            }
        },
    }
    path = tmp_path / "arm.anim.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    return path


def test_an_arms_bones_read_against_their_parents(tmp_path):
    """17.19, 4d: the whole arm turning with the clavicle reads 0; a hand that shakes 4
    degrees there and back against its forearm reads 4, over 2 in every sample, and its
    there-and-backs."""
    frames = []
    for k in range(7):
        body = about_z(20 * k)
        hand = qmul(body, about_x(4 * (k % 2)))
        frames.append({"clavicle_r": body, "hand_r": hand})
    ((arm, rows),) = arm_moves(arm_file(tmp_path, frames))
    assert arm == "his right arm"
    by = {r.bone: r for r in rows}
    assert by["upperarm_r"].largest == pytest.approx(0.0, abs=0.05)
    assert by["lowerarm_r"].largest == pytest.approx(0.0, abs=0.05)
    assert by["hand_r"].largest == pytest.approx(4.0, abs=0.05)
    assert by["hand_r"].over == 1.0 and len(by["hand_r"].backs) == 5


def test_his_arm_line_is_printed_beside_the_gate(tmp_path):
    """SOLVER 20.13, item 18: hand_r, lowerarm_r and upperarm_r, each one's largest turn a
    sample against its parent and its count, in one line every bake prints after the gate's."""
    from pathlib import Path

    from tango_sergeant.anim.fingers import his_arm_line, his_arm_turns

    frames = []
    for k in range(5):
        body = about_z(10 * k)
        frames.append({"clavicle_r": body, "lowerarm_r": qmul(body, about_x(7 * (k >= 3)))})
    turns = his_arm_turns(arm_file(tmp_path, frames))
    assert set(turns) == {"hand_r", "lowerarm_r", "upperarm_r"}
    assert turns["lowerarm_r"][0] == pytest.approx(7.0, abs=0.05)
    assert turns["lowerarm_r"][1] == pytest.approx(3 / 15)
    line = his_arm_line(turns)
    assert line.startswith("his right arm's largest turn a sample, against the parent (20.13")
    assert "hand_r " in line and "lowerarm_r 7.0 (count 0.20)" in line
    cli = (Path(__file__).resolve().parents[1] / "src/tango_sergeant/cli.py").read_text("utf-8")
    assert "        _print_gate(out, stem)\n" in cli


def test_a_finger_carried_by_a_turning_hand_does_not_move(tmp_path):
    frames = [{"hand_r": about_z(30 * k)} for k in range(6)]
    (his,) = clip_moves(anim_file(tmp_path, frames))
    assert his.hand.startswith("his right")
    assert his.largest == pytest.approx(0.0, abs=0.05)
    assert his.moving == 0.0 and his.twitches == []


def test_a_joint_turning_against_its_hand_reads_its_turn(tmp_path):
    frames = []
    for k in range(6):
        hand = about_z(30 * k)
        frames.append({"hand_r": hand, "index_02_r": qmul(hand, about_x(10 * k))})
    (his,) = clip_moves(anim_file(tmp_path, frames))
    assert his.largest == pytest.approx(10.0, abs=0.1)
    # index_02's parent index_01 stays with the hand; index_03 is given as the hand, so it
    # turns back 10 a sample against index_02: both read 10.
    assert his.largest_joint in ("index_02_r", "index_03_r")
    assert his.moving == 1.0
    assert his.widest == pytest.approx(50.0, abs=0.2)
    assert his.twitches == []


def test_a_joint_that_goes_there_and_back_is_a_twitch(tmp_path):
    hand = about_z(0)
    there = [0, 5, 0, 0, 15, 0]
    frames = [{"hand_r": hand, "thumb_01_r": qmul(hand, about_x(d))} for d in there]
    (his,) = clip_moves(anim_file(tmp_path, frames))
    twitched = {(j, round(c * 15)) for j, c, _ in his.twitches}
    assert ("thumb_01_r", 1) in twitched and ("thumb_01_r", 4) in twitched


def test_item_24_a_clavicle_is_read_against_spine_03(tmp_path):
    """SOLVER 20.13, item 24: a clavicle turning with spine_03 reads 0; one that turns 3 degrees
    a sample against it reads 3 with no spike; one 12 degree step among 1 degree ones is a
    spike (over twice the mean of its neighbours), and the line says so."""
    from tango_sergeant.anim.fingers import clavicle_line, clavicle_moves

    names = ["spine_03", "clavicle_l", "clavicle_r"]
    steps = [0, 1, 2, 3, 15, 16, 17]  # clavicle_r: one 12 degree step
    rot = []
    for k in range(7):
        body = about_z(10 * k)
        frame = {
            "spine_03": body,
            "clavicle_l": qmul(body, about_x(3 * k)),
            "clavicle_r": qmul(body, about_x(steps[k])),
        }
        for name in names:
            rot += [round(v * QUANT) for v in frame[name]]
    doc = {
        "samples_per_count": 15,
        "u0": 0.0,
        "roles": {
            "leader": {
                "bones": names,
                "rot": base64.b64encode(np.array(rot, dtype="<i2").tobytes()).decode(),
                "pelvis": base64.b64encode(np.zeros(3 * 7, dtype="<f4")).decode(),
            }
        },
    }
    path = tmp_path / "clav.anim.json"
    path.write_text(json.dumps(doc), encoding="utf-8")
    by = {r.name: r for r in clavicle_moves(path)}
    assert set(by) == {"his left", "his right"}
    assert by["his left"].largest == pytest.approx(3.0, abs=0.05) and by["his left"].spikes == []
    assert by["his right"].largest == pytest.approx(12.0, abs=0.05)
    assert [round(c, 2) for c, _, _ in by["his right"].spikes] == [round(4 / 15, 2)]
    line = clavicle_line(list(by.values()))
    assert line.startswith("clavicles' largest turn a sample, against spine_03 (20.13, item 24)")
    assert "his right 12.0 (count 0.27), over 2 times its neighbours 1" in line
