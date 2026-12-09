"""Find and download track audio with yt-dlp.

yt-dlp is a pinned Python dependency (refresh it with
``uv lock --upgrade-package yt-dlp`` when YouTube changes) and is run as a
module of the current interpreter, never from PATH. YouTube requires a
JavaScript runtime for its player challenge; yt-dlp uses Deno by default,
and Node is passed explicitly when it is the one available.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from .paths import is_video_id

SOURCE = "source.wav"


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


def _yt_dlp(*args: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "yt_dlp", "--no-warnings"]
    if shutil.which("deno") is None and shutil.which("node") is not None:
        command += ["--js-runtimes", "node"]
    return subprocess.run(
        [*command, *args], capture_output=True, text=True, encoding="utf-8", check=True
    )


def search(query: str, limit: int = 5) -> list[Candidate]:
    """Top search results for a query, without downloading anything."""
    result = _yt_dlp("--flat-playlist", "-J", f"ytsearch{limit}:{query}")
    entries = json.loads(result.stdout).get("entries", [])
    return [
        Candidate(e["id"], e.get("title", ""), e.get("duration"), e.get("channel")) for e in entries
    ]


def download(video_id: str, directory: Path) -> dict:
    """Download a video's audio as ``source.wav`` and write ``meta.json``.

    Raises ``RuntimeError`` if no audio was produced: yt-dlp can otherwise
    "succeed" by saving storyboard images when audio formats are unavailable.
    """
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    _require("ffmpeg")
    directory.mkdir(parents=True, exist_ok=True)
    for stale in directory.glob("source.*"):
        stale.unlink()
    result = _yt_dlp(
        "--no-playlist",
        "--no-progress",
        "--print-json",
        "-f",
        "bestaudio",
        "-x",
        "--audio-format",
        "wav",
        "-o",
        str(directory / "source.%(ext)s"),
        f"https://www.youtube.com/watch?v={video_id}",
    )
    target = directory / SOURCE
    if not target.exists() or target.stat().st_size == 0:
        produced = ", ".join(p.name for p in directory.glob("source.*")) or "nothing"
        raise RuntimeError(f"no audio downloaded for {video_id} (got {produced})")
    info = json.loads(result.stdout.strip().splitlines()[-1])
    meta = {
        "id": info["id"],
        "title": info.get("title", ""),
        "duration": info.get("duration"),
        "embeddable": info.get("playable_in_embed"),
    }
    (directory / "meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return meta


VIDEO = "video.mp4"


def download_video(video_id: str, directory: Path, height: int = 480) -> dict:
    """Download a reference video (a dance lesson to study, never a track) as ``video.mp4``,
    at most ``height`` pixels high, and write ``meta.json``."""
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    directory.mkdir(parents=True, exist_ok=True)
    result = _yt_dlp(
        "--no-playlist",
        "--no-progress",
        "--print-json",
        "-f",
        f"best[height<={height}][ext=mp4]/bestvideo[height<={height}][ext=mp4]",
        "-o",
        str(directory / VIDEO),
        "--force-overwrites",
        f"https://www.youtube.com/watch?v={video_id}",
    )
    target = directory / VIDEO
    if not target.exists() or target.stat().st_size == 0:
        raise RuntimeError(f"no video downloaded for {video_id}")
    info = json.loads(result.stdout.strip().splitlines()[-1])
    meta = {
        "id": info["id"],
        "title": info.get("title", ""),
        "channel": info.get("channel"),
        "duration": info.get("duration"),
        "height": info.get("height"),
        "fps": info.get("fps"),
        "bytes": target.stat().st_size,
    }
    (directory / "meta.json").write_text(json.dumps(meta, indent=1) + "\n", encoding="utf-8")
    return meta


def channel_of(video_id: str) -> tuple[str, str]:
    """The channel a video is on: its id and its name."""
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    result = _yt_dlp("-J", "--skip-download", f"https://www.youtube.com/watch?v={video_id}")
    info = json.loads(result.stdout)
    return info["channel_id"], info.get("channel") or ""


def channel_url(channel: str) -> str:
    """A channel's address from its id (``UC...``) or its handle (``@name``)."""
    if re.fullmatch(r"UC[\w-]{22}", channel):
        return f"https://www.youtube.com/channel/{channel}"
    if re.fullmatch(r"@[\w.-]{3,100}", channel):
        return f"https://www.youtube.com/{channel}"
    raise ValueError(f"not a channel id or handle: {channel!r}")


def channel_videos(channel: str) -> list[Candidate]:
    """Every upload of a channel (its videos and its shorts), newest first, without
    downloading anything."""
    base = channel_url(channel)
    found: dict[str, Candidate] = {}
    for tab in ("videos", "shorts"):
        try:
            result = _yt_dlp("--flat-playlist", "-J", f"{base}/{tab}")
        except subprocess.CalledProcessError:
            continue  # a channel without shorts has no such tab
        for e in json.loads(result.stdout).get("entries") or []:
            if e.get("id") and e["id"] not in found:
                found[e["id"]] = Candidate(
                    e["id"], e.get("title", ""), e.get("duration"), e.get("channel")
                )
    return list(found.values())


CAPTION_LANGS = "en,en-orig,en-US,en-GB,es,es-orig,es-ES,es-419"  # spoken, not translated


def download_captions(video_id: str, directory: Path) -> list[Path]:
    """What the teacher says in a reference video, as text: YouTube's captions (the creator's,
    or the automatic speech-to-text where there are none), in English and Spanish, written to
    ``captions.<lang>.txt`` with a timestamp per line. Returns the text files."""
    if not is_video_id(video_id):
        raise ValueError(f"not a valid video id: {video_id!r}")
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("captions.*"):
        old.unlink()
    try:
        _yt_dlp(
            "--no-playlist",
            "--no-progress",
            "--skip-download",
            "--write-subs",
            "--write-auto-subs",
            "--sub-langs",
            CAPTION_LANGS,
            "--sub-format",
            "vtt",
            "-o",
            str(directory / "captions"),
            f"https://www.youtube.com/watch?v={video_id}",
        )
    except subprocess.CalledProcessError:
        # The host often gives the English and then refuses the Spanish: keep what came.
        if not any(directory.glob("captions.en*.vtt")):
            raise
    written = captions_text(directory)
    if not written:
        raise RuntimeError(f"no captions in English or Spanish for {video_id}")
    return written


def captions_text(directory: Path) -> list[Path]:
    """Each ``captions.<lang>.vtt`` in ``directory`` as ``captions.<lang>.txt``."""
    written = []
    for vtt in sorted(directory.glob("captions.*.vtt")):
        lang = vtt.name.split(".")[1]
        text = directory / f"captions.{lang}.txt"
        text.write_text("\n".join(vtt_lines(vtt.read_text(encoding="utf-8"))) + "\n", "utf-8")
        written.append(text)
    return written


def vtt_lines(vtt: str) -> list[str]:
    """A WebVTT file as ``[m:ss] text`` lines: the timing tags taken out, and the lines that
    automatic captions repeat as they roll kept once."""
    out: list[str] = []
    seen: set[str] = set()
    start = None
    for raw in vtt.splitlines():
        line = raw.strip()
        if "-->" in line:
            parts = line.split("-->")[0].strip().split(":")
            start = sum(float(x) * 60**k for k, x in enumerate(reversed(parts)))
            continue
        if not line or start is None or line.isdigit():
            continue
        text = html.unescape(re.sub(r"<[^>]+>", "", line)).strip()
        text = re.sub(r"\s+", " ", text)
        if not text or text in seen:
            continue
        seen.add(text)
        out.append(f"[{int(start) // 60}:{int(start) % 60:02d}] {text}")
    return out
