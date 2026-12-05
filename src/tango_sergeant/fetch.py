"""Find and download track audio with yt-dlp."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .paths import is_video_id


@dataclass(frozen=True)
class Candidate:
    id: str
    title: str
    duration: float | None
    channel: str | None


def _require(tool: str) -> str:
    path = shutil.which(tool)
    if path is None:
        raise RuntimeError(f"{tool} not found on PATH")
    return path


def search(query: str, limit: int = 5) -> list[Candidate]:
    """Top search results for a query, without downloading anything."""
    result = subprocess.run(
        [_require("yt-dlp"), "--flat-playlist", "-J", f"ytsearch{limit}:{query}"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    entries = json.loads(result.stdout).get("entries", [])
    return [
        Candidate(e["id"], e.get("title", ""), e.get("duration"), e.get("channel")) for e in entries
    ]


def download(video_id: str, directory: Path) -> dict:
    """Download a video's audio as ``source.wav`` and write ``meta.json``."""
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    _require("ffmpeg")
    directory.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            _require("yt-dlp"),
            "--no-playlist",
            "--no-progress",
            "--print-json",
            "-x",
            "--audio-format",
            "wav",
            "-o",
            str(directory / "source.%(ext)s"),
            f"https://www.youtube.com/watch?v={video_id}",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    info = json.loads(result.stdout.strip().splitlines()[-1])
    meta = {
        "id": info["id"],
        "title": info.get("title", ""),
        "duration": info.get("duration"),
        "embeddable": info.get("playable_in_embed"),
    }
    (directory / "meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return meta


def candidate_rows(candidates: list[Candidate]) -> list[dict]:
    return [asdict(c) for c in candidates]
