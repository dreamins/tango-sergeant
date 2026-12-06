from pathlib import Path

import pytest

from tango_sergeant import choreo, mix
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
    assert ("call_relaxed", "Wait") in found
    again, fresh2 = collect_clips(store, persona, steps, lib)
    assert fresh2 == 0 and again == found


def test_announcements_name_the_next_figure_in_time(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, lead=0.5)
    steps = events(tl, "step")
    starts = {}
    for e in steps:
        starts.setdefault(e["figure"], e["time"])
    ann = {e["figure"]: e for e in events(tl, "announce")}
    assert set(ann) == {"walk_pair", "closing", "change"}  # walk_pair x2 announced once
    # quick figures get their rhythm previewed, per role; others "NEXT: NAME"
    assert ann["closing"]["L1"]["leader"] == [
        "CLOSING QUICK-QUICK-SLOW: forward, side, close.",
        "NEXT: CLOSING QUICK-QUICK-SLOW",
    ]
    assert ann["closing"]["L1"]["follower"][0] == "CLOSING QUICK-QUICK-SLOW: back, side, close."
    # a one-step figure names itself in its call: no L1 announcement
    assert ann["change"]["L1"]["leader"] == []
    assert ann["change"]["L2"]["text"] == "NEXT: WEIGHT CHANGE"  # L2 also says NEXT
    # an announcement must end after the previous figure starts, so no other figure comes
    # between it and the figure it names
    first_count = events(tl, "count")[0]["at"]
    assert ann["walk_pair"]["L1"]["after"] == pytest.approx(first_count)
    assert ann["closing"]["L1"]["after"] == pytest.approx(starts["walk_pair"] + 2 * 1.0)
    assert ann["change"]["L1"]["after"] == pytest.approx(starts["closing"])
    # the planner says each announcement inside its window, falling back to shorter options
    for p in mix.plan(tl, "fast", "L1"):
        if p.kind == "announce":
            a = next(x for x in ann.values() if p.text in x["L1"]["leader"])
            assert a["L1"]["after"] <= p.start and p.end <= a["L1"]["until"] + 1e-9
    assert ann["closing"]["L1"]["preview"] and not ann["change"]["L1"]["preview"]
    assert ann["walk_pair"]["L1"]["at"] == pytest.approx(first_count)  # in the count-in
    for a in ann.values():
        fig_start = starts[a["figure"]]
        first = next(e for e in steps if e["figure"] == a["figure"])
        assert a["L1"]["until"] == a["L3"]["end"] == pytest.approx(fig_start - first["lead"])
        assert a["L2"]["at"] == pytest.approx(max(a["L1"]["at"], fig_start - 4 * 0.5))


def test_longer_rest_between_reps(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=2, rest_phrases=2)
    starts = [e["time"] for e in events(tl, "step") if e["index"] == 0]
    assert round((starts[1] - starts[0]) / 0.5) == 16 + 16


def test_lead_scales_with_the_gap():
    from tango_sergeant.compile import MIN_LEAD, lead_for

    assert lead_for(2.12) == 0.5  # half-time slow: full lead
    assert lead_for(1.06) == pytest.approx(0.424)  # normal slow
    assert lead_for(0.5) == MIN_LEAD  # never closer than this


def test_self_naming_figures_are_not_announced(lib):
    from tango_sergeant.compile import self_naming

    assert self_naming(lib, "walk_pair", "leader")  # WALK!, WALK!
    assert self_naming(lib, "walk_pair", "follower")  # back, back
    assert self_naming(lib, "change", "leader")  # one step
    assert not self_naming(lib, "closing", "leader")


def test_preview_only_where_a_step_is_said_on_its_count(lib):
    normal = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    half = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, half=True)
    closing = {
        name: next(e for e in tl["events"] if e["type"] == "announce" and e["figure"] == "closing")
        for name, tl in (("normal", normal), ("half", half))
    }
    assert closing["normal"]["L1"]["preview"]
    assert closing["normal"]["L1"]["leader"][0].startswith("CLOSING QUICK-QUICK-SLOW:")
    # half time: every step is called ahead, so the preview would only repeat the calls
    assert not closing["half"]["L1"]["preview"]
    assert closing["half"]["L1"]["leader"] == [
        "NEXT: CLOSING QUICK-QUICK-SLOW",
    ]
    assert all(e["mode"] == "ahead" for e in half["events"] if e["type"] == "step")


def test_slow_steps_are_called_ahead_and_quick_steps_in_the_gap(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, lead=0.5)
    steps = [e for e in events(tl, "step") if not e["padding"]]
    # walks (slows) and the step after a slow are called ahead; a slow is 1.0 s here, so the
    # call ends 0.4 s early (40 % of the gap, between MIN_LEAD and the 0.5 s maximum)
    for e in steps[:5] + steps[7:]:
        assert e["mode"] == "ahead" and e["lead"] == pytest.approx(0.4)
        assert e["call_end"] == pytest.approx(e["time"] - 0.4)
    assert steps[1]["call_slot"] == pytest.approx(1.0 - 0.4 - 0.05)
    # the steps after a quick (closing: side, close) are called in the gap (rule 3), short form
    # only: ending 0.22 s before the step when another quick follows, else 0.15 s; starting no
    # earlier than 0.30 s before the previous landing
    side, close = steps[5], steps[6]
    assert side["mode"] == close["mode"] == "quick"
    assert side["call_end"] == pytest.approx(side["time"] - 0.22)  # close is quick too
    assert close["call_end"] == pytest.approx(close["time"] - 0.15)
    assert side["timings"][0]["earliest"] == pytest.approx(steps[4]["time"] - 0.30)
    assert side["call_slot"] == pytest.approx(0.5 + 0.30)  # the most room, sliding to lead 0
    assert [x["mode"] for x in side["timings"]] == ["quick", "chant"]
    assert side["timings"][0]["only"]["leader"] == ["call_relaxed|Side", "call|Side"]


def test_each_role_gets_its_own_calls_in_sentence_case(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    first = events(tl, "step")[0]
    assert first["calls"]["leader"] == [
        "call_relaxed|Left... forward",
        "call_relaxed|Walk!",
        "call|Left... forward",
        "call|Walk!",
    ]
    assert first["calls"]["follower"] == [
        "call_relaxed|Right, back",
        "call_relaxed|Back",
        "call|Right, back",
        "call|Back",
    ]
    assert first["cue"] == {"leader": "WALK!", "follower": "BACK"}  # capitals on screen
    wait = [e for e in events(tl, "step") if e["padding"]][0]
    assert (
        wait["calls"]["leader"] == wait["calls"]["follower"] == ["call_relaxed|Wait", "call|Wait"]
    )


def test_named_forms_for_the_first_step_of_an_announced_figure(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, lead=0.5)
    steps = events(tl, "step")
    closing = next(e for e in steps if e["figure"] == "closing")
    assert closing["named"]["leader"] == [
        "call_relaxed|Closing quick-quick-slow: forward",
        "call|Closing quick-quick-slow: forward",
    ]
    assert closing["named"]["follower"][0] == "call_relaxed|Closing quick-quick-slow: right, back"
    # starts at least 0.10 s after the previous landing and ends at the normal lead
    previous = steps[steps.index(closing) - 1]
    assert closing["named_end"] == pytest.approx(closing["time"] - closing["lead"])
    assert closing["named_slot"] == pytest.approx(closing["named_end"] - previous["time"] - 0.10)
    walk = steps[0]
    assert walk["named"] == {"leader": [], "follower": []}  # self-naming: no name
    second = next(e for e in steps if e["figure"] == "closing" and e["key"] == "closing/1")
    assert second["named"] == {"leader": [], "follower": []}


def test_follower_words():
    from tango_sergeant.compile import follower_texts

    real = choreo.load_library(Path(__file__).parents[1] / "choreo")
    out = real.figures["walk_out"].steps
    assert [follower_texts(st) for st in out] == [["Right, out", "Out"], ["Left, out", "Out"]]
    assert follower_texts(real.figures["walk_in"].steps[0]) == ["Right, back", "Back"]
    change = real.figures["weight_change_right"].steps[0]
    assert follower_texts(change)[0].endswith(", change")  # names her foot
    touches = [
        follower_texts(st)
        for fig in real.figures.values()
        for st in fig.steps
        if st.follower and st.follower.action == "close" and not st.follower.transfers
    ]
    assert touches and all(t[-1] == "Touch" for t in touches)  # "close" always takes weight


def test_timing_chain_before_silence(lib):
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1, lead=0.5)
    walk = events(tl, "step")[1]  # a slow after a slow: 1.0 s gap, lead 0.4
    modes = [
        (x["mode"], round(walk["time"] - x.get("call_end", walk["time"]), 3))
        for x in walk["timings"]
    ]
    assert modes == [("ahead", 0.4), ("ahead", 0.35), ("ahead", 0.35), ("chant", 0.0)]
    slots = [x["slot"] for x in walk["timings"]]
    assert slots[0] < slots[1]  # the shorter lead gives more room
    # last resort (rule 2): the short form only, starting on the previous landing itself
    assert slots[2] == pytest.approx(slots[1] + 0.05)
    assert walk["timings"][2]["only"]["leader"] == ["call_relaxed|Walk!", "call|Walk!"]


def test_steps_silent_at_playback_are_warned(lib):
    quick = compile_drill(grid(), lib, "basic", voices_for(lib), reps=1)
    assert not [w for w in quick["warnings"] if "silent at playback" in w]
    wordy = compile_drill(grid(), lib, "basic", voices_for(lib, 0.1), reps=1)
    assert [w for w in wordy["warnings"] if "silent at playback" in w] == [
        "fast, leader, L1: 1 steps silent at playback: FORWARD (closing/0)"
    ]
