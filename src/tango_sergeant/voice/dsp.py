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
    pad_ms: float = 10.0  # silence kept at each end after trimming

    def to_dict(self) -> dict:
        return {
            "speed": self.speed,
            "drive": self.drive,
            "compress": self.compress,
            "peak_db": self.peak_db,
            "pad_ms": self.pad_ms,
        }


def trim_silence(
    x: np.ndarray, sr: int, threshold_db: float = -40.0, pad_ms: float = 10.0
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
    """Feed-forward compressor with a fast attack (2 ms) and short release (60 ms)."""
    if ratio <= 1.0 or len(x) == 0:
        return x
    peak = float(np.max(np.abs(x))) or 1.0
    y = x / peak
    attack = np.exp(-1.0 / (0.002 * sr))
    release = np.exp(-1.0 / (0.060 * sr))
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


def process(x: np.ndarray, sr: int, prosody: Prosody) -> np.ndarray:
    """Trim, compress, overdrive and level a raw TTS clip."""
    y = trim_silence(x, sr, pad_ms=prosody.pad_ms)
    y = compress(y, sr, prosody.compress)
    y = overdrive(normalise(y, -1.0), prosody.drive)
    return normalise(y, prosody.peak_db)
