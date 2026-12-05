"""Beat analysis for one track: run the tracker, apply corrections, write beats.json."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import audio
from .grid import Grid, Mode, build_grid

SOURCE = "source.wav"
RAW = "raw_beats.json"
OVERRIDES = "overrides.json"
BEATS = "beats.json"


def track_beats(signal: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    """Run the neural beat tracker. Imported lazily: it pulls in PyTorch."""
    try:
        from beat_this.inference import Audio2Beats
    except ImportError as exc:
        raise RuntimeError(
            "Beat tracking needs the analysis extra: uv sync --extra analysis"
        ) from exc
    tracker = Audio2Beats(checkpoint_path="final0", device="cpu", dbn=False)
    beats, downbeats = tracker(audio.mono(signal), sr)
    return np.asarray(beats, dtype=float), np.asarray(downbeats, dtype=float)


def _read_json(path: Path, default: dict) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def analyse(directory: Path, mode: Mode | None = None, shift: int | None = None) -> Grid:
    """Build the grid for the track in ``directory``.

    ``mode`` and ``shift`` are saved as per-track overrides when given, and
    reused on later runs when omitted. Tracker output is cached.
    """
    source = directory / SOURCE
    if not source.exists():
        raise FileNotFoundError(f"no audio at {source}; run fetch first")
    signal, sr = audio.load(source)

    raw_path = directory / RAW
    if raw_path.exists():
        raw = _read_json(raw_path, {})
        beats, downbeats = np.array(raw["beats"]), np.array(raw["downbeats"])
    else:
        beats, downbeats = track_beats(signal, sr)
        _write_json(raw_path, {"beats": beats.tolist(), "downbeats": downbeats.tolist()})

    overrides = _read_json(directory / OVERRIDES, {"mode": "auto", "shift": 0})
    if mode is not None:
        overrides["mode"] = mode
    if shift is not None:
        overrides["shift"] = shift
    _write_json(directory / OVERRIDES, overrides)

    env_times, env = audio.rms_envelope(signal, sr)
    grid = build_grid(beats, downbeats, env_times, env, overrides["mode"], overrides["shift"])
    _write_json(directory / BEATS, grid.to_json())
    return grid


def load_grid(directory: Path) -> Grid:
    path = directory / BEATS
    if not path.exists():
        raise FileNotFoundError(f"no grid at {path}; run beats first")
    return Grid(**_read_json(path, {}))
