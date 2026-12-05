"""Beat analysis for one track: run the tracker, apply corrections, write beats.json."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import audio
from .grid import Activations, Grid, Mode, build_grid, sigmoid

FPS = 50  # beat_this frame rate
SOURCE = "source.wav"
RAW = "raw_beats.json"
ACTIVATIONS = "activations.npz"
OVERRIDES = "overrides.json"
BEATS = "beats.json"


def track_beats(signal: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray, Activations]:
    """Run the neural beat tracker. Imported lazily: it pulls in PyTorch.

    Returns the tracker's own beat and downbeat picks plus its frame-wise
    confidence, which ``build_grid`` fits a continuous grid to.
    """
    try:
        from beat_this.inference import Audio2Frames, Postprocessor
    except ImportError as exc:
        raise RuntimeError(
            "Beat tracking needs the analysis extra: uv sync --extra analysis"
        ) from exc
    frames = Audio2Frames(checkpoint_path="final0", device="cpu")
    beat_logits, downbeat_logits = frames(audio.mono(signal), sr)
    beats, downbeats = Postprocessor(type="minimal", fps=FPS)(beat_logits, downbeat_logits)
    act = Activations(
        beat=sigmoid(_to_numpy(beat_logits)), downbeat=sigmoid(_to_numpy(downbeat_logits)), fps=FPS
    )
    return np.asarray(beats, dtype=float), np.asarray(downbeats, dtype=float), act


def _to_numpy(x) -> np.ndarray:
    if hasattr(x, "detach"):
        x = x.detach().float().cpu().numpy()
    return np.asarray(x, dtype=np.float32)


def _read_json(path: Path, default: dict) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")


def analyse(
    directory: Path,
    mode: Mode | None = None,
    shift: int | None = None,
    add_free: list[tuple[float, float]] | None = None,
    clear_free: bool = False,
    phrase_at: list[float] | None = None,
    clear_phrase_at: bool = False,
) -> Grid:
    """Build the grid for the track in ``directory``.

    ``mode``, ``shift`` and hand-marked free passages are saved as per-track
    overrides when given, and reused on later runs. Tracker output is cached.
    """
    source = directory / SOURCE
    if not source.exists():
        raise FileNotFoundError(f"no audio at {source}; run fetch first")
    signal, sr = audio.load(source)

    raw_path, act_path = directory / RAW, directory / ACTIVATIONS
    if raw_path.exists() and act_path.exists():
        raw = _read_json(raw_path, {})
        beats, downbeats = np.array(raw["beats"]), np.array(raw["downbeats"])
        with np.load(act_path) as cached:
            act = Activations(cached["beat"], cached["downbeat"], float(cached["fps"]))
    else:
        beats, downbeats, act = track_beats(signal, sr)
        _write_json(raw_path, {"beats": beats.tolist(), "downbeats": downbeats.tolist()})
        np.savez_compressed(
            act_path,
            beat=act.beat.astype(np.float32),
            downbeat=act.downbeat.astype(np.float32),
            fps=act.fps,
        )

    overrides = {"mode": "auto", "shift": 0, "free": [], "phrase_at": []}
    overrides.update(_read_json(directory / OVERRIDES, {}))
    if clear_phrase_at:
        overrides["phrase_at"] = []
    if phrase_at:
        overrides["phrase_at"] = sorted(set(overrides["phrase_at"]) | set(phrase_at))
    if mode is not None:
        overrides["mode"] = mode
    if shift is not None:
        overrides["shift"] = shift
    if clear_free:
        overrides["free"] = []
    if add_free:
        overrides["free"] = sorted(overrides["free"] + [list(s) for s in add_free])
    _write_json(directory / OVERRIDES, overrides)

    env_times, env = audio.rms_envelope(signal, sr)
    grid = build_grid(
        beats,
        downbeats,
        env_times,
        env,
        overrides["mode"],
        overrides["shift"],
        act=act,
        manual_free=[tuple(s) for s in overrides["free"]],
        phrase_at=overrides["phrase_at"],
    )
    _write_json(directory / BEATS, grid.to_json())
    return grid


def inspect(directory: Path, start: float, end: float) -> list[dict]:
    """Rows describing every event between ``start`` and ``end`` seconds.

    Each row: time, kind (``count`` from the tracker, ``filled`` added by the
    repair, ``removed`` tracker beat dropped by the repair, ``raw-only`` tracker
    beat not used after octave normalisation), interval to the previous count,
    and flags for downbeats and phrase starts.
    """
    grid = load_grid(directory)
    raw = _read_json(directory / RAW, {"beats": [], "downbeats": []})
    raw_beats = np.array(raw["beats"])
    counts = np.array(grid.beats)
    removed = set(grid.quality.get("removed", []))
    phrases = np.array(grid.phrases)
    downbeats = np.array(grid.downbeats)

    def near(times: np.ndarray, t: float, tol: float = 0.03) -> bool:
        return bool(len(times)) and bool(np.min(np.abs(times - t)) < tol)

    rows: list[dict] = []
    free = grid.free
    for i, t in enumerate(counts):
        if not start <= t <= end:
            continue
        kind = "count" if near(raw_beats, t, 0.06) else "grid-only"
        if any(a <= t < b for a, b in free):
            kind = "free"
        rows.append(
            {
                "time": float(t),
                "kind": kind,
                "interval": float(t - counts[i - 1]) if i else None,
                "downbeat": near(downbeats, t, 0.06),
                "phrase": near(phrases, t, 0.001),
            }
        )
    for t in raw_beats[(raw_beats >= start) & (raw_beats <= end)]:
        if not near(counts, t, 0.06):
            kind = "removed" if round(float(t), 2) in removed else "raw-only"
            rows.append({"time": float(t), "kind": kind, "interval": None})
    return sorted(rows, key=lambda r: r["time"])


def load_grid(directory: Path) -> Grid:
    path = directory / BEATS
    if not path.exists():
        raise FileNotFoundError(f"no grid at {path}; run beats first")
    return Grid(**_read_json(path, {}))
