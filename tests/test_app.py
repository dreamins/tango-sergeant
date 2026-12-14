"""The app's timing logic (app/plan.js) against the Python reference, and the static server."""

import json
import re
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path

import pytest

from tango_sergeant import choreo, mix, serve
from tango_sergeant.compile import COUNT_IN, compile_drill, write_timeline
from test_compile import FIXTURES, grid, voices_for

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


@pytest.fixture
def timeline():
    lib = choreo.load_library(FIXTURES)
    return compile_drill(grid(free=[(70.0, 80.0)]), lib, "basic", voices_for(lib), reps=3)


def run_js(timeline: dict, tmp_path: Path, level, times=()) -> dict:
    if isinstance(level, dict):
        level = json.dumps(level)
    path = tmp_path / "tl.json"
    path.write_text(json.dumps(timeline), encoding="utf-8")
    out = subprocess.run(
        [NODE, str(ROOT / "tests" / "js" / "plan_cli.mjs"), str(path), "fast", level]
        + [str(t) for t in times],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("level", ["L1", "L2", "L3"])
@pytest.mark.parametrize("role", ["leader", "follower"])
def test_js_plan_matches_python(timeline, tmp_path, level, role):
    js = run_js(timeline, tmp_path, f"{level}@{role}")["cues"]
    py = mix.plan(timeline, "fast", level, role=role)
    assert [(c["kind"], c["text"], c["file"], c["mode"], c["pan"]) for c in js] == [
        (p.kind, p.text, p.file, p.mode, p.pan) for p in py
    ]
    for c, p in zip(js, py, strict=True):
        assert c["start"] == pytest.approx(p.start, abs=1e-9)


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_js_plan_matches_python_with_mixed_levels(timeline, tmp_path):
    levels = {"walk_pair": "L3", "closing": "L0"}
    js = run_js(timeline, tmp_path, levels)["cues"]
    py = mix.plan(timeline, "fast", levels)
    assert [(c["kind"], c["text"]) for c in js] == [(p.kind, p.text) for p in py]
    calls = {p.text for p in py if p.kind == "call"}
    assert "Walk!" not in calls and "Left... forward" not in calls  # L3 figure: no step calls
    assert calls  # the L0 figure is called like L1


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_screen_changes_on_the_count(timeline, tmp_path):
    steps = [e for e in timeline["events"] if e["type"] == "step"]
    counts = [e for e in timeline["events"] if e["type"] == "count"]
    s = steps[3]
    times = [s["time"] - 0.01, s["time"] + 0.001, counts[1]["at"] + 0.01, 75.0, 0.5]
    screens = run_js(timeline, tmp_path, "L1", times)["screens"]
    assert screens[0]["step"] == steps[2]["index"]
    assert screens[1]["step"] == s["index"] and screens[1]["mode"] == "step"
    assert screens[2]["mode"] == "count" and screens[2]["count"] == "SIX"
    assert screens[3]["mode"] == "free"
    assert screens[4]["mode"] == "idle"
    # dot = position of the count in its phrase: rep starts are phrase starts
    assert run_js(timeline, tmp_path, "L1", [steps[0]["time"] + 0.01])["screens"][0]["dot"] == 0


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_rest_between_reps(timeline, tmp_path):
    steps = [e for e in timeline["events"] if e["type"] == "step"]
    last_of_first = max((e for e in steps if e["rep"] == 0), key=lambda e: e["time"])
    t = last_of_first["time"] + 1.5  # past its 1 count, before the next count-in
    screen = run_js(timeline, tmp_path, "L1", [t])["screens"][0]
    assert screen["mode"] == "rest" and screen["rep"] == 1


def test_index_lists_builds(tmp_path, timeline):
    write_timeline(
        {**timeline, "track": {"id": "abc", "title": "T", "music": "music.opus"}},
        tmp_path / "abc" / "drills" / "basic.json",
    )
    (tmp_path / "abc" / "drills" / "junk.json").write_text("{not json", encoding="utf-8")
    index = json.loads(serve.write_index(tmp_path).read_text(encoding="utf-8"))
    assert [b["id"] for b in index["builds"]] == ["abc/basic"]
    b = index["builds"][0]
    assert b["timeline"] == "abc/drills/basic.json" and b["music"] == "abc/music.opus"
    assert b["personas"] == ["fast"]


def test_server_maps_app_and_out(tmp_path):
    app, out = tmp_path / "app", tmp_path / "out"
    (app / "icons").mkdir(parents=True)
    (app / "index.html").write_text("<!doctype html>app", encoding="utf-8")
    (out / "voice" / "p").mkdir(parents=True)
    (out / "voice" / "p" / "k.opus").write_bytes(b"OggS")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    server = serve.make_server("127.0.0.1", 0, app, out)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(base + "/") as r:
            assert r.read().endswith(b"app")
        with urllib.request.urlopen(base + "/out/voice/p/k.opus") as r:
            assert r.headers["Content-Type"] == "audio/ogg"
            assert r.headers["Cache-Control"] == "no-store"
        with urllib.request.urlopen(base + "/stamp") as r:
            first = json.loads(r.read())["stamp"]
        (out / "figures.json").write_text("{}", encoding="utf-8")  # an export
        with urllib.request.urlopen(base + "/stamp") as r:
            assert json.loads(r.read())["stamp"] != first
        for bad in ("/../secret.txt", "/out/../secret.txt", "/icons/"):
            with pytest.raises(urllib.error.HTTPError):
                urllib.request.urlopen(base + bad)
    finally:
        server.shutdown()
        server.server_close()


def test_the_app_keeps_no_cache_and_reloads_when_rebuilt():
    """A page left open showed old drills and texts after a rebuild, twice. Nothing is cached
    any more; the old service worker only removes itself; the page polls the stamp."""
    sw = (ROOT / "app" / "sw.js").read_text(encoding="utf-8")
    assert "caches.open" not in sw and "unregister()" in sw and '"fetch"' not in sw
    app = (ROOT / "app" / "app.js").read_text(encoding="utf-8")
    assert "serviceWorker.register" not in app and "fetch(`stamp?t=" in app
    assert serve.STAMP == "/stamp"
    for js in (ROOT / "app").glob("*.js"):
        for module in re.findall(r'from "\./([\w.]+)"', js.read_text(encoding="utf-8")):
            assert (ROOT / "app" / module).exists(), f"{module} (imported by {js.name})"


def test_no_handler_takes_the_event_for_its_own_argument():
    """`addEventListener("click", showFigures)` gave showFigures the click as its tab: the
    Figures button opened an empty list on the site and in the app. A function that takes
    arguments is wired through an arrow that passes them; a handler meant to get the event names
    its parameter e or event."""
    first = r"\s*(?:async\s*)?\(?\s*([\w{[])(\w*)"
    for js in (ROOT / "app").glob("*.js"):
        text = js.read_text(encoding="utf-8")
        found = re.findall(r"function\s+(\w+)\s*\(\s*([\w{[])(\w*)", text)
        arrows = r"(?:const|let)\s+(\w+)\s*=" + first + r"[^()=;]*\)?\s*=>"
        found += re.findall(arrows, text)
        takes_args = {name for name, a, b in found if a + b not in ("e", "ev", "event")}
        for name in re.findall(r"addEventListener\(\s*\"[\w:-]+\"\s*,\s*(\w+)\s*[,)]", text):
            assert name not in takes_args, f"{js.name}: {name} is given the event as its argument"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_js_unit_tests():
    result = subprocess.run(
        [NODE, "--test", *sorted(str(p) for p in (ROOT / "tests" / "js").glob("*.test.mjs"))],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_every_command_fits_the_now_band(timeline, tmp_path):
    """SPEC 11, "The drill screen": every word the drill can show as its command (the count-in,
    each step's cue of every figure in both roles, the app's own words) has a size on the ladder
    at which no word is broken and the lines fit the band; every cue also fits Next at 12 u."""
    from tango_sergeant.compile import step_cue

    fixtures = choreo.load_library(FIXTURES)
    half = compile_drill(grid(), fixtures, "basic", voices_for(fixtures), reps=2, half=True)
    items = set()
    for tl in (timeline, half):
        for e in tl["events"]:
            if e["type"] == "count":
                items.add((e["text"], "count"))
            elif e["type"] == "step":
                items.update((e["cue"][r], "step") for r in ("leader", "follower"))
    for lib in (fixtures, choreo.load_library(ROOT / "choreo")):
        for fig in lib.figures.values():
            for st in fig.steps:
                items.update((step_cue(st, r), "step") for r in ("leader", "follower"))
    items.add(("WAIT", "step"))  # a padding step
    items.update((w, "rest") for w in ("READY", "FREE", "REST", "DONE", "PAUSED", "LISTEN"))
    path = tmp_path / "words.json"
    words = [{"text": t, "mode": m} for t, m in sorted(items)]
    path.write_text(json.dumps(words), encoding="utf-8")
    out = subprocess.run(
        [NODE, str(ROOT / "tests" / "js" / "layout_cli.mjs"), str(path)],
        capture_output=True,
        text=True,
        check=True,
    )
    sizes = json.loads(out.stdout)
    assert len(sizes) == len(items) and any(s["mode"] == "count" for s in sizes)
    for s in sizes:
        room = 20 if s["mode"] == "step" else 42
        assert s["lines"], f"{s['text']!r} breaks inside a word even at {s['size']} u"
        assert len(s["lines"]) * s["size"] <= room, s
        if s["mode"] == "step":
            # Next: the label (about 14 u with its space) and the cue at 12 u on one line
            assert len(s["text"]) * 0.66 * 12 + 14 <= 100, f"{s['text']!r} is too wide for Next"
    counts = {s["text"]: s["size"] for s in sizes if s["mode"] == "count"}
    assert set(counts.values()) == {30}, counts


def test_figure_export_has_what_the_app_needs():
    from tango_sergeant import export

    lib = choreo.load_library(FIXTURES)
    data = export.figure_data(lib)
    walk = data["figures"]["walk_pair"]
    assert walk["calls"]["l2"] == "WALK"
    assert [s["leader"] for s in walk["steps"]] and walk["counts"] == 4
    assert set(walk["explain"]) == set(export.EXPLAIN_ORDER)
    assert data["sequences"]["basic"]["figures"][0] == "walk_pair"


def _hand_timeline() -> dict:
    """Two IN calls in a row and an announcement that only fits in its short form."""

    def step(key, end):
        calls = [f"call|{key}"]
        return {
            "type": "step",
            "key": key,
            "figure": "f",
            "mode": "ahead",
            "calls": {"leader": calls, "follower": calls},
            "call_slot": 1.0,
            "call_end": end,
            "timings": [{"mode": "ahead", "call_end": end, "slot": 1.0}],
            "rep": 0,
            "index": int(end),
        }

    def c(name, d):
        return {"duration": d, "file": f"{name}.opus"}

    return {
        "personas": ["fast"],
        "clips": {
            "fast": {
                "call|IN": c("in", 0.5),
                "call|OUT": c("out", 0.5),
                "announce|NEXT: LONG ONE": c("long", 1.5),
                "announce|LONG ONE": c("short", 0.7),
            }
        },
        "events": [
            step("IN", 1.0),
            step("IN", 2.0),  # repeats IN: gives way to the announcement
            {
                "type": "announce",
                "figure": "f",
                "L1": {
                    "leader": ["NEXT: LONG ONE", "LONG ONE"],
                    "follower": ["NEXT: LONG ONE", "LONG ONE"],
                    "at": 1.05,
                    "until": 2.4,
                },
            },
            step("OUT", 3.0),  # a new call: keeps its place (2.5..3.0)
        ],
    }


def test_repeats_give_way_and_announcements_fall_back(tmp_path):
    tl = _hand_timeline()
    py = mix.plan(tl, "fast", "L1")
    assert [(p.text, round(p.start, 3)) for p in py] == [
        ("IN", 0.5),
        ("LONG ONE", 1.05),  # the long form (1.5 s) cannot fit between 1.05 and 2.4
        ("OUT", 2.5),
    ]
    js = run_js(tl, tmp_path, "L1")["cues"]
    assert [(c["text"], round(c["start"], 3)) for c in js] == [
        (p.text, round(p.start, 3)) for p in py
    ]


def _count_in_timeline(call_duration: float | None) -> dict:
    """Count-in at 0, 0.5, 1.0, 1.5 s (0.3 s words) and a first step at 2.0 s."""
    clips = {f"count|{w}": {"duration": 0.3, "file": f"{w}.opus"} for w in COUNT_IN}
    events = [
        {"type": "count", "rep": 0, "text": w, "at": 0.5 * j, "slot": 0.48}
        for j, w in enumerate(COUNT_IN)
    ]
    if call_duration is not None:
        clips["call|GO"] = {"duration": call_duration, "file": "go.opus"}
        events.append(
            {
                "type": "step",
                "rep": 0,
                "index": 0,
                "key": "f/0",
                "figure": "f",
                "calls": {"leader": ["call|GO"], "follower": ["call|GO"]},
                "call_slot": 2.0,
                "call_end": 1.6,
                "timings": [{"mode": "ahead", "call_end": 1.6, "slot": 2.0}],
            }
        )
    return {"personas": ["fast"], "clips": {"fast": clips}, "events": events}


@pytest.mark.parametrize(
    ("call", "expected"),
    [
        (None, ["FIVE", "SIX", "SEVEN", "EIGHT"]),  # nothing in the way: the whole count-in
        # each word needs the next one: once the call takes EIGHT, the count-in goes (the
        # step tick carries the pulse instead, SPEC section 10)
        (0.15, ["GO"]),
        (0.5, ["GO"]),
    ],
)
def test_no_stray_count_words(tmp_path, call, expected):
    tl = _count_in_timeline(call)
    py = [p.text for p in mix.plan(tl, "fast", "L1")]
    assert py == expected
    js = [c["text"] for c in run_js(tl, tmp_path, "L1")["cues"]]
    assert js == expected


def test_timing_comes_before_wording(tmp_path):
    """A long script line that fits only on the count must not beat a short cue that fits ahead."""
    tl = {
        "personas": ["fast"],
        "clips": {
            "fast": {
                "call|Left, in": {"duration": 0.8, "file": "long.opus"},
                "call|IN": {"duration": 0.45, "file": "short.opus"},
            }
        },
        "events": [
            {
                "type": "step",
                "rep": 0,
                "index": 0,
                "key": "walk/0",
                "figure": "walk",
                "calls": {"leader": ["call|Left, in", "call|IN"], "follower": ["call|IN"]},
                "call_slot": 0.5,
                "call_end": 1.6,
                "timings": [
                    {"mode": "ahead", "call_end": 1.6, "slot": 0.5},
                    {"mode": "ahead", "call_end": 1.65, "slot": 0.55},
                    {"mode": "chant", "call_start": 2.0, "slot": 0.98},
                ],
            }
        ],
    }
    py = [(p.text, round(p.start, 3)) for p in mix.plan(tl, "fast", "L1")]
    assert py == [("IN", 1.15)]
    js = [(c["text"], round(c["start"], 3)) for c in run_js(tl, tmp_path, "L1")["cues"]]
    assert js == py


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("role", ["leader", "follower"])
def test_js_ticks_match_python(timeline, tmp_path, role):
    levels = {"walk_pair": "L3", "closing": "L1"}
    js = run_js(timeline, tmp_path, f"{json.dumps(levels)}@{role}")["ticks"]
    py = mix.ticks(timeline, levels, role)
    assert [(round(t, 6), p) for t, p in js] == [(round(t, 6), p) for t, p in py]
    assert py, "closing is L1: its steps tick"
    walk = {
        e["time"] for e in timeline["events"] if e["type"] == "step" and e["figure"] == "walk_pair"
    }
    assert not walk & {t for t, _ in py}, "L3 figures do not tick"


def test_tick_pans_to_the_stepping_foot(timeline):
    steps = {e["time"]: e for e in timeline["events"] if e["type"] == "step"}
    for t, pan in mix.ticks(timeline, "L1", "leader"):
        if t in steps:
            foot = steps[t]["leader"][:2]
            assert pan == {"LF": -mix.PAN, "RF": mix.PAN}.get(foot, 0.0)
    # rule 9: every step call, short forms too, leans to its foot; announcements are centred
    placed = mix.plan(timeline, "fast", "L1")
    assert {p.pan for p in placed if p.kind == "call" and p.text == "In"} <= {-mix.PAN, mix.PAN}
    assert all(p.pan == 0.0 for p in placed if p.kind != "call")
    assert mix.stereo_gains(0.0) == (1.0, 1.0)
    left, right = mix.stereo_gains(mix.PAN)
    assert right > 0.95 and left < 0.3


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("level", ["L1", "L2"])
@pytest.mark.parametrize("role", ["leader", "follower"])
def test_js_plan_matches_python_at_half_time(tmp_path, level, role):
    # half time gives room for named calls (rule 4) over three repetitions (rule 12)
    lib = choreo.load_library(FIXTURES)
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=3, half=True)
    js = run_js(tl, tmp_path, f"{level}@{role}")["cues"]
    py = mix.plan(tl, "fast", level, role=role)
    assert [(c["kind"], c["text"], c["mode"], c["pan"], c["tag"]) for c in js] == [
        (p.kind, p.text, p.mode, p.pan, p.tag) for p in py
    ]
    for c, p in zip(js, py, strict=True):
        assert c["start"] == pytest.approx(p.start, abs=1e-9)
    if level == "L1":
        assert any(p.mode == "named" for p in py)


def test_figure_export_links_a_rendered_preview(tmp_path):
    from tango_sergeant import export

    lib = choreo.load_library(FIXTURES)
    assert "video" not in export.figure_data(lib, out=tmp_path)["figures"]["walk_pair"]
    (tmp_path / "anim").mkdir()
    (tmp_path / "anim" / "walk_pair.mp4").write_bytes(b"")
    walk = export.figure_data(lib, out=tmp_path)["figures"]["walk_pair"]
    assert walk["video"] == "anim/walk_pair.mp4"


def test_figure_export_links_the_live_couple(tmp_path):
    from tango_sergeant import export

    lib = choreo.load_library(FIXTURES)
    anim = tmp_path / "anim"
    anim.mkdir()
    (anim / "walk_pair.anim.json").write_text("{}")
    data = export.figure_data(lib, out=tmp_path)
    assert "anim" not in data["figures"]["walk_pair"]  # no steps file: not playable
    assert "model" not in data
    (anim / "walk_pair.steps.json").write_text("{}")
    (anim / "couple.glb").write_bytes(b"")
    data = export.figure_data(lib, out=tmp_path)
    walk = data["figures"]["walk_pair"]
    assert walk["anim"] == "anim/walk_pair.anim.json"
    assert walk["anim_steps"] == "anim/walk_pair.steps.json"
    assert data["model"] == "anim/couple.glb"


def _torso_library():
    """The fixture library with torso cues: the walks get one per role, the closing's quicks
    and its slow too (the quicks must fall back to their foot words: rule 13)."""
    from tango_sergeant.choreo.model import TorsoCue

    lib = choreo.load_library(FIXTURES)
    cues = {
        "walk_pair": [("Chest forward", "He comes, back")] * 2,
        "closing": [
            ("Chest forward", "He comes"),
            ("Chest right", "With him"),
            ("Stop", "He stops"),
        ],
    }
    for fid, pairs in cues.items():
        fig = lib.figures[fid]
        steps = [
            st.model_copy(update={"lead": TorsoCue(short=lead), "feel": TorsoCue(short=feel)})
            for st, (lead, feel) in zip(fig.steps, pairs, strict=True)
        ]
        lib.figures[fid] = fig.model_copy(update={"steps": steps})
    return lib


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("role", ["leader", "follower"])
@pytest.mark.parametrize("half", [True, False])
def test_js_plan_matches_python_in_the_torso_layer(tmp_path, role, half):
    """SPEC 10, rule 13: the torso cue where it fits ahead, the foot form elsewhere; the app's
    planner and the reference agree."""
    lib = _torso_library()
    tl = compile_drill(grid(), lib, "basic", voices_for(lib), reps=3, half=half)
    js = run_js(tl, tmp_path, f"L1@{role}@torso")["cues"]
    py = mix.plan(tl, "fast", "L1", role=role, layer="torso")
    assert [(c["kind"], c["text"], c["mode"], c["pan"], c["tag"]) for c in js] == [
        (p.kind, p.text, p.mode, p.pan, p.tag) for p in py
    ]
    for c, p in zip(js, py, strict=True):
        assert c["start"] == pytest.approx(p.start, abs=1e-9)
    torso = {
        "leader": {"Chest forward", "Chest right", "Stop"},
        "follower": {"He comes, back", "He comes", "With him", "He stops"},
    }[role]
    said = [p for p in py if p.kind == "call" and p.text in torso]
    assert all(p.mode == "ahead" for p in said)  # never on the count, never as a quick call
    if half:
        assert any(p.text in ("Chest forward", "He comes, back") for p in said)
    steps_layer = mix.plan(tl, "fast", "L1", role=role)
    assert not any(p.text in torso for p in steps_layer if p.kind == "call")
    assert tl["outline_torso"].endswith("By the chest.") == half


def test_the_app_reads_the_motion_format_the_bake_writes():
    """anim.json's layout number is raised in the bake and the app together, so a stale page
    reloads instead of drawing new files with old code."""
    root = Path(__file__).resolve().parents[1]
    bake = (root / "src/tango_sergeant/anim/blender/bake.py").read_text(encoding="utf-8")
    motion = (root / "app/motion.js").read_text(encoding="utf-8")
    written = re.search(r"^ANIM_FORMAT = (\d+)$", bake, re.M)
    read = re.search(r"^export const MOTION_FORMAT = (\d+);$", motion, re.M)
    assert written and read and written.group(1) == read.group(1)


def _quick_run(second_landing: float) -> dict:
    """A slow ROCK at 1.0, then two quick CHANGE steps at 1.5 and `second_landing`, with a
    relaxed (0.71 s) and a fast (0.595 s) rendering of "Change" (SPEC 10, rule 3)."""
    clips = {
        "call|Rock": {"duration": 0.4, "file": "rock.wav"},
        "call_relaxed|Change": {"duration": 0.71, "file": "change-relaxed.wav"},
        "call|Change": {"duration": 0.595, "file": "change.wav"},
    }
    change = ["call_relaxed|Change", "call|Change"]

    def quick(i: int, time: float, previous: float, lead: float) -> dict:
        x = {
            "mode": "quick",
            "call_end": time - lead,
            "earliest": previous - 0.30,
            "slot": time - (previous - 0.30),
            "only": {"leader": change, "follower": change},
        }
        return {
            "type": "step",
            "key": f"cadencia/{i}",
            "figure": "cadencia",
            "place": 0,
            "rep": 0,
            "index": i,
            "time": time,
            "leader": "RF change",
            "follower": "LF change",
            "calls": {"leader": change, "follower": change},
            "timings": [x],
            "self_naming": {"leader": False, "follower": False},
        }

    rock = {
        "type": "step",
        "key": "cadencia/0",
        "figure": "cadencia",
        "place": 0,
        "rep": 0,
        "index": 0,
        "time": 1.0,
        "leader": "LF fwd",
        "follower": "RF back",
        "calls": {"leader": ["call|Rock"], "follower": ["call|Rock"]},
        "timings": [{"mode": "ahead", "call_end": 0.6, "slot": 0.5}],
        "self_naming": {"leader": False, "follower": False},
    }
    return {
        "personas": ["fast"],
        "clips": {"fast": clips},
        "events": [rock, quick(1, 1.5, 1.0, 0.22), quick(2, second_landing, 1.5, 0.15)],
    }


@pytest.mark.parametrize(
    ("second_landing", "expected"),
    [
        # the relaxed "Change" would leave no room for the next quick call: both hurried
        (2.0, ["Rock", "change.wav", "change.wav"]),
        # room enough after the relaxed one: the voice is not hurried
        (2.2, ["Rock", "change-relaxed.wav", "change-relaxed.wav"]),
    ],
)
def test_a_run_of_quick_calls_is_hurried_only_where_the_next_needs_it(
    tmp_path, second_landing, expected
):
    """SPEC 10 rule 3; the same word again outside a self-naming figure is a call (rule 6)."""
    tl = _quick_run(second_landing)
    placed = [p for p in mix.plan(tl, "fast", "L1") if p.kind == "call"]
    got = ["Rock" if p.text == "Rock" else p.file for p in placed]
    assert got == expected
    assert all(p.priority == mix.PRIORITY["call"] for p in placed)
    if NODE is not None:
        cues = [c for c in run_js(tl, tmp_path, "L1")["cues"] if c["kind"] == "call"]
        assert [(c["file"], round(c["start"], 6)) for c in cues] == [
            (p.file, round(p.start, 6)) for p in placed
        ]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("half", [False, True])
def test_count_instants_do_not_depend_on_role_level_layer_or_persona(tmp_path, half):
    """SPEC 11, "Two phones in sync" (P18 item 4): a run's timeline is one thing, the same on
    both phones; role, level, layer and persona change what is spoken, never when a count falls.
    The instants every count and step fall on, and what the screen shows there, are the same for
    every combination; each phone's ticks and count words land only on those instants."""
    lib = _torso_library()
    tl = compile_drill(
        grid(), lib, "basic", voices_for(lib, personas=("fast", "slow")), reps=3, half=half
    )
    alone = compile_drill(
        grid(), lib, "basic", voices_for(lib, personas=("slow",)), reps=3, half=half
    )

    def instants(t):
        return [
            (e["type"], e.get("at", e.get("time")))
            for e in t["events"]
            if e["type"] in ("count", "step")
        ]

    assert instants(tl) == instants(alone)  # the voices a build carries move no count
    counts = sorted({e["at"] for e in tl["events"] if e["type"] == "count"})
    steps = sorted({e["time"] for e in tl["events"] if e["type"] == "step"})
    on_grid = set(counts) | set(steps)
    probe = [t + 0.001 for t in sorted(on_grid)]
    seen = {}
    for persona in ("fast", "slow"):
        for role in ("leader", "follower"):
            for layer in ("steps", "torso"):
                for level in ("L0", "L1", "L2", "L3", json.dumps({"walk_pair": "L3"})):
                    path = tmp_path / "tl.json"
                    path.write_text(json.dumps(tl), encoding="utf-8")
                    out = subprocess.run(
                        [
                            NODE,
                            str(ROOT / "tests" / "js" / "plan_cli.mjs"),
                            str(path),
                            persona,
                            f"{level}@{role}@{layer}",
                            *map(str, probe),
                        ],
                        capture_output=True,
                        text=True,
                        check=True,
                    )
                    js = json.loads(out.stdout)
                    seen[(persona, role, layer, level)] = js["screens"]
                    assert all(t in on_grid for t, _ in js["ticks"]), (persona, role, level)
                    for c in js["cues"]:
                        if c["kind"] == "count":
                            assert c["start"] in counts, (persona, role, layer, level, c)
    first = next(iter(seen.values()))
    assert all(screens == first for screens in seen.values())
    assert [s["count"] for s in first if s["mode"] == "count"]  # the count-in is on the screen
