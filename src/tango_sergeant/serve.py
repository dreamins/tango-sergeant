"""Static server for the app and the built output, plus the build index the app reads.

``/`` serves ``app/``; ``/out/`` serves the output directory. The server binds
to localhost by default; expose it to the phone with ``tailscale serve``
(real HTTPS, which the PWA, wake lock and service worker need).
"""

from __future__ import annotations

import json
import mimetypes
import os
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .paths import out_dir

INDEX = "library.json"
TIMELINE_VERSION = 2
TYPES = {
    ".opus": "audio/ogg",
    ".ogg": "audio/ogg",
    ".mp3": "audio/mpeg",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".glb": "model/gltf-binary",
    ".mp4": "video/mp4",
    ".svg": "image/svg+xml",
}


def app_dir() -> Path:
    """The PWA sources: ``TANGO_APP``, else ``app/`` in the repository."""
    env = os.environ.get("TANGO_APP")
    if env:
        return Path(env)
    return Path(__file__).resolve().parents[2] / "app"


def build_index(out: Path | None = None) -> dict:
    """Every built drill under ``out/<track>/drills/*.json``, slowest track first."""
    out = out or out_dir()
    builds = []
    for path in sorted(out.glob("*/drills/*.json")):
        try:
            tl = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if tl.get("version") != TIMELINE_VERSION or "events" not in tl:
            continue  # stale build from an older compiler: rebuild it
        track_id = path.parent.parent.name
        d = tl["drill"]
        builds.append(
            {
                "id": f"{track_id}/{path.stem}",
                "timeline": f"{track_id}/drills/{path.name}",
                "music": f"{track_id}/{tl['track'].get('music', 'music.opus')}",
                "track": track_id,
                "title": tl["track"].get("title", ""),
                "tempo": round(tl["grid"]["tempo"], 1),
                "sequence": d["sequence"],
                "half_time": d["half_time"],
                "reps": d["reps"],
                "personas": tl["personas"],
            }
        )
    builds.sort(key=lambda b: (b["sequence"], b["tempo"], b["half_time"]))
    return {"version": 1, "voice": "voice/", "builds": builds}


def write_index(out: Path | None = None) -> Path:
    out = out or out_dir()
    out.mkdir(parents=True, exist_ok=True)
    target = out / INDEX
    target.write_text(
        json.dumps(build_index(out), indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return target


class Handler(SimpleHTTPRequestHandler):
    """Serves ``app`` at ``/`` and ``out`` at ``/out/``; never lists directories."""

    def __init__(self, *args, app: Path, out: Path, **kwargs) -> None:
        self.app_root = app
        self.out_root = out
        super().__init__(*args, directory=str(app), **kwargs)

    def translate_path(self, path: str) -> str:
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean == "/out" or clean.startswith("/out/"):
            root, rel = self.out_root, clean[len("/out") :]
        else:
            root, rel = self.app_root, clean
        parts = [p for p in rel.split("/") if p and p not in (".", "..")]
        target = root.joinpath(*parts) if parts else root
        if target.is_dir():
            target = target / "index.html"
        return str(target)

    def list_directory(self, path):  # noqa: ARG002 - signature from the base class
        self.send_error(404)
        return None

    def guess_type(self, path) -> str:
        return (
            TYPES.get(Path(str(path)).suffix.lower())
            or mimetypes.guess_type(str(path))[0]
            or ("application/octet-stream")
        )

    def end_headers(self) -> None:
        # The service worker decides what is cached; the browser revalidates every time.
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)


def make_server(host: str, port: int, app: Path, out: Path) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), partial(Handler, app=app, out=out))
