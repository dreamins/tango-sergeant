"""Only working versions go out (the owner, 2026-12-07: the site showed the cruzada's new steps
with its old motion, the dancers apart).

Before the site is published:

- every clip's files come from one solve: the fingerprint in its anim.json (written by the bake
  from the poses file it baked) equals the one in its steps.json and its poses.json's own;
- every clip is fresh: solved again now, from the committed content, motion values and code
  with the characters' sizes, it gives the same poses, so nothing changed since it was baked;
- every clip moves like a body: no bone of the body (the fingers apart) turns more than
  BODY_JUMP_DEG from one sample to the next (a forearm flipping round in 1/15 of a count), and
  no finger or thumb joint turns more than FINGER_JUMP_DEG against its parent bone (SOLVER
  17.18: a hand holds its fingers still; read as ``tango anim fingers`` reads them);
- that content and code are committed and pushed: the site is built from what the repository
  holds, never from a working copy in the middle of an edit.

After the push, ``verify_live`` waits until GitHub serves the new build and checks every file
the site serves byte for byte against what was staged.
"""

from __future__ import annotations

import base64
import json
import re
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

CLIP = re.compile(r"(?:^|/)anim/([a-z0-9_]+)\.anim\.json$")
# What the site is built from: a change here not committed and pushed stops a publish.
SOURCES = ("choreo", "src", "app", "pyproject.toml", "uv.lock")
BODY_JUMP_DEG = 45.0  # the worst a sound clip has is under 30 at 15 samples a count
FINGER_JUMP_DEG = 6.0  # SOLVER 17.18: a finger joint against its parent, an anim sample
QUANT = 32767  # app/motion.js
FINGERS = ("thumb", "index", "middle", "ring", "pinky")


def clip_names(assets) -> list[str]:
    """The clips among a pack's assets (``out/anim/<name>.anim.json``)."""
    return sorted({m.group(1) for a in assets if (m := CLIP.search(a))})


def _source(path: Path) -> str | None:
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("source")
    except (OSError, ValueError):
        return None


def mixed_clips(anim: Path, names: list[str]) -> list[str]:
    """Clips whose files did not all come from the same solve."""
    from .anim.output import fingerprint

    problems = []
    for name in names:
        baked = _source(anim / f"{name}.anim.json")
        steps = _source(anim / f"{name}.steps.json")
        poses = anim / f"{name}.poses.json"
        own = fingerprint(poses.read_text(encoding="utf-8")) if poses.is_file() else None
        if baked is None or steps is None:
            problems.append(f"{name}: no fingerprint (baked before the check existed): re-bake")
        elif not baked == steps == own:
            problems.append(
                f"{name}: its files come from different solves (motion {baked}, steps {steps}, "
                f"poses {own}): re-bake"
            )
    return problems


def stale_clips(anim: Path, names: list[str], lib, motion) -> list[str]:
    """Clips that the content, motion values or code as they are now would solve differently."""
    from .anim.output import fingerprint, poses_json
    from .anim.pose import sample
    from .anim.solve import SolveError, solve_drill, solve_figure

    problems = []
    for name in names:
        baked = _source(anim / f"{name}.anim.json")
        try:
            if name in lib.sequences:
                couple = solve_drill(lib.sequences[name], lib, motion, strict=False)
            elif name in lib.figures:
                couple = solve_figure(lib.figures[name], motion, strict=False, lib=lib)
            else:
                problems.append(f"{name}: no such figure or sequence any more")
                continue
        except SolveError as exc:
            problems.append(f"{name}: does not solve: {exc}")
            continue
        if fingerprint(poses_json(sample(couple, motion), motion)) != baked:
            problems.append(f"{name}: changed since it was baked: re-bake")
    return problems


def unpublished_sources(root: Path | None = None) -> list[str]:
    """What keeps the repository from being the site's source: uncommitted changes to what the
    site is built from, or commits not on origin."""

    def git(*args: str) -> str:
        proc = subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, encoding="utf-8"
        )
        if proc.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {proc.stderr.strip()}")
        return proc.stdout.strip()

    problems = []
    dirty = git("status", "--porcelain", "--", *SOURCES)
    if dirty:
        problems.append("uncommitted changes: " + ", ".join(dirty.split("\n")[:6]))
    git("fetch", "-q", "origin")
    if git("rev-parse", "HEAD") != git("rev-parse", "@{upstream}"):
        problems.append("HEAD is not what origin has: pull and push first")
    return problems


def jumpy_clips(anim: Path, names: list[str]) -> list[str]:
    """Clips where a body bone turns more than BODY_JUMP_DEG between two samples, or a finger
    joint more than FINGER_JUMP_DEG against its parent."""
    import numpy as np

    from .anim.fingers import clip_moves

    problems = []
    for name in names:
        path = anim / f"{name}.anim.json"
        doc = json.loads(path.read_text(encoding="utf-8-sig"))
        spc, u0 = float(doc["samples_per_count"]), float(doc["u0"])
        for m in clip_moves(path):
            if m.largest > FINGER_JUMP_DEG:
                k = round((m.largest_count - u0) * spc)
                problems.append(
                    f"{name}: {m.hand.split(' (')[0]}'s {m.largest_joint} turns "
                    f"{m.largest:.0f} degrees against its parent in one sample (sample {k}, "
                    f"count {m.largest_count:.2f}): re-bake once fixed, or publish --without "
                    f"{name}"
                )
        for role, r in doc["roles"].items():
            bones = r["bones"]
            q = np.frombuffer(base64.b64decode(r["rot"]), dtype="<i2").astype(float) / QUANT
            q = q.reshape(-1, len(bones), 4)
            q /= np.linalg.norm(q, axis=2, keepdims=True)
            turn = np.degrees(2 * np.arccos(np.abs((q[1:] * q[:-1]).sum(axis=2)).clip(0, 1)))
            body = [k for k, b in enumerate(bones) if not b.startswith(FINGERS)]
            worst = turn[:, body]
            if worst.size and worst.max() > BODY_JUMP_DEG:
                frame, k = np.unravel_index(worst.argmax(), worst.shape)
                problems.append(
                    f"{name}: the {role}'s {bones[body[k]]} turns {worst.max():.0f} degrees in one "
                    f"sample (sample {frame}): re-bake once fixed, or publish --without {name}"
                )
    return problems


def uncleared_clips(anim: Path, names: list[str]) -> list[str]:
    """Clips whose bake left a limb inside the partner (SOLVER 17.3, CLEAR_FAIL)."""
    problems = []
    for name in names:
        doc = json.loads((anim / f"{name}.anim.json").read_text(encoding="utf-8-sig"))
        fail = doc.get("clear_fail")
        if fail:
            problems.append(
                f"{name}: {fail['samples']} samples with a limb inside the partner (deepest "
                f"{fail['deepest_cm']:.1f} cm, {fail['where']}): fix and re-bake, or publish "
                f"--without {name}"
            )
    return problems


def site_url(root: Path | None = None) -> str:
    """The GitHub Pages address of origin."""
    url = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=root, capture_output=True, text=True
    ).stdout.strip()
    m = re.search(r"github\.com[:/]([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not m:
        raise RuntimeError(f"origin is not on GitHub: {url}")
    return f"https://{m[1].lower()}.github.io/{m[2]}/"


def _get(url: str) -> bytes | None:
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.read()
    except (urllib.error.URLError, TimeoutError):
        return None


def verify_live(dest: Path, base: str, build: str, wait: float = 600, log=print) -> list[str]:
    """Wait until ``base`` serves ``build``, then compare every file of the staged site at
    ``dest`` with what the site serves. Returns the files that differ."""
    deadline = time.monotonic() + wait
    while True:
        raw = _get(f"{base}stamp?t={time.time():.0f}")
        live = json.loads(raw)["stamp"] if raw else None
        if live == build:
            break
        if time.monotonic() > deadline:
            return [f"after {wait / 60:.0f} min the site still serves build {live}, not {build}"]
        log(f"waiting for GitHub Pages: it serves {live}, the new build is {build}")
        time.sleep(15)
    files = [p for p in sorted(dest.rglob("*")) if p.is_file() and p.name != ".nojekyll"]
    pending = {p.relative_to(dest).as_posix(): p for p in files}
    while True:  # GitHub's servers take a while to agree: ask again for what still differs
        problems = []
        for rel, p in list(pending.items()):
            url = base + ("" if rel == "index.html" else rel) + f"?t={time.time():.0f}"
            body = _get(url)
            if body is not None and body == p.read_bytes():
                del pending[rel]
            else:
                what = "nothing" if body is None else "other bytes"
                problems.append(f"{rel}: the site serves {what}")
        log(f"checked {len(files)} files on {base}: {len(files) - len(problems)} as staged")
        if not problems or time.monotonic() > deadline:
            return problems
        time.sleep(20)
