"""Drill packs (SPEC section 11, "Drill packs: the music is downloaded into the app").

The app is one music-free app for everyone. The owner's drills, made from recordings, reach a
device as a drill pack: ``tango serve --pack`` offers the manifest at ``/pack/manifest.json`` and
every file at ``/pack/<sha256>``, over the owner's own private network (Tailscale Serve). The app
downloads the builds the owner picks, checks each file's hash and keeps them, so the drills work
offline.

Per build, a pack holds what a drill needs that the app does not already have: the drill file
with its timeline, the track's audio and the drill voice clips. Files are addressed by hash, so a
track shared by several builds is fetched and kept once.

A pack holds commercial recordings: for the owner's own devices only, never published
(``private: true``; ``tango pages`` refuses it). ``tango pack`` shows what the server offers.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
import zipfile
from pathlib import Path

from . import apk, pages
from .paths import out_dir
from .serve import app_dir

FORMAT = 1
PREFIX = "/pack/"
MANIFEST = "manifest.json"

_hashes: dict[tuple[str, int, int], str] = {}  # (path, size, mtime) -> sha256, per process


def sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _hashes:
        h = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _hashes[key] = h.hexdigest()
    return _hashes[key]


def build_assets(out: Path, build: dict) -> dict[str, Path]:
    """What the app fetches to play one build: asset path (as the app asks for it) -> file."""
    assets = {
        f"out/{build['timeline']}": out / build["timeline"],
        f"out/{build['music']}": out / build["music"],
    }
    timeline = json.loads((out / build["timeline"]).read_text(encoding="utf-8"))
    for clip in sorted(apk.voice_clips(timeline, build["personas"])):
        assets[f"out/voice/{clip}"] = out / "voice" / clip
    return assets


def manifest(
    out: Path | None = None, app: Path | None = None, approved: list[str] | None = None
) -> tuple[dict, dict[str, Path]]:
    """The pack: the manifest, and sha256 -> file for everything it lists. Every approved
    track's drills, as ``tango apk`` would pack them. Raises ``ApkError`` when nothing is built
    or a file is missing."""
    out = (out or out_dir()).resolve()
    app = (app or app_dir()).resolve()
    full = apk.collect(out, app, approved=approved)  # checks every file the drills need is there
    shared = set(pages.collect(out, app).files)  # the app has these already
    figures = out / "figures.json"
    sequences = json.loads(figures.read_text(encoding="utf-8")).get("sequences", {})
    blobs: dict[str, Path] = {}
    builds = []
    for b in full.library["builds"]:
        files = []
        for asset, source in sorted(build_assets(out, b).items()):
            if asset in shared:
                continue
            digest = sha256(source)
            blobs[digest] = source
            files.append({"path": asset, "size": source.stat().st_size, "sha256": digest})
        revision = hashlib.sha256(
            json.dumps([b, files], sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]
        builds.append(
            {
                "id": b["id"],
                "title": b["title"],
                "track": b["track"],
                "sequence": b["sequence"],
                # the sequence as the drill was made from it: the app refuses the build when
                # its own sequence differs (SPEC 11, "Drill packs")
                "fingerprint": sequences.get(b["sequence"], {}).get("fingerprint"),
                "revision": revision,
                "size": sum(f["size"] for f in files),
                "entry": b,  # the library.json entry the app lists
                "files": files,
            }
        )
    m = {
        "format": FORMAT,
        "private": True,
        "id": hashlib.sha256(str(out).encode("utf-8")).hexdigest()[:12],
        "content": sha256(figures)[:16],
        "voice": full.library.get("voice", "voice/"),
        "builds": builds,
    }
    return m, blobs


_served: dict[tuple[Path, Path], tuple[float, tuple]] = {}
_served_lock = threading.Lock()
SERVED_FOR = 10.0  # s: a download asks for hundreds of files; the pack is made once for them


def served(out: Path, app: Path) -> tuple[dict, dict[str, Path]]:
    """``manifest`` for the server, made at most once every ``SERVED_FOR`` seconds."""
    key = (out, app)
    with _served_lock:
        made, value = _served.get(key, (0.0, None))
        if value is None or time.monotonic() - made > SERVED_FOR:
            value = manifest(out, app)
            _served[key] = (time.monotonic(), value)
        return value


EXTENSION = ".tangopack"


def choose(m: dict, drills: list[str] | None = None, tracks: list[str] | None = None) -> dict:
    """The manifest with only the builds of these sequences and tracks (all when not given)."""
    builds = [
        b
        for b in m["builds"]
        if (not drills or b["sequence"] in drills) and (not tracks or b["track"] in tracks)
    ]
    return {**m, "builds": builds}


def write_file(m: dict, blobs: dict[str, Path], dest: Path) -> Path:
    """A file pack (SPEC 11, "From a file"): a zip of ``manifest.json`` and ``files/<sha256>``
    for every file its builds use, stored as they are (the audio is compressed already), for
    the app's "Add from file". Only ever under ``out/``."""
    out = out_dir().resolve()
    dest = dest.resolve()
    if not dest.is_relative_to(out):
        raise ValueError(f"a pack is written under {out} only")
    dest.parent.mkdir(parents=True, exist_ok=True)
    used = {f["sha256"] for b in m["builds"] for f in b["files"]}
    tmp = dest.with_suffix(".part")
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_STORED) as z:
        z.writestr(MANIFEST, json.dumps(m, indent=1))
        for digest in sorted(used):
            z.write(blobs[digest], f"files/{digest}")
    tmp.replace(dest)
    return dest


SITE = "site"  # out/site: the full app as static files, for a private address


def site(out: Path | None = None, app: Path | None = None) -> apk.Pack:
    """The full app as a static site: the owner's app (``apk.collect``, every approved track's
    drills with their music) plus the browser's own files (service worker, web manifest), for
    the owner to put behind an unlisted HTTPS address of their own, for their teacher or partner.
    It holds recordings: never ``tango pages`` (which refuses its drills)."""
    out = (out or out_dir()).resolve()
    app = (app or app_dir()).resolve()
    full = apk.collect(out, app)
    for name in sorted(apk.NOT_PACKED):
        if (app / name).is_file():
            full.files[name] = app / name
    return full


def write_site(dest: Path | None = None) -> tuple[Path, str]:
    """Stage ``site()`` into ``out/site`` (only ever under ``out/``); returns it and its build.
    The site also offers the drill pack as static files, ``pack/manifest.json`` and
    ``pack/<sha256>``, so an installed app can add its drills from the site's address (the
    server must send CORS headers for ``APP_ORIGINS``)."""
    out = out_dir().resolve()
    dest = (dest or out / SITE).resolve()
    if not dest.is_relative_to(out):
        raise ValueError(f"a site is written under {out} only")
    build = pages.stage(site(out), dest)
    m, blobs = manifest(out)
    target = dest / PREFIX.strip("/")
    target.mkdir(parents=True, exist_ok=True)
    (target / MANIFEST).write_text(json.dumps(m, indent=1), encoding="utf-8")
    for digest, source in blobs.items():
        (target / digest).write_bytes(source.read_bytes())
    return dest, build


def report(m: dict, blobs: dict[str, Path]) -> str:
    total = sum(p.stat().st_size for p in blobs.values())
    lines = [
        f"pack {m['id']}: {len(m['builds'])} builds, {total / 2**20:.1f} MB in {len(blobs)} files"
    ]
    for b in m["builds"]:
        lines.append(f"  {b['id']:<34} {b['size'] / 2**20:6.1f} MB  {len(b['files']):4} files")
    return "\n".join(lines)


# Web pages that may download the pack from the server (CORS): the app on a phone (Capacitor)
# always; others, such as the public preview's address, one per line in local/allow-origins.txt
# (never committed) or with `tango serve --allow-origin`.
APP_ORIGINS = ("https://localhost", "capacitor://localhost")


def allowed_origins(extra: list[str] | None = None, local: Path | None = None) -> set[str]:
    local = local or Path(__file__).resolve().parents[2] / "local" / "allow-origins.txt"
    origins = set(APP_ORIGINS) | {o.rstrip("/") for o in extra or []}
    if local.is_file():
        for line in local.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                origins.add(line.rstrip("/"))
    return origins
