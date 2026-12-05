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


def needed_texts(steps: list[ExpandedStep], lib: Library, persona: Persona) -> set[tuple[str, str]]:
    texts = {("count", t) for t in COUNT_IN}
    for s in steps:
        texts.add(("call", s.step.cue.short))
        if s.figure:
            fig = lib.figures[s.figure]
            if fig.calls.l1:
                texts.add(("call", fig.calls.l1[s.step_in_figure]))
            name = fig.calls.l2 or fig.name.upper()
            texts |= {("announce", name), ("announce", f"NEXT: {name}")}
    for category in ("between_reps", "free"):
        for line in persona.lines.get(category) or DEFAULT_LINES[category]:
            texts.add(("line", line))
    return texts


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
                "call_end": round(t - lead, 4),
                "call_slot": slot,
                "calls": _call_variants(s, lib),
            }
            events.append(step_event)
            if s.figure and s.step_in_figure == 0 and (s.figure, s.rep) not in seen_figures:
                seen_figures.add((s.figure, s.rep))
                fig = lib.figures[s.figure]
                name = fig.calls.l2 or fig.name.upper()
                events.append(
                    {
                        "type": "announce",
                        "rep": r,
                        "figure": s.figure,
                        "L1": {
                            "text": f"NEXT: {name}",
                            "at": round(time(max(0, pos - PHRASE_LEN)), 4),
                        },
                        "L2": {"text": name, "at": round(time(max(0, pos - 4)), 4)},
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
    """L1 call candidates, longest first; the short cue is always last."""
    variants: list[str] = []
    if s.figure and not s.padding:
        fig = lib.figures[s.figure]
        if fig.calls.l1:
            variants.append(fig.calls.l1[s.step_in_figure])
    if s.step.cue.short not in variants:
        variants.append(s.step.cue.short)
    return variants


def _check_fit(events: list[dict], voices: Voices, warnings: list[str]) -> list[str]:
    """Personas for which every step has a call variant that fits its slot."""
    ok: list[str] = []
    for pid in voices.personas:
        problems: list[str] = []
        for e in events:
            if e["type"] == "count" and voices.duration(pid, "count", e["text"]) > e["slot"]:
                problems.append(
                    f"{pid}: count-in {e['text']!r} needs "
                    f"{voices.duration(pid, 'count', e['text']):.2f} s, slot is {e['slot']:.2f} s"
                )
            if e["type"] != "step" or e["padding"]:
                continue
            if not any(voices.duration(pid, "call", v) <= e["call_slot"] for v in e["calls"]):
                shortest = min(voices.duration(pid, "call", v) for v in e["calls"])
                problems.append(
                    f"{pid}: call {e['calls'][-1]!r} at {e['time']:.2f} s needs {shortest:.2f} s, "
                    f"slot is {e['call_slot']:.2f} s"
                )
        if problems:
            warnings.append(
                f"persona {pid} left out ({len(problems)} calls too long), e.g. {problems[0]}"
            )
        else:
            ok.append(pid)
    return ok


def write_timeline(timeline: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(timeline, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
