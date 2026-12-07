"""Static server for the app and the built output, plus the build index the app reads.

``/`` serves ``app/``; ``/out/`` serves the output directory. The server binds
to localhost by default. It is the browser preview on the computer: nothing is cached, and
``/stamp`` lets the open page reload itself when anything it shows is rebuilt.
"""

from __future__ import annotations

import hashlib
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


STAMP = "/stamp"  # what the open page polls to know it is out of date
WATCHED = ("*.json", "*/*.json", "*/drills/*.json", "anim/**/*.json", "models/**/*")


def stamp(app: Path, out: Path) -> str:
    """A fingerprint of everything the open app shows: its own files (the three.js copy apart)
    and the built JSON and models. It changes whenever a build, export or bake rewrites one."""
    files = [p for p in app.rglob("*") if "vendor" not in p.relative_to(app).parts]
    files += [p for pattern in WATCHED for p in out.glob(pattern)]
    h = hashlib.sha1()
    for p in sorted(set(files)):
        try:
            st = p.stat()
        except OSError:
            continue
        if p.is_file():
            h.update(f"{p}|{st.st_mtime_ns}|{st.st_size}\n".encode())
    return h.hexdigest()[:16]


class Handler(SimpleHTTPRequestHandler):
    """Serves ``app`` at ``/`` and ``out`` at ``/out/``; never lists directories. With ``pack``,
    ``/pack/`` is the owner's drill pack (pack.py), readable by the pages in ``origins``."""

    def __init__(
        self, *args, app: Path, out: Path, origins=frozenset(), pack: bool = False, **kwargs
    ) -> None:
        self.app_root = app
        self.out_root = out
        self.origins = origins
        self.pack = pack
        super().__init__(*args, directory=str(app), **kwargs)

    def _cors(self) -> None:
        origin = self.headers.get("Origin")
        if origin and origin.rstrip("/") in self.origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            # Chrome asks before a public page reads a private-network address.
            self.send_header("Access-Control-Allow-Private-Network", "true")

    def do_OPTIONS(self) -> None:  # the CORS preflight
        self.send_response(204)
        self._cors()
        self.send_header("Access-Control-Allow-Methods", "GET")
        self.send_header("Access-Control-Allow-Headers", "*")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, status: int, data: dict) -> None:
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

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

    def do_GET(self) -> None:
        route = self.path.split("?", 1)[0]
        if route == STAMP:
            self._json(200, {"stamp": stamp(self.app_root, self.out_root)})
            return
        if self.pack and route.startswith("/pack/"):
            self._pack(route[len("/pack/") :])
            return
        super().do_GET()

    def _pack(self, name: str) -> None:
        """``manifest.json``, or a file by its sha256 (pack.py)."""
        from .apk import ApkError
        from .pack import MANIFEST, served

        try:
            m, blobs = served(self.out_root, self.app_root)
        except ApkError as err:
            self._json(404, {"error": str(err)})
            return
        if name == MANIFEST:
            self._json(200, m)
            return
        source = blobs.get(name)
        if source is None:
            self.send_error(404)
            return
        data = source.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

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
        # Nothing is kept: a reload always shows the files as they are now.
        self.send_header("Cache-Control", "no-store")
        if self.command != "OPTIONS":
            self._cors()
        super().end_headers()

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(format, *args)


def make_server(
    host: str, port: int, app: Path, out: Path, origins=frozenset(), pack: bool = False
) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(
        (host, port), partial(Handler, app=app, out=out, origins=frozenset(origins), pack=pack)
    )
