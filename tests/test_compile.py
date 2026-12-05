from pathlib import Path

import pytest

from tango_sergeant import choreo
from tango_sergeant.compile import (
    COUNT_IN,
    ClipInfo,
    CompileError,
    Voices,
    collect_clips,
    compile_drill,
    needed_texts,
)
from tango_sergeant.grid import Grid
from tango_sergeant.voice.personas import Persona

FIXTURES = Path(__file__).parent / "fixtures" / "choreo"


def grid(n: int = 200, period: float = 0.5, free=()) -> Grid:
    beats = [round(1.0 + i * period, 4) for i in range(n)]
    return Grid(
        tempo=60 / period,
        beats=beats,
        downbeats=beats[::4],
        phrases=beats[::8],
        sections=beats[:1],
        free=[list(f) for f in free],
    )


def voices_for(lib, seconds_per_char: float = 0.03, personas=("fast",)) -> Voices:
    steps = choreo.expand_sequence(lib.sequences["basic"], lib.figures)
    ps = {p: Persona(id=p, name=p, voice="v") for p in personas}
    v = Voices(personas=ps)
    for pid, persona in ps.items():
        scale = seconds_per_char * (3 if pid == "slow" else 1)
        v.clips[pid] = {
            key: ClipInfo(f"{pid}/{i}.opus", round(scale * len(key[1]), 3))
            for i, key in enumerate(sorted(needed_texts(steps, lib, persona)))
        }
    return v


@pytest.fixture
def lib():
    return choreo.load_library(FIXTURES)


def events(tl, kind):
    return [e for e in tl["events"] if e["type"] == kind]


def test_reps_start_on_phrases_with_rest_phrase_between(lib):
    g = grid()
    tl = compile_drill(g, lib, "basic", voices_for(lib), reps=3)
    starts = [e["time"] for e in events(tl, "step") if e["index"] == 0]
    assert len(starts) == 3
    assert all(s in g.phrases for s in starts)
    per_rep = tl["drill"]["counts_per_rep"]
    assert per_rep == 16
    gaps = [round((b - a) / 0.5) for a, b in zip(starts, starts[1:], strict=False)]
    assert gaps == [per_rep + 8, per_rep + 8]


def test_count_in_precedes_each_rep(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=2)
    counts = events(tl, "count")
    assert [c["text"] for c in counts] == COUNT_IN * 2
    first_step = events(tl, "step")[0]["time"]
    assert counts[3]["at"] == pytest.approx(first_step - 0.5)


def test_calls_end_before_their_count(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, lead=0.15)
    for e in events(tl, "step"):
        assert e["call_end"] == pytest.approx(e["time"] - 0.15)
        assert e["calls"][-1] == f"call|{e['cue']}"  # fast short cue is the last resort
        assert e["calls"][0].startswith("call_relaxed|")
        if e["padding"]:
            assert e["calls"] == ["call_relaxed|WAIT", "call|WAIT"]


def test_slow_steps_get_two_counts_of_room(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    steps = [e for e in events(tl, "step") if not e["padding"]]
    walk_second = steps[1]  # follows a slow (2 counts)
    assert walk_second["call_slot"] == pytest.approx(1.0 - 0.05)
    closing_side = steps[5]  # follows a quick
    assert closing_side["call_slot"] == pytest.approx(0.5 - 0.05)


def test_l1_script_is_preferred_and_short_cue_is_fallback(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    first = events(tl, "step")[0]
    assert first["calls"] == [
        "call_relaxed|Left... forward",
        "call_relaxed|WALK!",
        "call|Left... forward",
        "call|WALK!",
    ]


def test_announcements_for_each_level(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    ann = {e["figure"]: e for e in events(tl, "announce")}
    closing_start = next(e["time"] for e in events(tl, "step") if e["figure"] == "closing")
    a = ann["closing"]
    assert a["L1"]["text"] == "NEXT: CLOSING QUICK-QUICK-SLOW"
    assert a["L1"]["at"] == pytest.approx(closing_start - 8 * 0.5)
    assert a["L2"]["at"] == pytest.approx(closing_start - 4 * 0.5)
    assert a["L3"]["end"] == pytest.approx(closing_start - 0.15)
    assert ann["walk_pair"]["L2"]["text"] == "WALK"


def test_reps_avoid_free_spans(lib):
    g = grid(free=[(10.0, 22.0)])
    tl = compile_drill(g, lib, "basic", voices_for(lib), reps=2)
    for e in events(tl, "step") + events(tl, "count"):
        t = e.get("time", e.get("at"))
        assert not 10.0 <= t < 22.0
    assert events(tl, "free") == [{"type": "free", "from": 10.0, "until": 22.0, "category": "free"}]


def test_too_few_places_is_a_warning_not_an_error(lib):
    tl = compile_drill(grid(n=60), lib, "basic", voices_for(lib), reps=5)
    assert tl["drill"]["reps"] == 2
    assert any("only 2 of 5" in w for w in tl["warnings"])


def test_slow_persona_is_left_out_with_reason(lib):
    v = voices_for(lib, seconds_per_char=0.06, personas=("fast", "slow"))
    tl = compile_drill(grid(), lib, "basic", v, reps=1)
    assert tl["personas"] == ["fast"]
    assert any("persona slow left out" in w for w in tl["warnings"])
    assert set(tl["clips"]) == {"fast"}


def test_half_time_doubles_the_room(lib):
    v = voices_for(lib, seconds_per_char=0.06, personas=("slow",))
    with pytest.raises(CompileError):
        compile_drill(grid(), lib, "basic", v, reps=1)
    tl = compile_drill(grid(n=300), lib, "basic", v, reps=1, half=True)
    assert tl["personas"] == ["slow"]
    times = [e["time"] for e in events(tl, "step")]
    assert times[1] - times[0] == pytest.approx(
        2 * 2 * 0.5
    )  # a slow = 2 usable counts = 4 grid counts


def test_half_time_follows_phrases_on_odd_counts(lib):
    g = grid(n=300)
    shifted = Grid(**{**g.to_json(), "phrases": g.beats[1::8]})  # phrases on odd counts
    tl = compile_drill(shifted, lib, "basic", voices_for(lib), reps=1, half=True)
    first = events(tl, "step")[0]["time"]
    assert first in shifted.phrases


def test_unknown_sequence(lib):
    with pytest.raises(CompileError):
        compile_drill(grid(), lib, "nope", voices_for(lib))


def test_collect_clips_covers_everything_the_drill_needs(lib, tmp_path):
    from tango_sergeant.voice.render import ClipStore
    from test_voice import SentenceBackend

    steps = choreo.pad_to_phrase(choreo.expand_sequence(lib.sequences["basic"], lib.figures))
    persona = Persona(id="p", name="p", voice="v")
    store = ClipStore(SentenceBackend(), tmp_path)
    found, fresh = collect_clips(store, persona, steps, lib)
    assert set(needed_texts(steps, lib, persona)) <= set(found)
    assert fresh > 0
    assert ("call_relaxed", "WAIT") in found
    again, fresh2 = collect_clips(store, persona, steps, lib)
    assert fresh2 == 0 and again == found
