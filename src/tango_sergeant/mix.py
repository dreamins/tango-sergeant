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
PRIORITY = {"call": 4, "count": 3, "announce": 2, "line": 1}


@dataclass(frozen=True)
class Placed:
    start: float
    duration: float
    priority: int
    kind: str
    text: str
    file: str
    latest: float | None = None  # lines may slide later, up to this start time

    @property
    def end(self) -> float:
        return self.start + self.duration


def plan(timeline: dict, persona: str, level: str, seed: int = 0) -> list[Placed]:
    """Choose and time every clip for one persona and level; lower priorities give way.

    The app (``app/plan.js``) implements the same rules; a test keeps them in step.
    """
    if persona not in timeline["personas"]:
        raise ValueError(f"persona {persona!r} is not in this timeline: {timeline['personas']}")
    if level not in ("L1", "L2", "L3"):
        raise ValueError("level must be L1, L2 or L3")
    clips = timeline["clips"][persona]

    def clip(kind: str, text: str):
        return clips.get(f"{kind}|{text}")

    wanted: list[Placed] = []
    lines_used: set[str] = set()
    for e in timeline["events"]:
        t = e["type"]
        if t == "step" and level == "L1":
            for variant in e["calls"]:
                c = clip("call", variant)
                if c and c["duration"] <= e["call_slot"]:
                    wanted.append(
                        Placed(
                            e["call_end"] - c["duration"],
                            c["duration"],
                            PRIORITY["call"],
                            "call",
                            variant,
                            c["file"],
                        )
                    )
                    break
        elif t == "count":
            c = clip("count", e["text"])
            if c:
                wanted.append(
                    Placed(e["at"], c["duration"], PRIORITY["count"], "count", e["text"], c["file"])
                )
        elif t == "announce":
            a = e[level]
            c = clip("announce", a["text"])
            if c:
                start = a["at"] if "at" in a else a["end"] - c["duration"]
                wanted.append(
                    Placed(
                        start, c["duration"], PRIORITY["announce"], "announce", a["text"], c["file"]
                    )
                )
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
    for p in sorted(wanted, key=lambda p: (-p.priority, p.start)):
        starts = [p.start]
        if p.latest is not None:
            starts += sorted(
                q.end + GAP / 2 for q in accepted if p.start < q.end + GAP / 2 <= p.latest
            )
        for s in starts:
            if clear(s, p.duration):
                accepted.append(replace(p, start=s))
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
    timeline: dict, music_path: Path, voice_root: Path, persona: str, level: str, seed: int = 0
) -> tuple[np.ndarray, int, list[Placed]]:
    music, sr = sf.read(str(music_path), dtype="float32", always_2d=True)
    voice = np.zeros(len(music), dtype=np.float32)
    placed = plan(timeline, persona, level, seed)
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
