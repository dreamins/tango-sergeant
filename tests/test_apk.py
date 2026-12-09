"""The APK's pack (SPEC 11, "The Android app"): what goes in, narrowing, missing files, size."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tango_sergeant import apk
from tango_sergeant.serve import TIMELINE_VERSION

TRACK, OTHER = "aaaaaaaaaaa", "bbbbbbbbbbb"


def _write(path: Path, data: bytes | str | dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, dict):
        data = json.dumps(data)
    if isinstance(data, str):
        data = data.encode("utf-8")
    path.write_bytes(data)


def _timeline(sequence: str, personas: list[str], clips: list[str]) -> dict:
    return {
        "version": TIMELINE_VERSION,
        "track": {"title": "A tango", "music": "music.opus"},
        "drill": {"sequence": sequence, "half_time": False, "reps": 3},
        "grid": {"tempo": 112.0, "beats": [0.0, 0.5]},
        "personas": personas,
        "clips": {p: [{"file": c} for c in clips if c.startswith(p + "/")] for p in personas},
        "events": [],
    }


@pytest.fixture
def tree(tmp_path: Path) -> tuple[Path, Path]:
    out, app = tmp_path / "out", tmp_path / "app"
    for name in ("index.html", "app.js", "sw.js", "manifest.webmanifest", "vendor/three.js"):
        _write(app / name, "x")
    for track in (TRACK, OTHER):
        _write(out / track / "music.opus", b"m" * 100)
        _write(out / track / "source.wav", b"never packed")
        _write(
            out / track / "drills" / "seq1.json",
            _timeline("seq1", ["ana", "sarge"], ["ana/a1.opus", "sarge/s1.opus"]),
        )
    _write(out / TRACK / "drills" / "seq2.json", _timeline("seq2", ["ana"], ["ana/a2.opus"]))
    for clip in ("ana/a1.opus", "sarge/s1.opus", "ana/a2.opus", "ana/f1.opus", "sarge/f1.opus"):
        _write(out / "voice" / clip, b"v")
    _write(out / "voice" / "ana" / "unused.opus", b"v")
    _write(out / "anim" / "walk_in.anim.json", "{}")
    _write(out / "anim" / "walk_in.steps.json", "{}")
    _write(out / "anim" / "walk_in.poses.json", "{}")
    _write(out / "anim" / "walk_in.mp4", b"preview")
    _write(out / "models" / "couple.glb", b"g")
    figures = {
        "version": 1,
        "model": "models/couple.glb",
        "figures": {
            "walk_in": {
                "anim": "anim/walk_in.anim.json",
                "anim_steps": "anim/walk_in.steps.json",
                "video": "anim/walk_in.mp4",
                "clips": {
                    "ana": {"what": {"file": "ana/f1.opus"}},
                    "sarge": {"what": {"file": "sarge/f1.opus"}},
                },
            }
        },
        "sequences": {},
    }
    _write(out / "figures.json", figures)
    return out, app


def test_by_default_every_approved_track_drill_and_persona_goes_in(tree):
    out, app = tree
    pack = apk.collect(out, app, approved=[TRACK])
    assert pack.tracks == [TRACK]  # the other track is not approved
    assert pack.drills == ["seq1", "seq2"]
    assert pack.personas == ["ana", "sarge"]
    files = set(pack.files)
    assert {"index.html", "app.js", "vendor/three.js"} <= files
    assert not {"sw.js", "manifest.webmanifest"} & files  # the browser preview's own
    assert {
        f"out/{TRACK}/drills/seq1.json",
        f"out/{TRACK}/drills/seq2.json",
        f"out/{TRACK}/music.opus",
        "out/figures.json",
        "out/anim/walk_in.anim.json",
        "out/anim/walk_in.steps.json",
        "out/models/couple.glb",
        "out/voice/ana/a1.opus",
        "out/voice/ana/a2.opus",
        "out/voice/sarge/s1.opus",
        "out/voice/ana/f1.opus",
        "out/voice/sarge/f1.opus",
    } <= files
    never = {f"out/{TRACK}/source.wav", "out/anim/walk_in.poses.json", "out/anim/walk_in.mp4"}
    assert not never & files
    assert "out/voice/ana/unused.opus" not in files  # named by nothing
    assert all(b["track"] == TRACK for b in pack.library["builds"])


def test_narrowing_by_drill_and_persona_rewrites_the_library(tree):
    out, app = tree
    pack = apk.collect(out, app, approved=[TRACK, OTHER], drills=["seq1"], personas=["ana"])
    assert pack.tracks == [TRACK, OTHER] and pack.drills == ["seq1"] and pack.personas == ["ana"]
    assert all(b["personas"] == ["ana"] for b in pack.library["builds"])
    assert not any(f.startswith("out/voice/sarge/") for f in pack.files)
    assert f"out/{TRACK}/drills/seq2.json" not in pack.files


def test_a_file_the_app_would_fetch_and_the_pack_lacks_fails(tree):
    out, app = tree
    (out / "voice" / "ana" / "a2.opus").unlink()
    with pytest.raises(apk.ApkError, match="ana/a2.opus"):
        apk.collect(out, app, approved=[TRACK])


def test_narrowing_to_something_not_built_fails(tree):
    out, app = tree
    with pytest.raises(apk.ApkError, match="seq9"):
        apk.collect(out, app, approved=[TRACK], drills=["seq9"])
    with pytest.raises(apk.ApkError, match="nothing to pack"):
        apk.collect(out, app, approved=[])


def test_the_stage_is_what_the_app_fetches_and_the_report_counts_it(tree, tmp_path):
    out, app = tree
    pack = apk.collect(out, app, approved=[TRACK])
    dest = tmp_path / "www"
    apk.stage(pack, dest)
    staged = {p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file()}
    assert staged == set(pack.files) | {"out/library.json"}
    library = json.loads((dest / "out" / "library.json").read_text(encoding="utf-8"))
    assert library == pack.library
    text = apk.report(pack)
    assert "drills: seq1, seq2" in text and "WARNING" not in text


def test_the_version_code_rises_with_the_build_time():
    assert apk.version_code(1767225600 + 60) == 1
    assert apk.version_code(1800000000) < 2**31 - 1
    assert apk.version_code(1800000060) == apk.version_code(1800000000) + 1


def test_the_store_build_is_the_music_free_preview(tree):  # noqa: F811
    out, app = tree
    pack = apk.collect_store(out, app)
    assert pack.store and pack.library == {"builds": [], "preview": True}
    assert not [a for a in pack.files if "/drills/" in a or a.endswith("music.opus")]
    assert not set(pack.files) & apk.NOT_PACKED
    with pytest.raises(apk.ApkError):
        apk.build(apk.Pack(library={"builds": [{"id": "x"}]}, store=True))


def test_the_store_build_from_the_published_site_is_the_same_pack(tree, tmp_path):
    """The `play` workflow builds from gh-pages: the site's cache tags come off, and the pack
    is the one a build from out/ makes, file for file."""
    from tango_sergeant import pages

    out, app = tree
    site = tmp_path / "site"
    pages.stage(pages.collect(out, app), site)
    assert "?v=" in (site / "out" / "figures.json").read_text(encoding="utf-8")

    content = apk.untag_site(site, tmp_path / "site-out")
    assert "?v=" not in (content / "figures.json").read_text(encoding="utf-8")
    direct, published = apk.collect_store(out, app), apk.collect_store(content, app)
    assert set(published.files) == set(direct.files)
    assert published.library == direct.library
    for asset, source in direct.files.items():
        if asset.startswith("out/") and asset != "out/figures.json":
            assert published.files[asset].read_bytes() == source.read_bytes(), asset


def test_a_folder_that_is_not_the_site_is_refused(tmp_path):
    with pytest.raises(apk.ApkError, match="not a published preview"):
        apk.untag_site(tmp_path, tmp_path / "site-out")


def test_the_store_app_has_its_own_upload_key():
    """The store key goes into the repository's secrets: it is never the owner's app key."""
    assert apk.STORE_KEY.props != apk.APP_KEY.props
    assert apk.STORE_KEY.keystore != apk.APP_KEY.keystore


def test_system_tools_are_the_machines_own(monkeypatch):
    monkeypatch.setenv("TANGO_SYSTEM_TOOLS", "1")
    monkeypatch.setenv("JAVA_HOME", "/runner/jdk")
    assert apk.tool_env()["JAVA_HOME"] == "/runner/jdk"
    android = Path("mobile/android")
    wrapper = apk.gradlew(android)
    assert wrapper[-1].name in ("gradlew", "gradlew.bat") and wrapper[-1].parent == android
