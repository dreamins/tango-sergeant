from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from tango_sergeant import choreo, mix
from tango_sergeant.compile import compile_drill
from test_compile import FIXTURES, grid, voices_for


@pytest.fixture
def timeline():
    lib = choreo.load_library(FIXTURES)
    return compile_drill(grid(), lib, "basic", voices_for(lib), reps=2)


def test_l1_has_calls_and_nothing_overlaps(timeline):
    placed = mix.plan(timeline, "fast", "L1")
    kinds = {p.kind for p in placed}
    assert "call" in kinds
    for a, b in zip(placed, placed[1:], strict=False):
        assert a.end <= b.start + 1e-9


def test_one_wording_per_step_position(timeline):
    calls = [p for p in mix.plan(timeline, "fast", "L1") if p.kind == "call"]
    steps = {
        f"step:{e['rep']}/{e['index']}": e["key"] for e in timeline["events"] if e["type"] == "step"
    }
    said: dict[str, set[str]] = {}
    for p in calls:
        said.setdefault(steps[p.tag], set()).add(p.text)
    assert all(len(texts) == 1 for texts in said.values()), said


def test_follower_never_hears_leader_calls(timeline):
    leader = {p.text for p in mix.plan(timeline, "fast", "L1") if p.kind == "call"}
    follower = {
        p.text for p in mix.plan(timeline, "fast", "L1", role="follower") if p.kind == "call"
    }
    assert "Left... forward" in leader and "Left... forward" not in follower
    assert any("back" in t.lower() for t in follower)


def test_l2_and_l3_have_no_step_calls(timeline):
    for level in ("L2", "L3"):
        assert all(p.kind != "call" for p in mix.plan(timeline, "fast", level))


def test_lower_priority_gives_way():
    tl = {
        "personas": ["p"],
        "clips": {
            "p": {
                "call|GO": {"file": "a", "duration": 0.5},
                "line|Again.": {"file": "b", "duration": 0.5},
            }
        },
        "events": [
            {"type": "line", "from": 1.0, "until": 3.0},
            {
                "type": "step",
                "key": "f/0",
                "mode": "ahead",
                "calls": {"leader": ["call|GO"], "follower": ["call|GO"]},
                "call_slot": 1.0,
                "call_end": 1.6,
                "timings": [{"mode": "ahead", "call_end": 1.6, "slot": 1.0}],
            },
        ],
    }
    placed = mix.plan(tl, "p", "L1")
    assert [p.kind for p in placed] == ["call", "line"]  # the line slides past the call
    assert placed[1].start == pytest.approx(1.6 + mix.GAP / 2)

    tl["events"][0]["until"] = 1.7  # no room left after the call: the line is dropped
    assert [p.kind for p in mix.plan(tl, "p", "L1")] == ["call"]


def test_bad_persona_or_level(timeline):
    with pytest.raises(ValueError):
        mix.plan(timeline, "nobody", "L1")
    with pytest.raises(ValueError):
        mix.plan(timeline, "fast", "L9")


def test_duck_envelope_dips_and_recovers():
    sr = 8000
    active = np.zeros(sr * 2, bool)
    active[sr // 2 : sr] = True
    env = mix.duck_envelope(active, sr)
    assert env[0] == pytest.approx(1.0)
    assert env[sr - 10] == pytest.approx(10 ** (mix.DUCK_DB / 20), abs=0.02)
    assert env[-1] == pytest.approx(1.0, abs=0.02)


def test_render_places_voice_and_ducks(tmp_path: Path):
    sr = 8000
    music = np.full((sr * 3, 2), 0.1, np.float32)
    sf.write(str(tmp_path / "music.wav"), music, sr)
    clip = np.full(int(0.2 * sr), 0.5, np.float32)
    sf.write(str(tmp_path / "go.wav"), clip, sr)
    tl = {
        "personas": ["p"],
        "clips": {"p": {"call|GO": {"file": "go.wav", "duration": 0.2}}},
        "events": [
            {
                "type": "step",
                "key": "f/0",
                "mode": "ahead",
                "calls": {"leader": ["call|GO"], "follower": ["call|GO"]},
                "call_slot": 1.0,
                "call_end": 1.2,
                "timings": [{"mode": "ahead", "call_end": 1.2, "slot": 1.0}],
            }
        ],
    }
    mixed, out_sr, placed = mix.render(tl, tmp_path / "music.wav", tmp_path, "p", "L1")
    assert out_sr == sr and len(placed) == 1
    assert mixed[int(1.1 * sr), 0] > 0.5  # voice present
    assert mixed[int(2.9 * sr), 0] == pytest.approx(0.1, abs=0.005)  # music back to full


def test_lines_come_from_the_events_category(timeline):
    placed = mix.plan(timeline, "fast", "L1")
    lines = {p.text for p in placed if p.kind == "line"}
    banks = timeline["lines"]["fast"]
    assert lines and lines <= set(banks["between_reps"]) | set(banks["free"])
    by_start = {round(p.start, 4): p.text for p in placed if p.kind == "line"}
    for e in timeline["events"]:
        if e["type"] == "line" and round(e["from"], 4) in by_start:
            assert by_start[round(e["from"], 4)] in banks["between_reps"]


def test_transcript_shows_voice_steps_and_silent_calls(timeline):
    from tango_sergeant.transcript import transcript

    lines = transcript(timeline, "fast", "L1")
    assert lines[0].startswith("# basic")
    assert any("VOICE" in line and "call" in line for line in lines)
    l2 = transcript(timeline, "fast", "L2")
    assert any("VOICE" in line and "NEXT:" in line for line in l2)
    steps = [line for line in lines if "STEP" in line]
    assert len(steps) == sum(1 for e in timeline["events"] if e["type"] == "step")
    l3 = transcript(timeline, "fast", "L3")
    assert all("(no call)" in line for line in l3 if "STEP" in line)  # L3: no step calls


@pytest.mark.parametrize("role", ["leader", "follower"])
def test_calls_follow_their_timing_mode(timeline, role):
    steps = {f"step:{e['rep']}/{e['index']}": e for e in timeline["events"] if e["type"] == "step"}
    calls = [p for p in mix.plan(timeline, "fast", "L1", role=role) if p.kind == "call"]
    assert {p.mode for p in calls} >= {"ahead", "quick"}
    for p in calls:
        e = steps[p.tag]
        by_mode = {x["mode"]: x for x in e["timings"]}
        if p.mode == "ahead":
            assert any(
                abs(p.end - x["call_end"]) < 1e-9 for x in e["timings"] if x["mode"] == "ahead"
            )
        elif p.mode == "quick":
            q = by_mode["quick"]
            assert q["earliest"] - 1e-9 <= p.start and p.end <= e["time"] + 1e-9
            assert p.text in {k.split("|", 1)[1] for k in q["only"][role]}  # short form only
        elif p.mode == "chant":
            assert p.start == pytest.approx(by_mode["chant"]["call_start"])
        else:
            assert p.mode == "named" and p.end == pytest.approx(e["named_end"])
        assert p.pan == mix.pan_of_foot(e[role])  # rule 9: every call leans to its foot


def test_half_time_names_ride_on_the_first_step():
    lib = choreo.load_library(FIXTURES)
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=2, half=True)
    placed = mix.plan(tl, "fast", "L1")
    steps = [e for e in tl["events"] if e["type"] == "step"]
    named = [p for p in placed if p.mode == "named"]
    assert [p.text for p in named] == ["Closing quick-quick-slow: forward"] * 2  # every rep
    assert not [p for p in placed if p.kind == "announce" and "CLOSING" in p.text]
    landings = [e["time"] for e in steps]
    for p in named:  # at least 0.10 s after the previous landing, ending at the normal lead
        before = max(x for x in landings if x < p.end)
        assert p.start >= before + 0.10 - 1e-9
    for a, b in zip(placed, placed[1:], strict=False):
        assert a.end <= b.start + 1e-9


@pytest.mark.parametrize("half", [False, True])
@pytest.mark.parametrize("level", ["L1", "L2", "L3"])
@pytest.mark.parametrize("role", ["leader", "follower"])
def test_breath_after_announcements_and_same_in_every_repetition(half, level, role):
    lib = choreo.load_library(FIXTURES)
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=3, half=half)
    placed = mix.plan(tl, "fast", level, role=role)
    calls = [p for p in placed if p.kind == "call"]
    for a in placed:
        if a.kind != "announce":
            continue
        after = [c for c in calls if c.start >= a.start]
        if after:  # rule 11: a breath before the next call
            assert after[0].start >= a.end + mix.BREATH - 1e-9
    # rule 12: per place in the sequence, the same announcement in every repetition
    by_place: dict[str, set[str | None]] = {}
    announced = {p.tag: p.text for p in placed if p.tag.startswith("ann:")}
    for e in tl["events"]:
        if e["type"] == "announce":
            text = announced.get(f"ann:{e['place']}:{e['rep']}")
            by_place.setdefault(e["place"], set()).add(text)
    assert all(len(texts) == 1 for texts in by_place.values()), by_place
    # rule 9: every call leans to its step's foot
    steps = {f"step:{e['rep']}/{e['index']}": e for e in tl["events"] if e["type"] == "step"}
    assert all(c.pan == mix.pan_of_foot(steps[c.tag][role]) for c in calls)


def test_a_word_on_the_count_is_dropped_before_the_same_word():
    a = mix.Placed(1.0, 0.3, 5, "call", "Back", "a", mode="chant", tag="step:0/1")
    b = mix.Placed(1.5, 0.3, 7, "call", "Back", "b", mode="ahead", tag="step:0/2")
    c = mix.Placed(2.5, 0.3, 5, "call", "Side", "c", mode="chant", tag="step:0/3")
    assert mix._drop_echoes([a, b, c]) == [b, c]
