"""Turn raw beat-tracker output into a count grid with phrases and sections.

Terminology: a *count* is one quick step. A slow step is two counts (one
walking pulse). A phrase is ``PHRASE_LEN`` counts. Beat trackers may lock onto
the walking pulse (half the count tempo) or onto double time; ``normalise``
brings the grid into a single tempo octave.

Everything here is pure numpy so it can be tested without audio or models.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

import numpy as np

PHRASE_LEN = 8
BAR_LEN = 4  # counts per bar as beat trackers report downbeats in tango
# One octave, so automatic normalisation has exactly one answer.
COUNT_TEMPO_MIN = 90.0
COUNT_TEMPO_MAX = 180.0

Mode = Literal["auto", "keep", "half", "double"]

# Quality thresholds that trigger a warning.
MAX_STEADINESS = 0.08  # coefficient of variation of count intervals
MIN_BAR_AGREEMENT = 0.7  # fraction of downbeats in the majority bar phase


@dataclass(frozen=True)
class Repair:
    """What ``repair`` changed: where counts were added and which beats were dropped."""

    counts: np.ndarray
    filled: list[tuple[float, float, int]]  # (from, to, counts added)
    removed: list[float]


@dataclass(frozen=True)
class Grid:
    tempo: float
    beats: list[float]  # one entry per count
    downbeats: list[float]
    phrases: list[float]
    sections: list[float]
    quality: dict = field(default_factory=dict)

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


def _local_period(times: np.ndarray, window: int = 9) -> np.ndarray:
    """Count period around each interval, robust to locally doubled or tripled intervals.

    Each interval is divided by its whole-number ratio to the global median, so a
    stretch where the tracker followed the walking pulse still measures the count
    period. A rolling median then follows slow tempo drift.
    """
    ioi = np.diff(times)
    ratio = np.maximum(1, np.round(ioi / np.median(ioi)))
    period = ioi / ratio
    half = window // 2
    padded = np.pad(period, half, mode="edge")
    return np.array([np.median(padded[i : i + window]) for i in range(len(period))])


def _misfit(interval: float, period: float) -> float:
    """How far an interval is from a whole number of periods (0 = exact)."""
    r = interval / period
    return abs(r - max(1.0, round(r)))


def regularise(counts: np.ndarray, short: float = 0.6) -> np.ndarray:
    """Repaired count times; see ``repair``."""
    return repair(counts, short).counts


def repair(counts: np.ndarray, short: float = 0.6) -> Repair:
    """Repair local tracker errors in a count grid already in the right tempo octave.

    * Spurious beats (interval under ``short`` periods) are removed, keeping
      whichever neighbour leaves the merged interval closest to whole periods.
    * Intervals spanning two or more periods (the tracker briefly following
      the walking pulse, or skipping beats) are filled with evenly spaced counts.
    """
    times = np.asarray(counts, dtype=float)
    removed: list[float] = []
    while len(times) > 3:
        period = _local_period(times)
        ioi = np.diff(times)
        bad = np.flatnonzero(ioi < short * period)
        if len(bad) == 0:
            break
        i = int(bad[0])  # interval between times[i] and times[i + 1]
        p = period[i]
        drop_left = _misfit(times[i + 1] - times[i - 1], p) if i > 0 else np.inf
        drop_right = _misfit(times[i + 2] - times[i], p) if i + 2 < len(times) else np.inf
        drop = i if drop_left <= drop_right else i + 1
        removed.append(float(times[drop]))
        times = np.delete(times, drop)
    if len(times) < 3:
        return Repair(times, [], removed)
    period = _local_period(times)
    out = [times[0]]
    filled: list[tuple[float, float, int]] = []
    for a, b, p in zip(times[:-1], times[1:], period, strict=True):
        k = int(round((b - a) / p))
        if k >= 2:
            out.extend(a + (b - a) * np.arange(1, k) / k)
            if filled and abs(filled[-1][1] - a) < 1e-9:
                start, _, n = filled[-1]
                filled[-1] = (start, float(b), n + k - 1)
            else:
                filled.append((float(a), float(b), k - 1))
        out.append(b)
    return Repair(np.array(out), filled, sorted(removed))


def bar_phase(counts: np.ndarray, downbeats: np.ndarray) -> tuple[int, float]:
    """Majority bar phase (count index mod ``BAR_LEN``) and the fraction of downbeats in it."""
    if len(downbeats) == 0:
        return 0, 0.0
    votes = np.bincount(nearest_index(counts, downbeats) % BAR_LEN, minlength=BAR_LEN)
    return int(np.argmax(votes)), float(votes.max() / votes.sum())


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

    The bar phase (count index modulo ``BAR_LEN``) is the majority vote of all
    tracker downbeats, so a few misplaced downbeats cannot shift it. The first
    phrase starts on the first downbeat in that phase at or after
    ``start_time`` (or on the first count in that phase if none). Without
    downbeats, the first count after ``start_time`` is used. ``shift`` moves
    the result by whole counts to correct it by ear.
    """
    tol = 0.05
    first = min(int(np.searchsorted(counts, start_time - tol)), len(counts) - 1)
    anchor = first
    if len(downbeats):
        idx = nearest_index(counts, downbeats)
        phase, _ = bar_phase(counts, downbeats)
        in_phase = idx[(idx % BAR_LEN == phase) & (idx >= first)]
        anchor = int(in_phase[0]) if len(in_phase) else first + (phase - first) % BAR_LEN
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
    fix = repair(counts) if mode != "keep" else Repair(counts, [], [])
    counts = fix.counts
    downbeats = np.asarray(downbeats, dtype=float)
    phrases = phrase_starts(counts, downbeats, music_start(env_times, env), shift)
    sections = section_starts(phrases, env_times, env)

    def rounded(a) -> list[float]:
        return [round(float(t), 4) for t in a]

    return Grid(
        tempo=round(tempo_of(counts), 2),
        beats=rounded(counts),
        downbeats=rounded(downbeats),
        phrases=rounded(phrases),
        sections=rounded(sections),
        quality=assess(counts, downbeats, fix),
    )


def phase_changes(counts: np.ndarray, downbeats: np.ndarray, window: int = 8) -> list[float]:
    """Times where the local bar phase of the downbeats switches.

    A switch means counts are missing or extra near that time (or the music
    really shifts the bar), so phrase starts after it may be off.
    """
    if len(downbeats) < window:
        return []
    phase = nearest_index(counts, downbeats) % BAR_LEN
    local = [
        int(np.argmax(np.bincount(phase[i : i + window], minlength=BAR_LEN)))
        for i in range(len(phase) - window + 1)
    ]
    changes = []
    current = local[0]
    for i, p in enumerate(local[1:], start=1):
        votes = np.bincount(phase[i : i + window], minlength=BAR_LEN)
        if p != current and votes[p] > window // 2:  # require a clear new majority
            first_new = i + int(np.argmax(phase[i : i + window] == p))
            changes.append(round(float(downbeats[first_new]), 2))
            current = p
    return changes


def assess(counts: np.ndarray, downbeats: np.ndarray, fix: Repair) -> dict:
    """Numbers and warnings that say how far to trust a grid, and where to listen."""
    ioi = np.diff(counts)
    steadiness = float(ioi.std() / ioi.mean()) if len(ioi) else 0.0
    _, agreement = bar_phase(counts, downbeats)
    warnings: list[str] = []
    if steadiness > MAX_STEADINESS:
        warnings.append(
            f"count intervals vary by {steadiness:.0%} (rubato or tracker errors): "
            "check the whole track by ear"
        )
    if len(downbeats) and agreement < MIN_BAR_AGREEMENT:
        warnings.append(
            f"only {agreement:.0%} of downbeats agree on the bar: "
            "phrase starts may be wrong; correct with --shift"
        )
    if not len(downbeats):
        warnings.append("tracker found no downbeats: phrase starts are a guess")
    changes = phase_changes(counts, downbeats)
    if changes:
        warnings.append(
            "bar phase switches near "
            + ", ".join(f"{t:.1f} s" for t in changes)
            + ": a count may be missing or extra there; listen around those times"
        )
    for start, end, n in fix.filled:
        if n >= 4:
            warnings.append(
                f"{n} counts filled in {start:.1f}-{end:.1f} s (tracker followed the walking "
                "pulse): listen there"
            )
    return {
        "steadiness": round(steadiness, 4),
        "bar_agreement": round(agreement, 3),
        "phase_changes": changes,
        "filled": [[round(a, 2), round(b, 2), n] for a, b, n in fix.filled],
        "removed": [round(t, 2) for t in fix.removed],
        "warnings": warnings,
    }
