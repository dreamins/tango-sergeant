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
MAX_FREE = 0.3  # largest fraction of a track that may be free spans
MIN_DRILL_PHRASES = 2  # free spans closer than this many phrases are merged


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
    free: list[list[float]] = field(default_factory=list)  # [start, resume) spans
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


@dataclass(frozen=True)
class Activations:
    """Frame-wise tracker confidence (probabilities, 0..1) for beats and downbeats."""

    beat: np.ndarray
    downbeat: np.ndarray
    fps: float


def sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.asarray(x, dtype=float)))


def fit_counts(
    beat: np.ndarray,
    fps: float,
    period: float,
    tightness: float = 50.0,
    spread: tuple[float, float] = (0.8, 1.25),
) -> np.ndarray:
    """Best single chain of counts through a beat-confidence curve.

    Dynamic programming in the style of Ellis (2007): each frame's score is its
    confidence plus the best predecessor score one interval back, minus a
    penalty ``tightness * log(interval / period)**2``. One continuous chain
    near ``period`` seconds per count means ambiguous passages keep the phase
    and tempo of their surroundings instead of jumping by half a count.
    Returns count times in seconds, refined between frames by parabolic
    interpolation of the confidence peak.
    """
    beat = np.asarray(beat, dtype=float)
    n = len(beat)
    p = period * fps
    taus = np.arange(int(np.floor(spread[0] * p)), int(np.ceil(spread[1] * p)) + 1)
    penalty = tightness * np.log(taus / p) ** 2
    score = beat.copy()
    back = np.full(n, -1)
    for t in range(int(taus[0]), n):
        prev = t - taus
        ok = prev >= 0
        cand = score[prev[ok]] - penalty[ok]
        j = int(np.argmax(cand))
        score[t] += cand[j]
        back[t] = prev[ok][j]
    tail = max(1, int(np.ceil(p)))
    t = n - tail + int(np.argmax(score[n - tail :]))
    path = []
    while t >= 0:
        path.append(t)
        t = back[t]
    frames = np.array(path[::-1], dtype=float)
    return (frames + _peak_offset(beat, frames.astype(int))) / fps


def _peak_offset(curve: np.ndarray, idx: np.ndarray) -> np.ndarray:
    """Sub-frame offset of each peak by fitting a parabola through its neighbours."""
    offset = np.zeros(len(idx))
    inner = (idx > 0) & (idx < len(curve) - 1)
    a, b, c = curve[idx[inner] - 1], curve[idx[inner]], curve[idx[inner] + 1]
    denom = a - 2 * b + c
    with np.errstate(divide="ignore", invalid="ignore"):
        o = np.where(denom < 0, 0.5 * (a - c) / denom, 0.0)
    offset[inner] = np.clip(o, -0.5, 0.5)
    return offset


def bar_downbeats(counts: np.ndarray, downbeat: np.ndarray, fps: float) -> np.ndarray:
    """One downbeat per bar: the count, among each group of ``BAR_LEN``, with most downbeat
    confidence. Feeds the same voting and phase-change logic as tracker downbeats."""
    frames = np.clip(np.round(counts * fps).astype(int), 0, len(downbeat) - 1)
    conf = np.asarray(downbeat, dtype=float)[frames]
    picks = []
    for start in range(0, len(counts) - BAR_LEN + 1, BAR_LEN):
        picks.append(start + int(np.argmax(conf[start : start + BAR_LEN])))
    return counts[np.array(picks, dtype=int)] if picks else np.array([])


def departures(
    counts: np.ndarray, raw_beats: np.ndarray, tol: float = 0.08, min_len: int = 3
) -> list[tuple[float, float]]:
    """Stretches where at least ``min_len`` consecutive counts have no tracker beat nearby."""
    if len(raw_beats) == 0 or len(counts) == 0:
        return []
    far = np.min(np.abs(counts[:, None] - raw_beats[None, :]), axis=1) > tol
    spans, start = [], None
    for i, f in enumerate(np.append(far, False)):
        if f and start is None:
            start = i
        elif not f and start is not None:
            if i - start >= min_len:
                spans.append((float(counts[start]), float(counts[i - 1])))
            start = None
    return spans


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
    act: Activations | None = None,
    manual_free: list[tuple[float, float]] | tuple = (),
    phrase_at: list[float] | tuple = (),
) -> Grid:
    """Count grid from tracker output.

    With frame activations (preferred) the grid is one continuous chain fitted
    by ``fit_counts`` at the period implied by the tracker's beats and ``mode``,
    and bars come from downbeat confidence. Without them, the tracker's beats
    are normalised and locally repaired.

    Passages where the grid leaves the tracker's own beats (the music flows
    off a steady count), plus any ``manual_free`` passages, become free spans
    of whole phrases in which the drill pauses.
    """
    beats = np.asarray(beats, dtype=float)
    downbeats = np.asarray(downbeats, dtype=float)
    normalised = normalise(beats, downbeats, mode)
    gone: list[tuple[float, float]] = []
    if act is not None:
        period = 60.0 / tempo_of(normalised)
        counts = fit_counts(act.beat, act.fps, period)
        lo, hi = beats[0] - 0.25 * period, beats[-1] + 0.25 * period
        counts = counts[(counts >= lo) & (counts <= hi)]
        fix = Repair(counts, [], [])
        downbeats = bar_downbeats(counts, act.downbeat, act.fps)
        gone = departures(counts, beats)
    else:
        fix = repair(normalised) if mode != "keep" else Repair(normalised, [], [])
        counts = fix.counts
    passages = merge_passages(gone + [tuple(p) for p in manual_free])
    phrases, agreement, changes = segmented_phrases(
        counts, downbeats, passages, music_start(env_times, env), shift, phrase_at
    )
    sections = section_starts(phrases, env_times, env)
    count_period = float(np.median(np.diff(counts)))
    free = free_spans(
        passages,
        phrases,
        float(counts[-1]),
        min_gap=MIN_DRILL_PHRASES * PHRASE_LEN * count_period,
        begin=float(counts[0]),
    )

    def rounded(a) -> list[float]:
        return [round(float(t), 4) for t in a]

    return Grid(
        tempo=round(tempo_of(counts), 2),
        beats=rounded(counts),
        downbeats=rounded(downbeats),
        phrases=rounded(phrases),
        sections=rounded(sections),
        free=[[round(a, 4), round(b, 4)] for a, b in free],
        quality=assess(counts, downbeats, fix, free, agreement, changes),
    )


def merge_passages(passages: list[tuple[float, float]]) -> list[tuple[float, float]]:
    merged: list[tuple[float, float]] = []
    for a, b in sorted(passages):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], b))
        else:
            merged.append((float(a), float(b)))
    return merged


def segmented_phrases(
    counts: np.ndarray,
    downbeats: np.ndarray,
    passages: list[tuple[float, float]],
    start_time: float,
    shift: int = 0,
    anchors: list[float] | tuple = (),
) -> tuple[np.ndarray, float, list[float]]:
    """Phrase starts with an independent bar phase in each segment between passages.

    After a passage that flows off the count the orchestra may come back in on
    a different count, so each segment votes on its own bar phase. An anchor
    (a time the owner heard a phrase start) inside a segment overrides the
    vote and ``shift`` for that segment. Returns the phrase starts, the
    fraction of downbeats agreeing with their segment's phase, and the times
    where the phase switches within a segment.
    """
    bounds = [start_time] + [b for _, b in passages]
    ends = [a for a, _ in passages] + [float(counts[-1]) + 1.0]
    phrases: list[np.ndarray] = []
    agree = total = 0
    changes: list[float] = []
    for lo, hi in zip(bounds, ends, strict=True):
        seg = counts[(counts >= lo - 0.05) & (counts < hi)]
        if len(seg) == 0:
            continue
        seg_db = downbeats[(downbeats >= lo - 0.05) & (downbeats < hi)]
        mine = [t for t in anchors if seg[0] - 0.25 <= t < hi]
        if mine:
            k = int(nearest_index(seg, np.array(mine[:1]))[0])
            phrases.append(seg[k % PHRASE_LEN :: PHRASE_LEN])
        else:
            phrases.append(phrase_starts(seg, seg_db, lo, shift))
        if len(seg_db):
            phase, frac = bar_phase(seg, seg_db)
            agree += round(frac * len(seg_db))
            total += len(seg_db)
            changes += phase_changes(seg, seg_db)
    joined = np.concatenate(phrases) if phrases else np.array([])
    return joined, (agree / total if total else 0.0), changes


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


def free_spans(
    passages: list[tuple[float, float]],
    phrases: np.ndarray,
    end: float,
    min_gap: float = 0.0,
    begin: float | None = None,
) -> list[tuple[float, float]]:
    """Widen passages that leave the steady count to whole phrases, and merge them.

    A span starts at the phrase start at or before the passage and ends at the
    first phrase start after it (where drilling resumes), or at ``end``. Spans
    closer than ``min_gap`` seconds are merged: drilling a stretch too short
    for a sequence is pointless, and such stretches are rarely steady anyway.
    The same applies at the edges: a span that leaves less than ``min_gap``
    after ``begin`` or before ``end`` is extended to the edge.
    """
    spans: list[tuple[float, float]] = []
    for a, b in sorted(passages):
        before = phrases[phrases <= a]
        after = phrases[phrases > b]
        start = (
            float(before[-1]) if len(before) else float(min(a, phrases[0] if len(phrases) else a))
        )
        stop = float(after[0]) if len(after) else float(end)
        if spans and start - spans[-1][1] < max(min_gap, 1e-9):
            spans[-1] = (spans[-1][0], max(spans[-1][1], stop))
        else:
            spans.append((start, stop))
    if spans and begin is not None and spans[0][0] - begin < min_gap:
        spans[0] = (float(begin), spans[0][1])
    if spans and end - spans[-1][1] < min_gap:
        spans[-1] = (spans[-1][0], float(end))
    return spans


def in_spans(times: np.ndarray, spans: list[tuple[float, float]]) -> np.ndarray:
    """Boolean mask of times inside any [start, end) span."""
    times = np.asarray(times, dtype=float)
    mask = np.zeros(len(times), dtype=bool)
    for a, b in spans:
        mask |= (times >= a) & (times < b)
    return mask


def verdict(steadiness: float, agreement: float, free_fraction: float, has_bars: bool) -> str:
    """Whether a recording suits drilling to a steady count.

    ``avoid``: unsteady outside free spans, bars mostly ambiguous, or more than
    ``MAX_FREE`` of the track is free. ``check``: usable; listen to the free
    spans and flagged passages. ``good``: steady throughout.
    """
    if steadiness > MAX_STEADINESS or free_fraction > MAX_FREE or (has_bars and agreement < 0.5):
        return "avoid"
    if free_fraction > 0 or not has_bars or agreement < MIN_BAR_AGREEMENT:
        return "check"
    return "good"


def assess(
    counts: np.ndarray,
    downbeats: np.ndarray,
    fix: Repair,
    free: list[tuple[float, float]] | None = None,
    agreement: float | None = None,
    changes: list[float] | None = None,
) -> dict:
    """Numbers and warnings that say how far to trust a grid, and where to listen.

    ``agreement`` and ``changes`` default to whole-track values; pass the
    per-segment ones from ``segmented_phrases`` when free spans split the track.
    """
    free = free or []
    held = in_spans(counts, free)
    steady = ~(held[:-1] | held[1:])  # intervals with neither end in a free span
    ioi = np.diff(counts)[steady] if len(counts) > 1 else np.array([])
    steadiness = float(ioi.std() / ioi.mean()) if len(ioi) else 0.0
    total = float(counts[-1] - counts[0]) if len(counts) > 1 else 0.0
    free_fraction = sum(b - a for a, b in free) / total if total else 0.0
    if agreement is None:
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
    if changes is None:
        changes = phase_changes(counts, downbeats)
    if changes:
        warnings.append(
            "bar phase switches near "
            + ", ".join(f"{t:.1f} s" for t in changes)
            + ": a count may be missing or extra there; listen around those times"
        )
    for start, end in free:
        warnings.append(
            f"free span {start:.1f}-{end:.1f} s (music leaves the steady count; the drill "
            "pauses): check it covers the flowing passage"
        )
    for start, end, n in fix.filled:
        if n >= 4:
            warnings.append(
                f"{n} counts filled in {start:.1f}-{end:.1f} s (tracker followed the walking "
                "pulse): listen there"
            )
    return {
        "verdict": verdict(steadiness, agreement, free_fraction, bool(len(downbeats))),
        "steadiness": round(steadiness, 4),
        "bar_agreement": round(agreement, 3),
        "free_fraction": round(free_fraction, 3),
        "phase_changes": changes,
        "filled": [[round(a, 2), round(b, 2), n] for a, b, n in fix.filled],
        "removed": [round(t, 2) for t in fix.removed],
        "warnings": warnings,
    }
