"""Encode a track's clean music for the app and prove it has no timing offset.

The app schedules every cue and animation frame against ``beats.json``, whose
times refer to ``source.wav``. Lossy encoders add delay (MP3 encoder padding
in particular is not reliably removed by browsers), so the app gets Opus in an
Ogg container, whose pre-skip header decoders apply exactly. Every encode is
decoded again and cross-correlated with the source; a measured offset above
``MAX_OFFSET_MS`` is an error.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import audio

MUSIC = "music.opus"
MAX_OFFSET_MS = 5.0
BITRATE = "128k"


def _ffmpeg() -> str:
    path = shutil.which("ffmpeg")
    if path is None:
        raise RuntimeError("ffmpeg not found on PATH")
    return path


def encode_opus(source: Path, target: Path, bitrate: str = BITRATE) -> None:
    subprocess.run(
        [
            _ffmpeg(),
            "-v",
            "error",
            "-y",
            "-i",
            str(source),
            "-c:a",
            "libopus",
            "-b:a",
            bitrate,
            "-vbr",
            "on",
            str(target),
        ],
        check=True,
        capture_output=True,
    )


def decode(path: Path, sr: int) -> np.ndarray:
    """Decode any audio file to mono float32 at ``sr``."""
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "decoded.wav"
        subprocess.run(
            [
                _ffmpeg(),
                "-v",
                "error",
                "-y",
                "-i",
                str(path),
                "-ac",
                "1",
                "-ar",
                str(sr),
                "-c:a",
                "pcm_f32le",
                str(wav),
            ],
            check=True,
            capture_output=True,
        )
        signal, _ = audio.load(wav)
    return audio.mono(signal)


def offset_ms(
    reference: np.ndarray,
    candidate: np.ndarray,
    sr: int,
    max_ms: float = 100.0,
    seconds: float = 30.0,
) -> float:
    """Delay of ``candidate`` relative to ``reference`` in milliseconds (positive = late).

    Cross-correlation over the first ``seconds`` of audio, searching lags up to
    ``max_ms``, with parabolic refinement to sub-sample precision.
    """
    n = int(min(len(reference), len(candidate), seconds * sr))
    a = reference[:n].astype(np.float64)
    b = candidate[:n].astype(np.float64)
    size = 1 << int(np.ceil(np.log2(2 * n)))
    corr = np.fft.irfft(np.fft.rfft(b, size) * np.conj(np.fft.rfft(a, size)), size)
    max_lag = int(sr * max_ms / 1000)
    lags = np.concatenate([np.arange(0, max_lag + 1), np.arange(-max_lag, 0)])
    values = np.concatenate([corr[: max_lag + 1], corr[-max_lag:]])
    i = int(np.argmax(values))
    lag = float(lags[i])
    if 0 < i < len(values) - 1 and lags[i - 1] == lags[i] - 1 and lags[i + 1] == lags[i] + 1:
        y0, y1, y2 = values[i - 1], values[i], values[i + 1]
        denom = y0 - 2 * y1 + y2
        if denom < 0:
            lag += 0.5 * (y0 - y2) / denom
    return 1000.0 * lag / sr


def encode_music(directory: Path, source_name: str = "source.wav") -> float:
    """Write ``music.opus`` for a track and return its measured offset in ms.

    Raises ``RuntimeError`` if the offset exceeds ``MAX_OFFSET_MS``.
    """
    source = directory / source_name
    target = directory / MUSIC
    signal, sr = audio.load(source)
    encode_opus(source, target)
    measured = offset_ms(audio.mono(signal), decode(target, sr), sr)
    if abs(measured) > MAX_OFFSET_MS:
        target.unlink(missing_ok=True)
        raise RuntimeError(
            f"encoded music is offset by {measured:.1f} ms (limit {MAX_OFFSET_MS} ms)"
        )
    return measured
