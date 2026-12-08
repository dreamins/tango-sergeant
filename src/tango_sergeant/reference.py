"""Study a dance lesson video: timestamped contact sheets of the whole couple or of the feet.

The video comes from ``tango ref fetch`` (out/ref/<id>/video.mp4). The count grid comes from the
same pipeline as a track (``tango fetch <id>`` then ``tango beats <id>``), so a sheet can be read
against the counts.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from .fetch import VIDEO, _require
from .paths import is_video_id, out_dir

FONT = "C\\\\:/Windows/Fonts/arial.ttf"  # drawtext needs a font file where fontconfig is missing


def ref_dir(video_id: str) -> Path:
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    return out_dir() / "ref" / video_id


def _font() -> str:
    return f"fontfile={FONT}:" if Path("C:/Windows/Fonts/arial.ttf").exists() else ""


def contact_sheet(
    video_id: str,
    start: float,
    duration: float,
    fps: float,
    feet: bool = False,
    columns: int = 4,
    rows: int = 3,
    name: str | None = None,
) -> list[Path]:
    """Frames from ``start`` for ``duration`` seconds at ``fps``, each stamped with its time in
    the video, tiled ``columns`` x ``rows`` a sheet. ``feet`` keeps the lower half of the frame
    at full resolution; otherwise the frame is scaled to 480 px wide."""
    folder = ref_dir(video_id)
    video = folder / VIDEO
    if not video.exists():
        raise RuntimeError(f"no video for {video_id}: run `tango ref fetch {video_id}` first")
    stem = name or f"{'feet' if feet else 'full'}_{start:g}s"
    return video_sheet(video, folder / "sheets", stem, start, duration, fps, feet, columns, rows)


def video_sheet(
    video: Path,
    sheets: Path,
    stem: str,
    start: float,
    duration: float,
    fps: float,
    feet: bool = False,
    columns: int = 4,
    rows: int = 3,
) -> list[Path]:
    """Contact sheets of any video into ``sheets``/<stem>_NN.png (see ``contact_sheet``)."""
    _require("ffmpeg")
    sheets.mkdir(parents=True, exist_ok=True)
    for old in sheets.glob(f"{stem}_*.png"):
        old.unlink()
    view = "crop=iw*0.6:ih*0.5:iw*0.15:ih*0.5" if feet else "scale=480:-1"
    stamp = f"drawtext={_font()}text='%{{pts\\:hms}}':x=5:y=5:fontcolor=yellow:fontsize=16"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-ss",  # before the input: the frames start there, and setpts puts the time back
            f"{start}",
            "-t",
            f"{duration}",
            "-i",
            str(video),
            "-vf",
            f"fps={fps},{view},setpts=PTS+{start}/TB,{stamp},tile={columns}x{rows}",
            # The sheets keep their times in the video: written as they are, not padded with
            # copies back to zero.
            "-fps_mode",
            "passthrough",
            str(sheets / f"{stem}_%02d.png"),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(sheets.glob(f"{stem}_*.png"))
