"""The public preview on GitHub Pages: the app without music.

The same pack as the APK (``apk.py``) with no track at all: the app's web files, figures.json,
every figure's and sequence's motion, the 3D model and the voice clips the cards use. No
recording, no count grid and no drill timeline ever goes in: those are built from commercial
recordings and stay on the owner's own devices (SPEC section 11).

``publish`` writes the staged folder as a single commit on the ``gh-pages`` branch and pushes it,
replacing the one before, so the repository never accumulates old builds. The commit is made with
git's plumbing, which runs no hooks: the privacy check runs here instead, on every text file of
the site and on the commit message.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .apk import ApkError, Pack, _strings, add_figures
from .paths import out_dir
from .privacy import load_denylist, scan_text
from .serve import INDEX, app_dir

BRANCH = "gh-pages"
# Never on the site, whatever lands in out/ later.
FORBIDDEN_SUFFIXES = (".mp3", ".wav", ".m4a", ".webm", ".mp4", ".flac", ".ogg")
TEXT_SUFFIXES = (".html", ".js", ".mjs", ".css", ".json", ".md", ".txt", ".webmanifest", ".svg")


def card_personas(figures: dict) -> list[str]:
    """Every persona the cards have voice clips for."""
    return sorted({s.split("/")[0] for s in _strings(figures) if s.endswith(".opus") and "/" in s})


def collect(out: Path | None = None, app: Path | None = None) -> Pack:
    out = (out or out_dir()).resolve()
    app = (app or app_dir()).resolve()
    figures_path = out / "figures.json"
    if not figures_path.is_file():
        raise ApkError("out/figures.json is missing: run `tango export`")
    figures = json.loads(figures_path.read_text(encoding="utf-8"))
    pack = Pack(library={"builds": [], "preview": True})
    pack.personas = card_personas(figures)
    missing: list[str] = []

    def add(asset: str, source: Path) -> None:
        if source.is_file():
            pack.files[asset] = source
        else:
            missing.append(asset)

    for path in sorted(app.rglob("*")):
        if path.is_file():
            pack.files[path.relative_to(app).as_posix()] = path
    add_figures(pack, out, add, set())
    if missing:
        raise ApkError(f"{len(missing)} file(s) the preview would fetch are missing: {missing[:8]}")
    music = [
        a
        for a in pack.files
        if a.lower().endswith(FORBIDDEN_SUFFIXES + (".tangopack",))
        or "/drills/" in a
        or a.startswith(("pack/", "out/pack/"))
    ]
    music += [  # a drill pack's manifest, wherever it landed (SPEC 11, drill packs)
        a
        for a, source in pack.files.items()
        if a.endswith("manifest.json") and '"private": true' in source.read_text(errors="replace")
    ]
    if music:
        raise ApkError(f"recordings or drills would go public: {music[:8]}")
    return pack


def stage(pack: Pack, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    for asset, source in pack.files.items():
        target = dest / asset
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
    (dest / "out" / INDEX).write_bytes(pack.library_bytes())
    index = dest / "index.html"
    if index.is_file():  # for the owner and the teacher, not for search
        html = index.read_text(encoding="utf-8")
        if 'name="robots"' not in html:
            html = html.replace("<head>", '<head>\n    <meta name="robots" content="noindex" />', 1)
        index.write_text(html, encoding="utf-8")
    (dest / ".nojekyll").write_text("", encoding="utf-8")  # serve the files as they are


def privacy_findings(dest: Path, message: str, denylist: Path = Path("local/denylist.txt")) -> list:
    terms = load_denylist(denylist)
    found = scan_text(message, "commit message", terms)
    for path in sorted(dest.rglob("*")):
        if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
            rel = path.relative_to(dest).as_posix()
            found.extend(scan_text(path.read_text(encoding="utf-8", errors="replace"), rel, terms))
    return found


def _git(*args: str, env: dict | None = None, stdin: str | None = None, cwd=None) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        input=stdin,
    )
    if proc.returncode != 0:
        raise ApkError(f"git {args[0]} failed: {proc.stderr.strip()}")
    return proc.stdout.strip()


def publish(dest: Path, message: str, push: bool = True, log=print) -> str:
    """Commit ``dest`` as the whole of ``gh-pages`` (one commit, no parent) and push it.
    Returns the commit id."""
    found = privacy_findings(dest, message)
    if found:
        for f in found:
            print(f, file=sys.stderr)
        raise ApkError(f"{len(found)} privacy problem(s) in the site: nothing was published")
    with tempfile.TemporaryDirectory() as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
        git_dir = _git("rev-parse", "--absolute-git-dir")
        _git(
            f"--git-dir={git_dir}",
            "--work-tree=.",
            "add",
            "--all",
            "--force",
            ".",
            env=env,
            cwd=dest,
        )
        tree = _git(f"--git-dir={git_dir}", "write-tree", env=env)
    commit = _git("commit-tree", tree, stdin=message)
    log(f"site commit {commit[:8]} (tree {tree[:8]})")
    if push:
        _git("push", "--force", "origin", f"{commit}:refs/heads/{BRANCH}")
        log(f"pushed to {BRANCH}")
    return commit
