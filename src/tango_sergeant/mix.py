"""Mix a compiled drill into one audio file: music ducked under the voice.

This is what the app does live with Web Audio; rendering it offline lets the
owner hear call timing before the app exists, and gives a file for listening
without the app (SPEC section 10, ``export-mix``). One persona and one
familiarity level per file.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import soundfile as sf

from .compile import COUNT_IN, GAP

DUCK_DB = -8.0
ATTACK = 0.020
RELEASE = 0.250
# What to say matters more than counting: the count-in only fills room an announcement leaves.
# New information first: a call ahead (what to do next) > a rhythm preview > a word on the
# count (confirmation) > other announcements > a call that only repeats the previous one (IN
# after IN) > count-in words > lines.
PRIORITY = {
    "call": 7,
    "preview": 6,
    "chant": 5,
    "announce": 4,
    "repeat": 3,
    "count": 2,
    "line": 1,
}


BREATH = 0.25  # silence after an announcement before the next step call (rule 11)


@dataclass(frozen=True)
class Placed:
    start: float
    duration: float
    priority: int
    kind: str
    text: str
    file: str
    latest: float | None = None  # may slide later, up to this start time
    fallbacks: tuple[Placed, ...] = ()  # shorter alternatives, tried in order if this one fails
    tag: str = ""  # "step:<rep>/<index>", "count:<rep>/<j>" or "ann:<place>:<rep>"
    mode: str = ""  # calls: "ahead", "quick", "named" or "chant"
    pan: float = 0.0  # -1 left .. 1 right (rule 9)

    @property
    def end(self) -> float:
        return self.start + self.duration


LEVELS = ("L0", "L1", "L2", "L3")


def plan(
    timeline: dict,
    persona: str,
    level: str | dict[str, str],
    seed: int = 0,
    role: str = "leader",
    layer: str = "steps",
) -> list[Placed]:
    """Choose and time every clip for one persona and role; lower priorities give way
    (SPEC section 10, cue rules).

    ``level`` is one level for every figure, or a mapping figure id -> level (missing
    figures are L1). L0 figures are drilled like L1. Padding steps follow the level of the
    figure before them. Each step position gets one wording for the whole drill, timing
    first (rule 2); the first step of an announced figure may carry its name (rule 4);
    announcements keep a breath before the next call (rule 11) and are the same in every
    repetition (rule 12). ``layer`` "torso" speaks each step's torso cue where it fits ahead
    and the foot forms elsewhere (rule 13). ``app/plan.js`` implements the same rules; tests
    keep them in step.
    """
    if persona not in timeline["personas"]:
        raise ValueError(f"persona {persona!r} is not in this timeline: {timeline['personas']}")
    if role not in ("leader", "follower"):
        raise ValueError("role must be leader or follower")
    if layer not in ("steps", "torso"):
        raise ValueError("layer must be steps or torso")
    levels = level if isinstance(level, dict) else {}
    default = "L1" if isinstance(level, dict) else level
    if default not in LEVELS or any(v not in LEVELS for v in levels.values()):
        raise ValueError("levels must be L0, L1, L2 or L3")

    def level_of(figure: str | None) -> str:
        lv = levels.get(figure, default) if figure else default
        return "L1" if lv == "L0" else lv

    # Rule 12: an announcement form is used only if it is placed in every repetition. Plan,
    # then drop forms some repetition could not take, until every place is consistent.
    skip: dict[int, int] = {}  # place -> number of leading options ruled out
    for _ in range(5):
        placed, options = _plan_once(timeline, persona, level_of, seed, role, skip, layer)
        unsettled = _inconsistent(placed, options)
        if not unsettled:
            return placed
        for place, worst in unsettled.items():
            skip[place] = max(skip.get(place, 0) + 1, worst)
    # still inconsistent after the passes: leave those places unannounced
    unsettled = _inconsistent(placed, options)
    return [p for p in placed if not (p.tag.startswith("ann:") and _place(p) in unsettled)]


def _place(p: Placed) -> int:
    return int(p.tag.split(":")[1])


def _inconsistent(
    placed: list[Placed], options: dict[int, tuple[list[str], list[int]]]
) -> dict[int, int]:
    """Places whose announcement differs between repetitions (rule 12), with the index of the
    latest-ranked form any repetition fell back to (len(options) when one got none)."""
    out: dict[int, int] = {}
    for place, (opts, reps) in options.items():
        got = {
            int(p.tag.split(":")[2]): p.text for p in placed if p.tag.startswith(f"ann:{place}:")
        }
        index = [opts.index(got[r]) if got.get(r) in opts else len(opts) for r in reps]
        if len(set(index)) > 1:
            out[place] = max(index)
    return out


def _plan_once(
    timeline: dict,
    persona: str,
    level_of,
    seed: int,
    role: str,
    skip: dict[int, int],
    layer: str = "steps",
) -> tuple[list[Placed], dict[int, tuple[list[str], list[int]]]]:
    clips = timeline["clips"][persona]
    torso = layer == "torso"
    calls_of = "torso" if torso else "calls"
    named_of = "torso_named" if torso else "named"

    def ahead_only(e: dict) -> set[str]:
        """Torso cues are said ahead or not at all (rule 13)."""
        return set(e.get("torso_cue", {}).get(role, [])) if torso else set()

    def clip(kind: str, text: str):
        return clips.get(f"{kind}|{text}")

    steps = [e for e in timeline["events"] if e["type"] == "step"]

    # One wording per step position. Timing comes first: the first variant that fits every
    # occurrence at the normal lead; else at the shortest lead (or, for a quick step, in the
    # gap); else on the count. Failing all, the variant that fits the most occurrences.
    by_key: dict[str, list[dict]] = {}
    for e in steps:
        by_key.setdefault(e["key"], []).append(e)

    def allowed(e: dict, x: dict, key: str) -> bool:
        """A quick call takes only the short form (rule 3); a torso cue only the ahead mode."""
        if key in ahead_only(e) and x["mode"] != "ahead":
            return False
        return "only" not in x or key in x["only"][role]

    def fits(e: dict, key: str, depth: int = 99) -> bool:
        d = clips[key]["duration"]
        return any(d <= x["slot"] and allowed(e, x, key) for x in e["timings"][: depth + 1])

    wording: dict[str, str | None] = {}
    for k, occurrences in by_key.items():
        variants = [
            v for v in occurrences[0].get(calls_of, occurrences[0]["calls"])[role] if v in clips
        ]
        depths = max(len(e["timings"]) for e in occurrences)
        chosen = next(
            (
                v
                for depth in range(depths)
                for v in variants
                if all(fits(e, v, depth) for e in occurrences)
            ),
            None,
        )
        if chosen is None:
            counts = [sum(fits(e, v) for e in occurrences) for v in variants]
            best = max(counts, default=0)
            chosen = variants[counts.index(best)] if best else None
        wording[k] = chosen

    # Rule 4: the named form of a figure's first step, chosen once per place in the sequence.
    by_place: dict[int, list[dict]] = {}
    for e in steps:
        if e.get(named_of, {}).get(role):
            by_place.setdefault(e["place"], []).append(e)
    named: dict[int, str] = {}
    for place, occurrences in by_place.items():
        if level_of(occurrences[0].get("figure")) != "L1":
            continue
        variants = [v for v in occurrences[0][named_of][role] if v in clips]
        chosen = next(
            (
                v
                for v in variants
                if all(clips[v]["duration"] <= e["named_slot"] for e in occurrences)
            ),
            None,
        )
        if chosen is not None:
            named[place] = chosen

    def quick_fit(e: dict, x: dict, k: str, after: float) -> float | None:
        """Start of clip k as e's quick call when the previous call ends at `after`; None if it
        cannot end before e's landing."""
        d = clips[k]["duration"]
        if d > x["slot"] or not allowed(e, x, k):
            return None
        s = max(x["call_end"] - d, x["earliest"], after + GAP)
        return s if s + d <= e["time"] + 1e-9 else None

    def next_quick_fits(i: int, end: float, level: str) -> bool:
        """Rule 3: whether the step after steps[i] can still be called as a quick call, in some
        rendering, when steps[i]'s call ends at `end`. True when that step has no quick call."""
        if i + 1 >= len(steps):
            return True
        n = steps[i + 1]
        if n.get("figure"):
            level = level_of(n["figure"])
        named_next = n.get(named_of, {}).get(role) and named.get(n.get("place")) is not None
        if level != "L1" or named_next or wording.get(n["key"]) is None:
            return True
        quick = [x for x in n["timings"] if x["mode"] == "quick"]
        return not quick or any(
            quick_fit(n, x, k, end) is not None
            for x in quick
            for k in x["only"][role]
            if k in clips
        )

    wanted: list[Placed] = []
    modes: dict[tuple[int, int], str | None] = {}  # (rep, index) -> how the step is called
    current = level_of(None)
    previous_text = None
    last_end = -1e9
    for i, e in enumerate(steps):
        if e.get("figure"):
            current = level_of(e["figure"])
        rep, index = e.get("rep", 0), e.get("index", e["key"])
        key = named.get(e.get("place")) if e.get(named_of, {}).get(role) else None
        is_named = key is not None
        key = key or wording.get(e["key"])
        if current != "L1" or key is None:
            previous_text = None
            modes[(rep, index)] = None
            continue
        text = key.split("|", 1)[1]
        # the chosen clip first, then faster renderings of the same words (timing first)
        same = [key] + [
            v
            for v in e.get(calls_of, e["calls"])[role]
            if v in clips and v != key and v.split("|", 1)[1] == text
        ]
        start, mode = None, None
        if is_named:
            start, mode = e["named_end"] - clips[key]["duration"], "named"
        else:
            for x in e["timings"]:
                keys = same if "only" not in x else [v for v in x["only"][role] if v in clips]
                if x["mode"] == "quick":
                    # Rule 3: the relaxed rendering only if the next quick call still fits
                    # after it; otherwise the fastest rendering that fits.
                    fitting = [
                        (k, s) for k in keys if (s := quick_fit(e, x, k, last_end)) is not None
                    ]
                    if fitting:
                        key, start = next(
                            (
                                (k, s)
                                for k, s in fitting
                                if next_quick_fits(i, s + clips[k]["duration"], current)
                            ),
                            min(fitting, key=lambda f: clips[f[0]]["duration"]),
                        )
                        mode = "quick"
                        break
                    continue
                for k in keys:
                    d = clips[k]["duration"]
                    if d > x["slot"] or not allowed(e, x, k):
                        continue
                    s = x["call_start"] if x["mode"] == "chant" else x["call_end"] - d
                    start, mode, key = s, x["mode"], k
                    break
                if start is not None:
                    break
        c = clips[key]
        d = c["duration"]
        text = key.split("|", 1)[1]
        modes[(rep, index)] = mode
        if start is None:  # no room even on its count
            previous_text = text
            continue
        # Rule 6: a repeat is the same word again in a self-naming figure (IN after IN); in any
        # other figure the same word is a new step (the cadencia's change, change).
        again = text == previous_text and e.get("self_naming", {}).get(role, True)
        kind = "repeat" if again else "chant" if mode == "chant" else "call"
        previous_text = text
        last_end = start + d
        wanted.append(
            Placed(
                start,
                d,
                PRIORITY[kind],
                "call",
                text,
                c["file"],
                tag=f"step:{rep}/{index}",
                mode=mode,
                pan=pan_of_foot(e.get(role) or ""),
            )
        )

    # Rule 5: the rhythm preview only where a step of the figure is said on its count or not
    # at all, decided per place so every repetition hears the same form (rule 12).
    preview_places: dict[int, bool] = {}
    for e in timeline["events"]:
        if e["type"] == "announce" and e.get("place") is not None:
            rep = e.get("rep", 0)
            weak = any(modes.get((rep, i), "none") in (None, "chant") for i in e.get("steps", []))
            preview_places[e["place"]] = preview_places.get(e["place"], False) or weak

    lines_used: set[str] = set()
    options_by_place: dict[int, tuple[list[str], list[int]]] = {}
    for e in timeline["events"]:
        t = e["type"]
        if t == "count":
            keys = e.get("variants") or [f"count|{e['text']}"]
            ok = [
                clips[k] for k in keys if k in clips and clips[k]["duration"] <= e.get("slot", 1e9)
            ]
            c = ok[0] if ok else clip("count", e["text"])
            if c:
                j = COUNT_IN.index(e["text"]) if e["text"] in COUNT_IN else -1
                wanted.append(
                    Placed(
                        e["at"],
                        c["duration"],
                        PRIORITY["count"],
                        "count",
                        e["text"],
                        c["file"],
                        tag=f"count:{e.get('rep', 0)}/{j}",
                    )
                )
        elif t == "announce":
            lv = level_of(e.get("figure"))
            a = e[lv]
            place = e.get("place")
            if lv == "L1" and place in named:
                continue  # the name rides on the first step's call
            options = a[role] if role in a else [a["text"]]
            if isinstance(options, str):
                options = [options]
            preview = lv == "L1" and bool(a.get("preview")) and bool(options)
            if preview and not preview_places.get(place, True):
                options, preview = options[1:], False
            if place is not None:
                if place not in options_by_place:
                    options_by_place[place] = (list(options), [])
                options_by_place[place][1].append(e.get("rep", 0))
                cut = skip.get(place, 0)
                options, preview = options[cut:], preview and cut == 0
            if not options:  # a self-naming figure, or nothing fits in every repetition
                continue
            tag = f"ann:{place}:{e.get('rep', 0)}" if place is not None else ""
            first_prio = PRIORITY["preview" if preview else "announce"]
            if "at" not in a:  # L3: ends just before the figure
                c = clip("announce", options[0])
                if c:
                    wanted.append(
                        Placed(
                            a["end"] - c["duration"],
                            c["duration"],
                            PRIORITY["announce"],
                            "announce",
                            options[0],
                            c["file"],
                            tag=tag,
                        )
                    )
                continue
            earliest = max(a["at"], a.get("after", a["at"]))
            candidates = []
            for text in options:
                c = clip("announce", text)
                if not c:
                    continue
                latest = a["until"] - c["duration"] if "until" in a else earliest
                if latest < earliest:
                    continue  # too long for the room before the figure
                candidates.append(
                    Placed(
                        earliest,
                        c["duration"],
                        first_prio if text == options[0] else PRIORITY["announce"],
                        "announce",
                        text,
                        c["file"],
                        latest=latest,
                        tag=tag,
                    )
                )
            if candidates:
                wanted.append(replace(candidates[0], fallbacks=tuple(candidates[1:])))
        elif t in ("line", "free"):
            room = e["until"] - e["from"] if t == "line" else 4.0
            bank = timeline.get("lines", {}).get(persona, {}).get(e.get("category", ""))
            if bank is None:  # older timelines: any line clip
                bank = [k.split("|", 1)[1] for k in clips if k.startswith("line|")]
            choices = [
                (text, clips[f"line|{text}"])
                for text in bank
                if f"line|{text}" in clips and clips[f"line|{text}"]["duration"] <= room
            ]
            fresh = [o for o in choices if o[0] not in lines_used] or choices
            if fresh:
                fresh.sort(key=lambda o: o[0])
                text, c = fresh[(seed + len(lines_used)) % len(fresh)]  # deterministic rotation
                lines_used.add(text)
                wanted.append(
                    Placed(
                        e["from"],
                        c["duration"],
                        PRIORITY["line"],
                        "line",
                        text,
                        c["file"],
                        latest=e["from"] + room - c["duration"],
                    )
                )

    def gap(a: Placed, b: Placed) -> float:
        """Silence needed between a and a clip b after it."""
        return BREATH if a.kind == "announce" and b.kind == "call" else GAP / 2

    def clear(p: Placed, s: float) -> bool:
        return all(
            s + p.duration + gap(p, q) <= q.start or q.end + gap(q, p) <= s for q in accepted
        )

    accepted: list[Placed] = []
    for first in sorted(wanted, key=lambda p: (-p.priority, p.start)):
        for p in (first, *first.fallbacks):
            starts = [p.start]
            if p.latest is not None:
                around = [q.end + gap(q, p) for q in accepted]
                around += [q.start - gap(p, q) - p.duration for q in accepted]
                starts += sorted(x for x in around if p.start < x <= p.latest)
            s = next((x for x in starts if clear(p, x)), None)
            if s is not None:
                accepted.append(replace(p, start=s, fallbacks=()))
                break
    kept = _drop_echoes(_drop_stray_counts(accepted))
    return sorted(kept, key=lambda p: p.start), options_by_place


def _drop_echoes(accepted: list[Placed]) -> list[Placed]:
    """A word on the count is not spoken when the next spoken call is the same word: "Back" on
    a landing followed by "Back" ahead made the dancer step back twice (rule 3)."""
    calls = sorted((p for p in accepted if p.kind == "call"), key=lambda p: p.start)
    echo = {
        id(a)
        for a, b in zip(calls, calls[1:], strict=False)
        if a.mode == "chant" and a.text.lower() == b.text.lower()
    }
    return [p for p in accepted if id(p) not in echo]


def _drop_stray_counts(accepted: list[Placed]) -> list[Placed]:
    """A count word is kept only if the next one is kept too: a lone "SEVEN" means nothing.
    The last word ("EIGHT") may stand alone only when the first step has no call."""
    tags = {p.tag for p in accepted}
    drop: set[str] = set()
    for p in accepted:
        if not p.tag.startswith("count:"):
            continue
        rep, j = p.tag[6:].split("/")
        j = int(j)
        if j < 0:
            continue
        last = len(COUNT_IN) - 1
        chain = all(f"count:{rep}/{i}" in tags for i in range(j, last + 1))
        if (
            j < last
            and not chain
            or j == last
            and f"count:{rep}/{last - 1}" not in tags
            and f"step:{rep}/0" in tags
        ):
            drop.add(p.tag)
    return [p for p in accepted if p.tag not in drop]


def resample(x: np.ndarray, sr_in: int, sr_out: int) -> np.ndarray:
    if sr_in == sr_out:
        return x
    n_out = int(round(len(x) * sr_out / sr_in))
    return np.interp(np.arange(n_out) * sr_in / sr_out, np.arange(len(x)), x).astype(np.float32)


def duck_envelope(active: np.ndarray, sr: int, control_rate: int = 1000) -> np.ndarray:
    """Music gain per sample: DUCK_DB while ``active``, with attack and release smoothing."""
    step = max(1, sr // control_rate)
    target = np.where(active[::step], 10 ** (DUCK_DB / 20), 1.0)
    a = np.exp(-1.0 / (ATTACK * control_rate))
    r = np.exp(-1.0 / (RELEASE * control_rate))
    env = np.empty_like(target)
    level = 1.0
    for i, g in enumerate(target):
        coeff = a if g < level else r
        level = coeff * level + (1 - coeff) * g
        env[i] = level
    return np.repeat(env, step)[: len(active)].astype(np.float32)


# Step tick (SPEC section 10, rule 8): a short, quiet, low click that marks "now" on every step
# landing of the played role and on the count-in counts. app/plan.js and app/engine.js mirror it.
TICK_FREQ = 420.0  # Hz
TICK_DECAY = 0.012  # s
TICK_LENGTH = 0.06  # s
TICK_LEVEL = 0.22  # peak, linear: well under the voice
PAN = 0.7  # rule 9: towards the stepping foot, not hard left or right


def tick_wave(sr: int) -> np.ndarray:
    n = np.arange(int(TICK_LENGTH * sr))
    return (
        TICK_LEVEL * np.sin(2 * np.pi * TICK_FREQ * n / sr) * np.exp(-n / (TICK_DECAY * sr))
    ).astype(np.float32)


def pan_of_foot(description: str) -> float:
    """-PAN for a left-foot step ("LF fwd"), +PAN for the right, 0 otherwise."""
    if description.startswith("LF"):
        return -PAN
    if description.startswith("RF"):
        return PAN
    return 0.0


def stereo_gains(pan: float) -> tuple[float, float]:
    """Equal-power gains as a Web Audio StereoPannerNode applies them to a mono source; an
    unpanned clip plays at full level on both sides."""
    if pan == 0:
        return 1.0, 1.0
    x = (pan + 1) / 2
    return float(np.cos(x * np.pi / 2)), float(np.sin(x * np.pi / 2))


def ticks(timeline: dict, level: str | dict, role: str = "leader") -> list[tuple[float, float]]:
    """(time, pan) of every tick: each step landing of ``role`` and each count-in count, for
    figures at L0-L2 (off at L3). Padding steps follow the figure before them; a count-in
    follows the first figure of its repetition."""
    levels = level if isinstance(level, dict) else {}
    default = "L1" if isinstance(level, dict) else level

    def on(figure: str | None) -> bool:
        lv = levels.get(figure, default) if figure else default
        return lv != "L3"

    events = timeline["events"]
    first_figure: dict[int, str | None] = {}
    for e in events:
        if e["type"] == "step" and e.get("figure"):
            first_figure.setdefault(e.get("rep", 0), e["figure"])
    out: list[tuple[float, float]] = []
    current = None
    for e in events:
        if e["type"] == "step":
            if e.get("figure"):
                current = e["figure"]
            if on(current) and "time" in e:
                out.append((e["time"], pan_of_foot(e.get(role) or "")))
        elif e["type"] == "count" and on(first_figure.get(e.get("rep", 0))):
            out.append((e["at"], 0.0))
    return sorted(out)


def render(
    timeline: dict,
    music_path: Path,
    voice_root: Path,
    persona: str,
    level: str,
    seed: int = 0,
    role: str = "leader",
    tick: bool = True,
    pan: bool = True,
    layer: str = "steps",
) -> tuple[np.ndarray, int, list[Placed]]:
    music, sr = sf.read(str(music_path), dtype="float32", always_2d=True)
    if music.shape[1] == 1:
        music = np.repeat(music, 2, axis=1)
    voice = np.zeros((len(music), 2), dtype=np.float32)
    clicks = np.zeros((len(music), 2), dtype=np.float32)

    def add(target: np.ndarray, audio: np.ndarray, at: float, side: float) -> None:
        start = int(round(at * sr))
        if start < 0 or start >= len(target):
            return
        end = min(len(target), start + len(audio))
        gl, gr = stereo_gains(side if pan else 0.0)
        target[start:end, 0] += gl * audio[: end - start]
        target[start:end, 1] += gr * audio[: end - start]

    placed = plan(timeline, persona, level, seed, role, layer)
    for p in placed:
        audio, clip_sr = sf.read(str(voice_root / p.file), dtype="float32")
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        add(
            voice,
            resample(audio, clip_sr, sr),
            p.start,
            p.pan,
        )
    if tick:
        wave = tick_wave(sr)
        for at, side in ticks(timeline, level, role):
            add(clicks, wave, at, side)
    # the voice ducks the music; the tick sits under both and ducks nothing
    gain = duck_envelope(np.abs(voice).max(axis=1) > 1e-4, sr)
    mixed = music * gain[:, None] + voice + clicks
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.99:
        mixed *= 0.99 / peak
    return mixed, sr, placed
