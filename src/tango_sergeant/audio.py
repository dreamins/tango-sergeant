"""Small audio helpers: loading, energy envelope, click rendering."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import soundfile as sf


def load(path: Path) -> tuple[np.ndarray, int]:
    """Load audio as float32, shape (frames, channels)."""
    signal, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return signal, sr


def mono(signal: np.ndarray) -> np.ndarray:
    return signal.mean(axis=1) if signal.ndim == 2 else signal


def rms_envelope(signal: np.ndarray, sr: int, hop: float = 0.05) -> tuple[np.ndarray, np.ndarray]:
    """RMS energy in consecutive windows of ``hop`` seconds: (times, values)."""
    x = mono(signal)
    size = max(1, int(sr * hop))
    n = len(x) // size
    frames = x[: n * size].reshape(n, size)
    env = np.sqrt((frames.astype(np.float64) ** 2).mean(axis=1))
    return np.arange(n) * (size / sr), env


def click(sr: int, freq: float, duration: float, gain: float) -> np.ndarray:
    t = np.arange(int(sr * duration)) / sr
    return (gain * np.sin(2 * np.pi * freq * t) * np.exp(-t / (duration / 4))).astype(np.float32)


def render_check(
    signal: np.ndarray, sr: int, counts: list[float], phrases: list[float]
) -> np.ndarray:
    """Music with a low click on every count and a high click on phrase starts."""
    out = signal.astype(np.float32) * 0.6
    phrase_set = {round(t, 4) for t in phrases}
    low = click(sr, 1000.0, 0.03, 0.5)
    high = click(sr, 2200.0, 0.08, 0.9)
    for t in counts:
        sound = high if round(t, 4) in phrase_set else low
        start = int(round(t * sr))
        end = min(start + len(sound), len(out))
        if start < 0 or start >= len(out):
            continue
        out[start:end] += sound[: end - start, None]
    return np.clip(out, -1.0, 1.0)
