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


def tone(sr: int, freqs: tuple[float, float], duration: float, gain: float) -> np.ndarray:
    """A short gliding tone with soft edges, from freqs[0] to freqs[1] Hz."""
    t = np.arange(int(sr * duration)) / sr
    f = np.linspace(freqs[0], freqs[1], len(t))
    phase = 2 * np.pi * np.cumsum(f) / sr
    envelope = np.minimum(1.0, np.minimum(t, duration - t) / 0.02)
    return (gain * np.sin(phase) * envelope).astype(np.float32)


def render_check(
    signal: np.ndarray,
    sr: int,
    counts: list[float],
    phrases: list[float],
    free: list[list[float]] | None = None,
) -> np.ndarray:
    """Music with a low click on every count and a high click on phrase starts.

    Inside free spans there are no clicks; a falling tone marks where a span
    starts and a rising tone where drilling resumes.
    """
    out = signal.astype(np.float32) * 0.6
    phrase_set = {round(t, 4) for t in phrases}
    low = click(sr, 1000.0, 0.03, 0.5)
    high = click(sr, 2200.0, 0.08, 0.9)
    enter = tone(sr, (700.0, 350.0), 0.35, 0.5)
    leave = tone(sr, (350.0, 700.0), 0.35, 0.5)
    spans = free or []

    def add(sound: np.ndarray, t: float) -> None:
        start = int(round(t * sr))
        if start < 0 or start >= len(out):
            return
        end = min(start + len(sound), len(out))
        out[start:end] += sound[: end - start, None]

    for t in counts:
        if any(a <= t < b for a, b in spans):
            continue
        add(high if round(t, 4) in phrase_set else low, t)
    for a, b in spans:
        add(enter, a)
        add(leave, max(0.0, b - len(leave) / sr - 0.05))
    return np.clip(out, -1.0, 1.0)
