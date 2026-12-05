"""Signal processing for voice clips: trimming and the per-cue-type prosody chain.

Step calls are shouted: compressed, slightly overdriven and loud. Explanations
stay clean and quieter. Every clip is trimmed so its stored duration is the
audible duration, which is what call timing is computed from.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Prosody:
    speed: float = 1.0  # TTS speaking rate
    drive: float = 0.0  # tanh overdrive amount; 0 = clean
    compress: float = 1.0  # compression ratio above the threshold; 1 = none
    peak_db: float = -3.0  # final peak level in dBFS
    pad_ms: float = 15.0  # room kept at each end after trimming (quiet tails are kept anyway)

    def to_dict(self) -> dict:
        return {
            "speed": self.speed,
            "drive": self.drive,
            "compress": self.compress,
            "peak_db": self.peak_db,
            "pad_ms": self.pad_ms,
        }


def trim_silence(
    x: np.ndarray, sr: int, threshold_db: float = -45.0, pad_ms: float = 30.0
) -> np.ndarray:
    """Cut leading and trailing audio quieter than ``threshold_db`` below the peak."""
    x = np.asarray(x, dtype=np.float32)
    if len(x) == 0 or not np.any(x):
        return x[:0]
    hop = max(1, int(sr * 0.005))
    n = len(x) // hop
    if n == 0:
        return x
    rms = np.sqrt((x[: n * hop].reshape(n, hop).astype(np.float64) ** 2).mean(axis=1))
    loud = np.flatnonzero(rms > np.max(rms) * 10 ** (threshold_db / 20))
    pad = int(sr * pad_ms / 1000)
    start = max(0, loud[0] * hop - pad)
    end = min(len(x), (loud[-1] + 1) * hop + pad)
    return x[start:end]


def compress(x: np.ndarray, sr: int, ratio: float, threshold_db: float = -18.0) -> np.ndarray:
    """Feed-forward compressor, 6 ms attack and 80 ms release (gentle enough not to distort)."""
    if ratio <= 1.0 or len(x) == 0:
        return x
    peak = float(np.max(np.abs(x))) or 1.0
    y = x / peak
    attack = np.exp(-1.0 / (0.006 * sr))
    release = np.exp(-1.0 / (0.080 * sr))
    env = np.empty_like(y)
    level = 0.0
    for i, v in enumerate(np.abs(y)):
        coeff = attack if v > level else release
        level = coeff * level + (1 - coeff) * v
        env[i] = level
    env_db = 20 * np.log10(np.maximum(env, 1e-6))
    over = np.maximum(0.0, env_db - threshold_db)
    gain_db = -over * (1 - 1 / ratio)
    return (y * 10 ** (gain_db / 20)).astype(np.float32)


def overdrive(x: np.ndarray, amount: float) -> np.ndarray:
    if amount <= 0 or len(x) == 0:
        return x
    k = 1.0 + amount
    return (np.tanh(k * x) / np.tanh(k)).astype(np.float32)


def normalise(x: np.ndarray, peak_db: float) -> np.ndarray:
    peak = float(np.max(np.abs(x))) if len(x) else 0.0
    if peak == 0:
        return x
    return (x * (10 ** (peak_db / 20) / peak)).astype(np.float32)


def fade(x: np.ndarray, sr: int, ms: float = 6.0) -> np.ndarray:
    """Short linear fade-in and fade-out so cut edges never click."""
    n = min(len(x) // 2, int(sr * ms / 1000))
    if n == 0:
        return x
    y = x.copy()
    ramp = np.linspace(0.0, 1.0, n, dtype=np.float32)
    y[:n] *= ramp
    y[-n:] *= ramp[::-1]
    return y


def colour(x: np.ndarray, sr: int, prosody: Prosody) -> np.ndarray:
    """Compress, overdrive and level (no trimming)."""
    y = compress(x, sr, prosody.compress)
    y = overdrive(normalise(y, -1.0), prosody.drive)
    return normalise(y, prosody.peak_db)


def process(x: np.ndarray, sr: int, prosody: Prosody) -> np.ndarray:
    """Trim, compress, overdrive, level and fade a raw TTS clip."""
    return fade(colour(trim_silence(x, sr, pad_ms=prosody.pad_ms), sr, prosody), sr)


MIN_WORD = 0.25  # seconds: a cut part shorter than this has lost part of its word


def split_words(
    x: np.ndarray, sr: int, weights: list[float], pad_ms: float = 30.0, min_gap_ms: float = 30.0
) -> list[np.ndarray] | None:
    """Cut one utterance into ``len(weights)`` parts at its longest pauses.

    ``weights`` are the expected relative lengths (e.g. character counts); a cut whose parts
    disagree with them by more than 2.5x is rejected (None), and the caller falls back to
    synthesising the parts one by one.
    """
    n = len(weights)
    if n == 1:
        return [fade(trim_silence(x, sr, pad_ms=pad_ms), sr)]
    hop = max(1, int(sr * 0.005))
    frames = len(x) // hop
    if frames < n:
        return None
    rms = np.sqrt((x[: frames * hop].reshape(frames, hop).astype(np.float64) ** 2).mean(axis=1))
    quiet = rms < rms.max() * 10 ** (-35 / 20)
    loud = np.flatnonzero(~quiet)
    if len(loud) == 0:
        return None
    gaps: list[tuple[int, int, int]] = []  # (length, start, end) of internal pauses, in frames
    i = loud[0]
    while i < loud[-1]:
        if quiet[i]:
            j = i
            while j < loud[-1] and quiet[j]:
                j += 1
            if (j - i) * hop >= sr * min_gap_ms / 1000:
                gaps.append((j - i, i, j))
            i = j
        else:
            i += 1
    if len(gaps) < n - 1:
        return None
    chosen = sorted(sorted(gaps, reverse=True)[: n - 1], key=lambda g: g[1])
    cuts = [0] + [((a + b) // 2) * hop for _, a, b in chosen] + [len(x)]
    parts = [
        fade(trim_silence(x[a:b], sr, pad_ms=pad_ms), sr)
        for a, b in zip(cuts, cuts[1:], strict=False)
    ]
    lengths = np.array([len(p) for p in parts], dtype=float)
    if np.any(lengths < MIN_WORD * sr):
        return None  # a clipped fragment, not a word
    expected = np.array(weights, dtype=float) / np.sum(weights) * lengths.sum()
    ratio = lengths / expected
    if ratio.max() > 2.5 or ratio.min() < 1 / 2.5:
        return None
    return parts
