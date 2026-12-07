"""The public preview (GitHub Pages): the app without music, never a recording or a drill."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from tango_sergeant import pages
from tango_sergeant.apk import ApkError
from test_apk import TRACK, tree  # noqa: F401 (fixture)


def test_the_preview_has_figures_and_the_couple_and_no_music(tree):  # noqa: F811
    out, app = tree
    pack = pages.collect(out, app)
    assert pack.library == {"builds": [], "preview": True}
    assert pack.personas == ["ana", "sarge"]  # every voice the cards use
    assert {
        "out/figures.json",
        "out/anim/walk_in.anim.json",
        "out/anim/walk_in.steps.json",
        "out/models/couple.glb",
        "out/voice/ana/f1.opus",
        "out/voice/sarge/f1.opus",
        "index.html",
        "sw.js",
    } <= set(pack.files)
    assert not [a for a in pack.files if TRACK in a or "drills" in a or a.endswith(".wav")]
    assert "out/voice/ana/a1.opus" not in pack.files  # drill calls stay with the drills
    assert "out/anim/walk_in.mp4" not in pack.files


def test_a_recording_in_the_app_folder_is_refused(tree):  # noqa: F811
    out, app = tree
    (app / "song.mp3").write_bytes(b"m")
    with pytest.raises(ApkError, match="recordings"):
        pages.collect(out, app)


def test_the_stage_carries_the_preview_library_and_no_jekyll(tree, tmp_path):  # noqa: F811
    out, app = tree
    dest = tmp_path / "site"
    pages.stage(pages.collect(out, app), dest)
    assert json.loads((dest / "out" / "library.json").read_text())["preview"] is True
    assert (dest / ".nojekyll").exists()


def test_publish_commits_the_folder_as_one_parentless_commit(tree, tmp_path, monkeypatch):  # noqa: F811
    out, app = tree
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*a):
        return subprocess.run(["git", *a], cwd=repo, capture_output=True, text=True, check=True)

    git("init", "-q")
    git("config", "user.email", "1+someone@users.noreply.github.com")
    git("config", "user.name", "someone")
    dest = tmp_path / "site"
    pages.stage(pages.collect(out, app), dest)
    monkeypatch.chdir(repo)
    commit = pages.publish(dest, "Preview site\n", push=False, log=lambda *_: None)
    assert git("rev-list", "--parents", "-n", "1", commit).stdout.split() == [commit]
    files = set(git("ls-tree", "-r", "--name-only", commit).stdout.split())
    assert {"index.html", ".nojekyll", "out/library.json", "out/figures.json"} <= files


def test_publish_refuses_a_site_with_a_home_folder_path(tree, tmp_path, monkeypatch):  # noqa: F811
    out, app = tree
    dest = tmp_path / "site"
    pages.stage(pages.collect(out, app), dest)
    home = "C:" + chr(92) + "Users" + chr(92) + "someone"  # split, or this file fails the check
    (dest / "app.js").write_text(f"const p = '{home}';", encoding="utf-8")
    with pytest.raises(ApkError, match="privacy"):
        pages.publish(dest, "Preview site\n", push=False, log=lambda *_: None)
    assert not Path(".git/refs/heads/gh-pages").exists()
