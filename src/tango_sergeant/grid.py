"""Turn raw beat-tracker output into a count grid with phrases and sections.

Terminology: a *count* is one quick step. A slow step is two counts (one
walking pulse). A phrase is ``PHRASE_LEN`` counts. Beat trackers may lock onto
the walking pulse (half the count tempo) or onto double time; ``normalise``
brings the grid into a single tempo octave.

Everything here is pure numpy so it can be tested without audio or models.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal

import numpy as np

PHRASE_LEN = 8
# One octave, so automatic normalisation has exactly one answer.
COUNT_TEMPO_MIN = 90.0
COUNT_TEMPO_MAX = 180.0

Mode = Literal["auto", "keep", "half", "double"]


@dataclass(frozen=True)
class Grid:
    tempo: float
    beats: list[float]  # one entry per count
    downbeats: list[float]
    phrases: list[float]
    sections: list[float]

    def to_json(self) -> dict:
        return asdict(self)


def tempo_of(times: np.ndarray) -> float:
    """Median tempo in events per minute."""
    if len(times) < 2:
        raise ValueError("need at least two beats to measure tempo")
    return float(60.0 / np.median(np.diff(times)))


def double(times: np.ndarray) -> np.ndarray:
    """Insert a midpoint between every pair of consecutive beats."""
    mids = (times[:-1] + times[1:]) / 2.0
    out = np.empty(len(times) + len(mids))
    out[0::2] = times
    out[1::2] = mids
    return out


def halve(times: np.ndarray, downbeats: np.ndarray) -> np.ndarray:
    """Keep every other beat, preferring the half that contains the downbeats."""
    parity = 0
    if len(downbeats):
        idx = nearest_index(times, downbeats)
        parity = int(np.sum(idx % 2 == 1) > np.sum(idx % 2 == 0))
    return times[parity::2]


def nearest_index(times: np.ndarray, targets: np.ndarray) -> np.ndarray:
    """Index into ``times`` of the entry nearest each target."""
    pos = np.clip(np.searchsorted(times, targets), 1, len(times) - 1)
    left_closer = (targets - times[pos - 1]) <= (times[pos] - targets)
    return pos - left_closer.astype(int)


def normalise(beats: np.ndarray, downbeats: np.ndarray, mode: Mode = "auto") -> np.ndarray:
    """Return count times given raw tracker beats."""
    beats = np.asarray(beats, dtype=float)
    downbeats = np.asarray(downbeats, dtype=float)
    if mode == "keep":
        return beats
    if mode == "double":
        return double(beats)
    if mode == "half":
        return halve(beats, downbeats)
    if mode != "auto":
        raise ValueError(f"unknown mode: {mode!r}")
    counts = beats
    while tempo_of(counts) < COUNT_TEMPO_MIN:
        counts = double(counts)
    while tempo_of(counts) >= COUNT_TEMPO_MAX:
        counts = halve(counts, downbeats)
    return counts


def music_start(env_times: np.ndarray, env: np.ndarray, fraction: float = 0.25) -> float:
    """First time the energy envelope exceeds a fraction of its median level."""
    voiced = env[env > 0]
    if len(voiced) == 0:
        return 0.0
    loud = np.flatnonzero(env > fraction * np.median(voiced))
    return float(env_times[loud[0]])


def phrase_starts(
    counts: np.ndarray, downbeats: np.ndarray, start_time: float, shift: int = 0
) -> np.ndarray:
    """Times of every phrase start.

    The first phrase is anchored on the first downbeat at or after
    ``start_time`` (or the first count, if the tracker gave no downbeats).
    ``shift`` moves the anchor by whole counts to correct it by ear.
    """
    tol = 0.05
    first = int(np.searchsorted(counts, start_time - tol))
    first = min(first, len(counts) - 1)
    later = downbeats[downbeats >= start_time - tol]
    anchor = int(nearest_index(counts, later[:1])[0]) if len(later) else first
    start = first + (anchor + shift - first) % PHRASE_LEN
    return counts[start::PHRASE_LEN]


def section_starts(
    phrases: np.ndarray, env_times: np.ndarray, env: np.ndarray, z: float = 1.0
) -> np.ndarray:
    """Phrase starts where the energy level changes markedly.

    A simple novelty measure: mean energy per phrase, flagged where the jump
    from the previous phrase is more than ``z`` standard deviations above the
    mean jump. The first phrase always starts a section.
    """
    if len(phrases) == 0:
        return phrases
    if len(phrases) < 3 or len(env) == 0:
        return phrases[:1]
    edges = np.searchsorted(env_times, np.append(phrases, env_times[-1] + 1.0))
    level = np.array(
        [env[a:b].mean() if b > a else 0.0 for a, b in zip(edges[:-1], edges[1:], strict=True)]
    )
    jump = np.abs(np.diff(level))
    if jump.std() == 0:
        return phrases[:1]
    marked = np.flatnonzero(jump > jump.mean() + z * jump.std()) + 1
    return phrases[np.concatenate(([0], marked))]


def build_grid(
    beats: np.ndarray,
    downbeats: np.ndarray,
    env_times: np.ndarray,
    env: np.ndarray,
    mode: Mode = "auto",
    shift: int = 0,
) -> Grid:
    counts = normalise(beats, downbeats, mode)
    downbeats = np.asarray(downbeats, dtype=float)
    phrases = phrase_starts(counts, downbeats, music_start(env_times, env), shift)
    sections = section_starts(phrases, env_times, env)

    def rounded(a: np.ndarray) -> list[float]:
        return [round(float(t), 4) for t in a]

    return Grid(
        tempo=round(tempo_of(counts), 2),
        beats=rounded(counts),
        downbeats=rounded(downbeats),
        phrases=rounded(phrases),
        sections=rounded(sections),
    )
