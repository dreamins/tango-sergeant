"""Where track data lives. All paths are relative or come from the environment."""

from __future__ import annotations

import os
import re
from pathlib import Path

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


def is_video_id(value: str) -> bool:
    return bool(_VIDEO_ID.match(value))


def choreo_dir() -> Path:
    return Path(os.environ.get("TANGO_CHOREO", "choreo"))


def out_dir() -> Path:
    return Path(os.environ.get("TANGO_OUT", "out"))


def track_dir(track_id: str) -> Path:
    if not is_video_id(track_id):
        raise ValueError(f"not a valid track id: {track_id!r}")
    return out_dir() / track_id
