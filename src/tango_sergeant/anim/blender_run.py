"""Blender tooling for the 3D couple (package P7): install, build the characters, bake, render.

Blender and MPFB2 (MakeHuman for Blender) are downloaded from their official sites into
``local/tools/`` (gitignored), checked against pinned SHA-256 sums, and Blender runs in portable
mode so that nothing is installed system-wide. The scripts that run inside Blender are in
``anim/blender/``.
"""

from __future__ import annotations

import atexit
import functools
import hashlib
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from ..paths import out_dir

BLENDER_VERSION = "4.2.23"


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str
    name: str


BLENDER = Download(
    f"https://download.blender.org/release/Blender4.2/blender-{BLENDER_VERSION}-windows-x64.zip",
    "82e791475779a7342424a480bdde9a20b43710da9264c60346125aa16cd910cb",
    f"blender-{BLENDER_VERSION}-windows-x64.zip",
)
MPFB = Download(
    "https://extensions.blender.org/download/"
    "sha256:c075b3e9b94b8e5556a5f03f4653602d02ea306de08126e8f55ed6dee28a2dad/"
    "add-on-mpfb-v2.0.18.zip?repository=%2Fapi%2Fv1%2Fextensions%2F&blender_version_min=4.2.0",
    "c075b3e9b94b8e5556a5f03f4653602d02ea306de08126e8f55ed6dee28a2dad",
    "add-on-mpfb-v2.0.18.zip",
)
_PACKS = "https://files.makehumancommunity.org/asset_packs/"
# Only the packs the two dancers use (anim/blender/characters.py); CC0 or CC-BY.
PACKS = [
    Download(
        _PACKS + "makehuman_system_assets/makehuman_system_assets_cc0.zip",
        "b542127a8e25547c7c29c19f2d1d2adb9a664c80396ecd694095dbc8028a0107",
        "makehuman_system_assets_cc0.zip",
    ),
    Download(
        _PACKS + "dress01/dress01_cc0.zip",
        "f49ba54a3c93acd3c3307cc5a96cfc65daf8abfed9212a7e580791d821c9e93a",
        "dress01_cc0.zip",
    ),
    Download(
        _PACKS + "shoes01/shoes01_cc0.zip",
        "ded3f70428505eabbf1f6d7b5f61196a7366ef20757103d276ad0ed336c35ada",
        "shoes01_cc0.zip",
    ),
    Download(
        _PACKS + "shoes02/shoes02_ccby.zip",
        "1b544d87dd8b3d3a9c8317e4f059be456491be979cbc9984fc53f403046f5061",
        "shoes02_ccby.zip",
    ),
    Download(
        _PACKS + "shirts02/shirts02_ccby.zip",
        "d711ca9f73212de855257ac08422e1e0ccb802e5231315c2a360d0fcfea5033e",
        "shirts02_ccby.zip",
    ),
    Download(
        _PACKS + "pants02/pants02_ccby.zip",
        "9dbcd65e03ab100977079b6960e91c334bed92e948aeda5423f11997a133904a",
        "pants02_ccby.zip",
    ),
]


class BlenderError(RuntimeError):
    pass


def tools_dir() -> Path:
    return Path(os.environ.get("TANGO_TOOLS", "local/tools")).resolve()


def scripts_dir() -> Path:
    return Path(__file__).parent / "blender"


def anim_out() -> Path:
    return (out_dir() / "anim").resolve()


def characters_dir() -> Path:
    return anim_out() / "characters"


def blender_home() -> Path:
    return tools_dir() / f"blender-{BLENDER_VERSION}-windows-x64"


def find_blender() -> Path:
    """``TANGO_BLENDER``, else the portable Blender that ``tango anim setup`` installed."""
    env = os.environ.get("TANGO_BLENDER")
    if env:
        return Path(env)
    exe = blender_home() / "blender.exe"
    if exe.exists():
        return exe
    raise BlenderError("Blender is not installed: run `tango anim setup`")


def mpfb_user_data(home: Path) -> Path:
    return home / "portable" / "extensions" / ".user" / "user_default" / "mpfb" / "data"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(item: Download, into: Path, log) -> Path:
    """Download ``item`` unless a file with the right checksum is already there."""
    into.mkdir(parents=True, exist_ok=True)
    path = into / item.name
    if path.exists() and sha256(path) == item.sha256:
        return path
    log(f"downloading {item.name}")
    tmp = path.with_suffix(".part")
    with urllib.request.urlopen(item.url) as r, tmp.open("wb") as f:  # noqa: S310 (pinned https)
        shutil.copyfileobj(r, f)
    got = sha256(tmp)
    if got != item.sha256:
        tmp.unlink()
        raise BlenderError(f"{item.name}: checksum {got} does not match the pinned {item.sha256}")
    tmp.replace(path)
    return path


def setup(log=print) -> Path:
    """Install portable Blender, MPFB2 and the asset packs; returns the Blender executable."""
    tools = tools_dir()
    home = blender_home()
    zip_path = fetch(BLENDER, tools, log)
    if not (home / "blender.exe").exists():
        log(f"unpacking {zip_path.name}")
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(tools)
    (home / "portable").mkdir(exist_ok=True)  # settings and extensions stay in this folder
    exe = home / "blender.exe"
    mpfb_zip = fetch(MPFB, tools, log)
    if not (home / "portable" / "extensions" / "user_default" / "mpfb").exists():
        log("installing MPFB2")
        _run(
            exe,
            ["--command", "extension", "install-file", "-r", "user_default", "-e", str(mpfb_zip)],
        )
    data = mpfb_user_data(home)
    data.mkdir(parents=True, exist_ok=True)
    for pack in PACKS:
        path = fetch(pack, tools / "packs", log)
        marker = data / "packs" / (pack.name.rsplit("_", 1)[0] + ".installed")
        if not marker.exists():
            log(f"installing {pack.name}")
            with zipfile.ZipFile(path) as z:
                z.extractall(data)
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text(pack.sha256)
    return exe


# A bake may lay the hands up to four times (SOLVER 20.13, item 3): seq1 took 53 minutes laid
# once with other bakes running beside it. Six hours, not four (20.13, item 9, not met): seq1
# is laid ten times (item 3's tries share item 6's search laying, item 8 adds up to three)
# and took 3 h 2 min to 3 h 34 min beside other bakes, too near four hours. Not a dance limit.
def _run(exe: Path, args: list[str], timeout: int = 6 * 3600) -> str:
    proc = subprocess.run(
        [str(exe), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0 or "Traceback (most recent call last)" in proc.stdout + proc.stderr:
        tail = "\n".join((proc.stdout + proc.stderr).splitlines()[-25:])
        raise BlenderError(f"Blender failed:\n{tail}")
    return proc.stdout


def build_characters(still: bool = False) -> Path:
    """Build both dancers; returns the folder with characters.blend and rig_metrics.json."""
    target = characters_dir()
    args = ["-b", "--python", str(scripts_dir() / "characters.py"), "--", str(target)]
    _run(find_blender(), args + (["--still"] if still else []))
    return target


def rig_metrics() -> Path | None:
    path = characters_dir() / "rig_metrics.json"
    return path if path.exists() else None


def heads_path() -> Path:
    """The characters' heads and upper bodies as the solver's head check reads them
    (SOLVER 20.12, item 5), measured by ``measure_heads``."""
    return characters_dir() / "heads.json"


def measure_chest(log=print) -> Path:
    """Measure the built dancers' chests into ``rig_metrics.json`` (SOLVER 4.5, 20.13 item 26:
    ``chest_ahead``): Blender, for characters built before it was measured."""
    blend = characters_dir() / "characters.blend"
    target = characters_dir() / "rig_metrics.json"
    if not blend.exists() or not target.exists():
        raise BlenderError("no characters yet: run `tango anim characters`")
    args = ["-b", str(blend), "--python", str(scripts_dir() / "chest.py"), "--", str(target)]
    for line in _run(find_blender(), args).splitlines():
        if line.startswith("NOTE "):
            log(f"  {line[5:]}")
    return target


def measure_heads(log=print) -> Path:
    """Measure the characters' heads into ``heads_path()``: Blender, once per characters."""
    blend = characters_dir() / "characters.blend"
    if not blend.exists():
        raise BlenderError("no characters yet: run `tango anim characters`")
    out = heads_path()
    args = ["-b", str(blend), "--python", str(scripts_dir() / "heads.py"), "--", str(out)]
    for line in _run(find_blender(), args).splitlines():
        if line.startswith("NOTE "):
            log(f"  {line[5:]}")
    return out


@functools.cache
def frozen_scripts() -> Path:
    """A copy of the Blender scripts taken once per process: Blender reads its script anew for
    every clip, so a long bake would otherwise pick up an edit made while it runs."""
    copy = Path(tempfile.mkdtemp(prefix="tango-blender-"))
    shutil.copytree(scripts_dir(), copy, dirs_exist_ok=True)
    atexit.register(shutil.rmtree, copy, True)
    return copy


def bake(
    poses: Path,
    stem: Path,
    mp4: bool = True,
    glb: bool = False,
    stills: list[float] | None = None,
    view: str = "side",
    log=print,
    trace: bool = False,
    worst_still: bool = False,
) -> list[Path]:
    """Bake ``poses`` onto the characters; returns the files written. ``stills``: counts at
    which to render a still picture (``<stem>.c<count>.png``)."""
    blend = characters_dir() / "characters.blend"
    if not blend.exists():
        raise BlenderError("no characters yet: run `tango anim characters`")
    flags = (["--mp4"] if mp4 else []) + (["--glb"] if glb else []) + (["--trace"] if trace else [])
    if stills:
        flags += ["--stills", ",".join(f"{c:g}" for c in stills)]
    if worst_still:
        flags += ["--worst-still"]
    if stills or worst_still:
        flags += ["--view", view]
    script = str(frozen_scripts() / "bake.py")
    args = ["-b", str(blend), "--python", script, "--", str(poses.resolve()), str(stem.resolve())]
    out = _run(find_blender(), [*args, *flags])
    for line in out.splitlines():
        if line.startswith("NOTE "):
            log(f"  {line[5:]}")
    files = [stem.with_suffix(s) for s, on in ((".mp4", mp4), (".glb", glb)) if on]

    # "auto": the stills from the side, the worst still from the view the bake picks for it.
    # Several views, comma-separated: the stills from each, the worst still from the first.
    def tag_of(one: str) -> str:
        return "" if one in ("side", "auto") else f".{one}"

    files += [
        stem.with_name(f"{stem.name}{tag_of(one)}.c{c:g}.png")
        for one in view.split(",")
        for c in stills or []
    ]
    tag = tag_of(view.split(",")[0])
    if worst_still and view == "auto":
        files += [
            Path(line[4:].strip())
            for line in out.splitlines()
            if line.startswith("PNG ") and line.rstrip().endswith(".worst.png")
        ]
    elif worst_still:
        files.append(stem.with_name(f"{stem.name}{tag}.worst.png"))
    return files


# -- asset licences -------------------------------------------------------------------------

ASSET_DIRS = {
    "skin": "skins",
    "hair": "hair",
    "eyebrows": "eyebrows",
    "eyelashes": "eyelashes",
    "clothes": "clothes",
}


def dancers() -> dict:
    import json

    return json.loads((scripts_dir() / "dancers.json").read_text(encoding="utf-8"))


def _licence(path: Path) -> tuple[str, str]:
    """(author, licence) from an MPFB asset file's header comments."""
    author, licence = "", ""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines()[:40]:
        text = line.lstrip("# ").strip()
        low = text.lower()
        if low.startswith("author "):
            author = text[7:].strip()
        elif low.startswith("license "):
            licence = text[8:].strip()
        elif "released as cc0" in low:
            licence = "CC0"
        elif low.startswith("copyright (c)") and not author:
            author = text[13:].strip()
    licence = {"cc_by": "CC BY", "cc-by": "CC BY"}.get(licence.lower(), licence)
    return author, licence


def licences() -> str:
    """Markdown list of every asset the two dancers use, with author and licence."""
    data = mpfb_user_data(blender_home())
    rows = [
        "# Licences of the 3D couple's assets",
        "",
        "Built with MPFB2 (MakeHuman for Blender). The MakeHuman base mesh, its targets, the",
        "game-engine skeleton, the eyes and the system skins and hair are CC0. Clothes and shoes:",
        "",
        "| Role | Asset | Author | Licence |",
        "|---|---|---|---|",
    ]
    for role, spec in dancers().items():
        items = [(k, spec[k]) for k in ("skin", "hair", "eyebrows", "eyelashes")]
        items += [("clothes", c) for c in spec["clothes"]]
        for kind, rel in items:
            path = data / ASSET_DIRS[kind] / rel
            author, licence = _licence(path) if path.exists() else ("?", "not installed")
            rows.append(f"| {role} | {rel.split('/')[0]} | {author} | {licence} |")
    rows += [
        "",
        "CC BY assets: https://creativecommons.org/licenses/by/4.0/ ; CC0:",
        "https://creativecommons.org/publicdomain/zero/1.0/ . Sources:",
        "https://static.makehumancommunity.org/assets/assetpacks.html",
        "",
        "## Voices and code",
        "",
        "The spoken clips are made on this computer with Kokoro-82M (Apache-2.0,",
        "https://huggingface.co/hexgrad/Kokoro-82M) through kokoro-onnx (MIT). three.js, in",
        "app/vendor/, is MIT (https://github.com/mrdoob/three.js/blob/dev/LICENSE).",
    ]
    return "\n".join(rows) + "\n"


def export_model(out: Path, triangles: int = 50_000, texture: int = 1024, log=print) -> Path:
    """The two dancers in their rest pose as one glTF for the app, fitted to a phone's budget."""
    blend = characters_dir() / "characters.blend"
    if not blend.exists():
        raise BlenderError("no characters yet: run `tango anim characters`")
    out.parent.mkdir(parents=True, exist_ok=True)
    script = str(scripts_dir() / "model.py")
    args = ["-b", str(blend), "--python", script, "--", str(out.resolve())]
    args += ["--triangles", str(triangles), "--texture", str(texture)]
    for line in _run(find_blender(), args).splitlines():
        if line.startswith("NOTE "):
            log(f"  {line[5:]}")
    return out
