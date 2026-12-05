"""The track registry: ``choreo/tracks.yaml``.

Every recording the app can drill to is listed here, sorted slow to fast, with
its measured tempo, grid quality and review status. The registry is committed;
the audio it points to (in ``out/``) is not.

Status flow: ``pending`` (grid built, not yet checked by ear) -> ``approved``
(owner confirmed the check file) or ``rejected``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Literal

import yaml

from .paths import choreo_dir

Status = Literal["pending", "approved", "rejected"]
STATUSES: tuple[str, ...] = ("pending", "approved", "rejected")

HEADER = (
    "# Tracks the app can drill to, slow to fast. Managed by `tango track ...`;\n"
    "# edit `notes` freely. Audio lives in out/<id>/ and is never committed.\n"
)


@dataclass
class Track:
    id: str
    title: str
    duration: float | None = None
    tempo: float | None = None  # counts per minute
    status: Status = "pending"
    verdict: str = ""  # good | check | avoid, from the grid quality report
    warnings: list[str] = field(default_factory=list)
    notes: str = ""


def registry_path() -> Path:
    return choreo_dir() / "tracks.yaml"


def load(path: Path | None = None) -> list[Track]:
    path = path or registry_path()
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return [Track(**entry) for entry in data.get("tracks", [])]


def save(tracks: list[Track], path: Path | None = None) -> None:
    path = path or registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(tracks, key=lambda t: (t.tempo is None, t.tempo or 0.0, t.title))
    body = yaml.safe_dump(
        {"tracks": [asdict(t) for t in ordered]},
        allow_unicode=True,
        sort_keys=False,
        width=100,
    )
    path.write_text(HEADER + body, encoding="utf-8", newline="\n")


def upsert(track: Track, path: Path | None = None) -> Track:
    """Add a track or update its measurements, keeping status and notes of an existing entry."""
    tracks = load(path)
    for existing in tracks:
        if existing.id == track.id:
            existing.title = track.title or existing.title
            existing.duration = track.duration
            existing.tempo = track.tempo
            existing.verdict = track.verdict
            existing.warnings = track.warnings
            save(tracks, path)
            return existing
    tracks.append(track)
    save(tracks, path)
    return track


def set_status(track_id: str, status: Status, path: Path | None = None) -> Track:
    if status not in STATUSES:
        raise ValueError(f"unknown status: {status!r}")
    tracks = load(path)
    for track in tracks:
        if track.id == track_id:
            track.status = status
            save(tracks, path)
            return track
    raise KeyError(f"track {track_id} is not in the registry")
