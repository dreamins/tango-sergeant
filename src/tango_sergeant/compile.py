"""Compile a drill: sequence + count grid + voice clips -> ``timeline.json`` (SPEC section 10).

Structure of a drill on the track:

    [count-in] rep 1 [rest phrase: between-rep line, count-in] rep 2 ...

Every repetition starts on a phrase start, is padded to a phrase boundary,
and lies entirely outside free spans (it is moved past a span rather than
interrupted). Count-ins never fall in a free span either.

Cues are compiled for every familiarity level (SPEC section 7); the app picks
per figure at run time:

* L1: announced one phrase ahead, then a call on every step (the figure's
  L1 script line if it fits, else the step's short cue).
* L2: the figure's name, said starting 4 counts before the figure.
* L3: the name, ending just before the figure starts.

Calls end ``lead`` seconds before their count; count-in words start on their
count. For each persona the app plays the first call variant that fits its
slot; a persona that cannot fit some call or count word at this tempo is left
out, with the reason in ``warnings`` (half time gives more room).

Playback priorities for the app when events share time: step calls >
count-in > announcements > between-rep and free-span lines (a line is only
played if it fits between the higher-priority clips around it).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .choreo import ExpandedStep, Library, expand_sequence, pad_to_phrase
from .choreo.sheet import describe
from .grid import PHRASE_LEN, Grid
from .voice.personas import Persona

COUNT_IN = ["FIVE", "SIX", "SEVEN", "EIGHT"]
DEFAULT_LEAD = 0.15  # seconds between the end of a call and its count
GAP = 0.05  # minimum silence between consecutive clips
COUNT_GAP = 0.02  # count-in words are single words: they may sit closer together
DEFAULT_LINES = {
    "between_reps": ["Again."],
    "free": ["Free. Walk to the music."],
}


class CompileError(Exception):
    pass


@dataclass
class ClipInfo:
    file: str
    duration: float


@dataclass
class Voices:
    """Clip lookup per persona: (kind, text) -> clip. Filled by a renderer."""

    personas: dict[str, Persona]
    clips: dict[str, dict[tuple[str, str], ClipInfo]] = field(default_factory=dict)

    def duration(self, persona: str, kind: str, text: str) -> float:
        return self.clips[persona][(kind, text)].duration

    def key_duration(self, persona: str, key: str) -> float:
        kind, text = key.split("|", 1)
        return self.duration(persona, kind, text)


# Each spoken call or count exists in a relaxed and a fast version; the app plays the first
# variant that fits its slot, so the voice is only hurried where the music forces it.
CALL_KINDS = ("call_relaxed", "call")
COUNT_KINDS = ("count_relaxed", "count")


def needed_texts(steps: list[ExpandedStep], lib: Library, persona: Persona) -> set[tuple[str, str]]:
    texts = {(kind, t) for t in COUNT_IN for kind in COUNT_KINDS}
    for s in steps:
        texts |= {(kind, s.step.cue.short) for kind in CALL_KINDS}
        if s.figure:
            fig = lib.figures[s.figure]
            if fig.calls.l1:
                texts |= {(kind, fig.calls.l1[s.step_in_figure]) for kind in CALL_KINDS}
            name = fig.calls.l2 or fig.name.upper()
            texts |= {("announce", name), ("announce", f"NEXT: {name}")}
    for category in ("between_reps", "free"):
        for line in persona.lines.get(category) or DEFAULT_LINES[category]:
            texts.add(("line", line))
    return texts


def needed_groups(steps: list[ExpandedStep], lib: Library) -> list[tuple[str, list[str]]]:
    """Texts spoken as one sentence and cut into clips: the count-in, each figure's cues and
    each figure's L1 script. Clips cut from one sentence keep one intonation."""
    groups: list[tuple[str, list[str]]] = [(kind, list(COUNT_IN)) for kind in COUNT_KINDS]
    seen: set[str] = set()
    for s in steps:
        if not s.figure or s.figure in seen:
            continue
        seen.add(s.figure)
        fig = lib.figures[s.figure]
        for kind in CALL_KINDS:
            groups.append((kind, [st.cue.short for st in fig.steps]))
            if fig.calls.l1:
                groups.append((kind, list(fig.calls.l1)))
    return groups


def collect_clips(store, persona: Persona, steps: list[ExpandedStep], lib: Library):
    """Render (or reuse) every clip a drill needs; returns ({(kind, text): ClipInfo}, rendered)."""
    found: dict[tuple[str, str], ClipInfo] = {}
    fresh = 0
    for kind, texts in needed_groups(steps, lib):
        clips, new = store.get_group(texts, persona, kind)
        fresh += new
        for text, clip in zip(texts, clips, strict=True):
            found.setdefault((kind, text), ClipInfo(clip.file, clip.duration))
    for kind, text in sorted(needed_texts(steps, lib, persona)):
        if (kind, text) not in found:
            clip, new = store.get(text, persona, kind)
            fresh += new
            found[(kind, text)] = ClipInfo(clip.file, clip.duration)
    return found, fresh


def _placements(grid: Grid, length: int, reps: int, half: bool) -> tuple[list[int], list[int]]:
    """Where each repetition starts.

    ``usable`` lists the count indices steps may land on (every other count in
    half time); a *position* is an index into ``usable``. Each repetition
    starts on a phrase start, needs the ``len(COUNT_IN)`` positions before it
    for the count-in, and is followed by one rest phrase (between-rep line and
    the next count-in). Nothing may fall in a free span. Returns (start
    positions, usable).
    """
    counts = np.array(grid.beats)
    step_every = 2 if half else 1
    # In half time keep the counts in step with the phrase starts (which may fall on odd counts).
    first_phrase = int(np.argmin(np.abs(counts - grid.phrases[0]))) if grid.phrases else 0
    usable = list(range(first_phrase % step_every, len(counts), step_every))
    pos_of = {c: k for k, c in enumerate(usable)}
    phrase_positions = [
        pos_of[i] for i in (int(np.argmin(np.abs(counts - p))) for p in grid.phrases) if i in pos_of
    ]

    def is_free(pos: int) -> bool:
        t = counts[usable[pos]]
        return any(a <= t < b for a, b in grid.free)

    starts: list[int] = []
    earliest = len(COUNT_IN)
    for _ in range(reps):
        for k in phrase_positions:
            if k < earliest or k + length > len(usable):
                continue
            if any(is_free(q) for q in range(k - len(COUNT_IN), k + length)):
                continue
            starts.append(k)
            earliest = k + length + PHRASE_LEN
            break
        else:
            break
    return starts, usable


def _when(event: dict) -> float:
    for key in ("time", "at", "from"):
        if key in event:
            return event[key]
    return event["L3"]["end"]


def compile_drill(
    grid: Grid,
    lib: Library,
    sequence_id: str,
    voices: Voices,
    reps: int = 4,
    half: bool = False,
    lead: float = DEFAULT_LEAD,
    track: dict | None = None,
) -> dict:
    if sequence_id not in lib.sequences:
        raise CompileError(f"unknown sequence {sequence_id!r}")
    steps = pad_to_phrase(expand_sequence(lib.sequences[sequence_id], lib.figures))
    length = steps[-1].end
    starts, usable = _placements(grid, length, reps, half)
    if not starts:
        raise CompileError(
            f"{sequence_id} ({length} counts) does not fit anywhere on this track "
            "outside free spans"
        )
    counts = np.array(grid.beats)

    def time(pos: int) -> float:
        return float(counts[usable[pos]])

    events: list[dict] = []
    warnings: list[str] = []
    for r, k in enumerate(starts):
        # count-in on the 4 usable counts before the phrase; each word starts on its count
        for j, word in enumerate(COUNT_IN):
            pos = k - len(COUNT_IN) + j
            events.append(
                {
                    "type": "count",
                    "rep": r,
                    "text": word,
                    "at": round(time(pos), 4),
                    "slot": round(time(pos + 1) - time(pos) - COUNT_GAP, 4),
                    "variants": [f"{kind}|{word}" for kind in COUNT_KINDS],
                }
            )
        if r > 0:
            prev_end = starts[r - 1] + length
            events.append(
                {
                    "type": "line",
                    "rep": r,
                    "category": "between_reps",
                    "from": round(time(prev_end), 4),
                    "until": round(time(k - len(COUNT_IN)) - GAP, 4),
                }
            )
        seen_figures: set[tuple[str, int]] = set()
        prev_t = time(k - 1)  # the last count-in word; the first call may replace it
        for s in steps:
            pos = k + s.start
            t = time(pos)
            slot = round(t - prev_t - GAP, 4)  # from the previous call's end to this one's
            prev_t = t
            step_event = {
                "type": "step",
                "rep": r,
                "index": s.index,
                "count": int(usable[pos]),
                "time": round(t, 4),
                "counts": s.counts,
                "figure": s.figure,
                "padding": s.padding,
                "verified": s.verified,
                "leader": describe(s.step.leader),
                "follower": describe(s.step.follower),
                "text": s.step.cue.long or s.step.cue.short,
                "cue": s.step.cue.short,
                "call_end": round(t - lead, 4),
                "call_slot": slot,
                "calls": _call_variants(s, lib),
            }
            events.append(step_event)
            # Announce each figure once per run of repetitions (SPEC section 7). The first figure
            # of a repetition is announced in the 4 counts before it, where the count-in would
            # be: the owner feels 5-6-7-8 and needs to hear what comes, not the numbers.
            if (
                s.figure
                and s.step_in_figure == 0
                and s.rep == 0
                and (s.figure, s.index) not in seen_figures
            ):
                seen_figures.add((s.figure, s.index))
                fig = lib.figures[s.figure]
                name = fig.calls.l2 or fig.name.upper()
                events.append(
                    {
                        "type": "announce",
                        "rep": r,
                        "figure": s.figure,
                        "L1": {
                            "text": f"NEXT: {name}",
                            "at": round(time(max(k - len(COUNT_IN), pos - PHRASE_LEN)), 4),
                        },
                        "L2": {"text": name, "at": round(time(max(k - len(COUNT_IN), pos - 4)), 4)},
                        "L3": {"text": name, "end": round(t - lead, 4)},
                    }
                )
    for a, b in grid.free:
        events.append({"type": "free", "from": a, "until": b, "category": "free"})

    usable_personas = _check_fit(events, voices, warnings)
    if not usable_personas:
        raise CompileError("no persona can keep up at this tempo:\n" + "\n".join(warnings))
    if len(starts) < reps:
        warnings.append(f"only {len(starts)} of {reps} repetitions fit on this track")

    events.sort(key=_when)
    return {
        "version": 1,
        "track": track or {},
        "drill": {
            "sequence": sequence_id,
            "reps": len(starts),
            "counts_per_rep": length,
            "half_time": half,
            "lead": lead,
        },
        "grid": {
            "beats": grid.beats,
            "phrases": grid.phrases,
            "free": grid.free,
            "tempo": grid.tempo,
        },
        "personas": usable_personas,
        "clips": {
            p: {
                f"{kind}|{text}": {"file": c.file, "duration": c.duration}
                for (kind, text), c in voices.clips[p].items()
            }
            for p in usable_personas
        },
        "lines": {
            p: {
                category: list(voices.personas[p].lines.get(category) or DEFAULT_LINES[category])
                for category in DEFAULT_LINES
            }
            for p in usable_personas
        },
        "events": events,
        "warnings": warnings,
    }


def _call_variants(s: ExpandedStep, lib: Library) -> list[str]:
    """L1 call clip keys in order of preference: relaxed before fast, script before short cue.

    The fast short cue is always last: it is the last resort for a tight slot.
    """
    texts: list[str] = []
    if s.figure and not s.padding:
        fig = lib.figures[s.figure]
        if fig.calls.l1:
            texts.append(fig.calls.l1[s.step_in_figure])
    if s.step.cue.short not in texts:
        texts.append(s.step.cue.short)
    return [f"{kind}|{text}" for kind in CALL_KINDS for text in texts]


MAX_SILENT = 1 / 3  # a persona that would leave more of the steps uncalled is left out


def _check_fit(events: list[dict], voices: Voices, warnings: list[str]) -> list[str]:
    """Personas that can call most steps at a natural pace.

    A step whose call fits no variant stays silent (its footwork is still on screen): the
    voice is never hurried past natural pace. A persona that would leave more than a third of
    the steps silent is left out. Count-in words that do not fit are simply not said.
    """
    ok: list[str] = []
    for pid in voices.personas:
        steps = [e for e in events if e["type"] == "step" and not e["padding"]]
        silent = [
            e
            for e in steps
            if not any(voices.key_duration(pid, v) <= e["call_slot"] for v in e["calls"])
        ]
        if steps and len(silent) > MAX_SILENT * len(steps):
            warnings.append(
                f"persona {pid} left out: {len(silent)} of {len(steps)} step calls do not fit "
                f"at this tempo (try --half)"
            )
            continue
        if silent:
            e = silent[0]
            shortest = min(voices.key_duration(pid, v) for v in e["calls"])
            warnings.append(
                f"{pid}: {len(silent)} of {len(steps)} steps stay silent, e.g. {e['cue']!r} at "
                f"{e['time']:.2f} s needs {shortest:.2f} s, slot is {e['call_slot']:.2f} s"
            )
        ok.append(pid)
    return ok


def write_timeline(timeline: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(timeline, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
