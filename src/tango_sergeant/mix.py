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

from .compile import GAP

DUCK_DB = -8.0
ATTACK = 0.020
RELEASE = 0.250
# What to say matters more than counting: the count-in only fills room an announcement leaves.
# A call that repeats the previous one (IN after IN) tells nothing new: it gives way to
# announcements.
PRIORITY = {
    "preview": 7,
    "call": 6,
    "chant": 5,
    "announce": 4,
    "repeat": 3,
    "count": 2,
    "line": 1,
}


@dataclass(frozen=True)
class Placed:
    start: float
    duration: float
    priority: int
    kind: str
    text: str
    file: str
    latest: float | None = None  # lines may slide later, up to this start time
    fallbacks: tuple[Placed, ...] = ()  # shorter alternatives, tried in order if this one fails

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
) -> list[Placed]:
    """Choose and time every clip for one persona and role; lower priorities give way.

    ``level`` is one level for every figure, or a mapping figure id -> level
    (missing figures are L1). L0 figures are drilled like L1 (SPEC section 7).
    Padding steps follow the level of the figure before them. Each step position
    of a figure gets one wording for the whole drill: the first variant that fits
    every one of its occurrences. Calls in "ahead" mode end at ``call_end``;
    "chant" calls start on the count. Announcements may slide later, up to
    ``until``. The app (``app/plan.js``) implements the same rules; a test keeps
    them in step.
    """
    if persona not in timeline["personas"]:
        raise ValueError(f"persona {persona!r} is not in this timeline: {timeline['personas']}")
    if role not in ("leader", "follower"):
        raise ValueError("role must be leader or follower")
    levels = level if isinstance(level, dict) else {}
    default = "L1" if isinstance(level, dict) else level
    if default not in LEVELS or any(v not in LEVELS for v in levels.values()):
        raise ValueError("levels must be L0, L1, L2 or L3")

    def level_of(figure: str | None) -> str:
        lv = levels.get(figure, default) if figure else default
        return "L1" if lv == "L0" else lv

    clips = timeline["clips"][persona]

    def clip(kind: str, text: str):
        return clips.get(f"{kind}|{text}")

    # One wording per step position: the first variant that fits all of its occurrences.
    steps = [e for e in timeline["events"] if e["type"] == "step"]
    tightest: dict[str, float] = {}
    for e in steps:
        tightest[e["key"]] = min(tightest.get(e["key"], 1e9), e["call_slot"])
    wording: dict[str, str | None] = {}
    for e in steps:
        if e["key"] not in wording:
            wording[e["key"]] = next(
                (
                    k
                    for k in e["calls"][role]
                    if k in clips and clips[k]["duration"] <= tightest[e["key"]]
                ),
                None,
            )

    wanted: list[Placed] = []
    lines_used: set[str] = set()
    current = level_of(None)
    previous_text = None
    for e in timeline["events"]:
        t = e["type"]
        if t == "step":
            if e.get("figure"):
                current = level_of(e["figure"])
            key = wording.get(e["key"])
            if current != "L1" or key is None:
                previous_text = None
                continue
            c = clips[key]
            chant = e["mode"] == "chant"
            start = e["call_start"] if chant else e["call_end"] - c["duration"]
            text = key.split("|", 1)[1]
            # A call ahead (what to do next) outranks a word on the count (confirmation), and
            # both outrank a call that only repeats the previous one.
            prio = PRIORITY["repeat" if text == previous_text else "chant" if chant else "call"]
            previous_text = text
            wanted.append(Placed(start, c["duration"], prio, "call", text, c["file"]))
        elif t == "count":
            keys = e.get("variants") or [f"count|{e['text']}"]
            fits = [
                clips[k] for k in keys if k in clips and clips[k]["duration"] <= e.get("slot", 1e9)
            ]
            c = fits[0] if fits else clip("count", e["text"])
            if c:
                wanted.append(
                    Placed(e["at"], c["duration"], PRIORITY["count"], "count", e["text"], c["file"])
                )
        elif t == "announce":
            a = e[level_of(e.get("figure"))]
            prio = PRIORITY["preview" if a.get("preview") else "announce"]
            options = a.get(role) or [a["text"]]
            if isinstance(options, str):
                options = [options]
            if "at" not in a:  # L3: ends just before the figure
                c = clip("announce", options[0])
                if c:
                    wanted.append(
                        Placed(
                            a["end"] - c["duration"],
                            c["duration"],
                            prio,
                            "announce",
                            options[0],
                            c["file"],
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
                        prio if text == options[0] else PRIORITY["announce"],
                        "announce",
                        text,
                        c["file"],
                        latest=latest,
                    )
                )
            if candidates:
                wanted.append(replace(candidates[0], fallbacks=tuple(candidates[1:])))
        elif t in ("line", "free"):
            room = e["until"] - e["from"] if t == "line" else 4.0
            bank = timeline.get("lines", {}).get(persona, {}).get(e.get("category", ""))
            if bank is None:  # older timelines: any line clip
                bank = [k.split("|", 1)[1] for k in clips if k.startswith("line|")]
            options = [
                (text, clips[f"line|{text}"])
                for text in bank
                if f"line|{text}" in clips and clips[f"line|{text}"]["duration"] <= room
            ]
            fresh = [o for o in options if o[0] not in lines_used] or options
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

    def clear(start: float, duration: float) -> bool:
        return all(
            start + duration + GAP / 2 <= q.start or q.end + GAP / 2 <= start for q in accepted
        )

    accepted: list[Placed] = []
    for first in sorted(wanted, key=lambda p: (-p.priority, p.start)):
        for p in (first, *first.fallbacks):
            starts = [p.start]
            if p.latest is not None:
                starts += sorted(
                    q.end + GAP / 2 for q in accepted if p.start < q.end + GAP / 2 <= p.latest
                )
            s = next((s for s in starts if clear(s, p.duration)), None)
            if s is not None:
                accepted.append(replace(p, start=s, fallbacks=()))
                break
    return sorted(accepted, key=lambda p: p.start)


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


def render(
    timeline: dict,
    music_path: Path,
    voice_root: Path,
    persona: str,
    level: str,
    seed: int = 0,
    role: str = "leader",
) -> tuple[np.ndarray, int, list[Placed]]:
    music, sr = sf.read(str(music_path), dtype="float32", always_2d=True)
    voice = np.zeros(len(music), dtype=np.float32)
    placed = plan(timeline, persona, level, seed, role)
    for p in placed:
        audio, clip_sr = sf.read(str(voice_root / p.file), dtype="float32")
        if audio.ndim == 2:
            audio = audio.mean(axis=1)
        audio = resample(audio, clip_sr, sr)
        start = int(round(p.start * sr))
        if start < 0 or start >= len(voice):
            continue
        end = min(len(voice), start + len(audio))
        voice[start:end] += audio[: end - start]
    gain = duck_envelope(np.abs(voice) > 1e-4, sr)
    mixed = music * gain[:, None] + voice[:, None]
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.99:
        mixed *= 0.99 / peak
    return mixed, sr, placed
