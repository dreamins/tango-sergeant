"""Drill packs (SPEC 11): the owner's drills, downloaded into the music-free app."""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
import urllib.request

import pytest

from tango_sergeant import pack, pages, serve
from tango_sergeant.apk import ApkError
from test_apk import TRACK, tree  # noqa: F401 (fixture)


def test_each_build_lists_what_the_app_lacks_with_hashes(tree):  # noqa: F811
    out, app = tree
    m, blobs = pack.manifest(out, app, approved=[TRACK])
    assert m["format"] == 1 and m["private"] is True
    builds = {b["id"]: b for b in m["builds"]}
    assert set(builds) == {f"{TRACK}/seq1", f"{TRACK}/seq2"}
    paths = {f["path"] for f in builds[f"{TRACK}/seq1"]["files"]}
    assert paths == {
        f"out/{TRACK}/drills/seq1.json",
        f"out/{TRACK}/music.opus",
        "out/voice/ana/a1.opus",
        "out/voice/sarge/s1.opus",
    }
    for b in m["builds"]:
        assert b["entry"]["id"] == b["id"]  # the library entry the app lists
        for f in b["files"]:
            assert hashlib.sha256(blobs[f["sha256"]].read_bytes()).hexdigest() == f["sha256"]
            assert (
                not f["path"].startswith(("out/anim/", "out/models/"))
                and f["path"] != "out/figures.json"
            )
    # the track's audio is one file for both builds
    music = {
        f["sha256"] for b in m["builds"] for f in b["files"] if f["path"].endswith("music.opus")
    }
    assert len(music) == 1


def test_a_build_revision_changes_only_when_its_files_do(tree):  # noqa: F811
    out, app = tree
    before = {
        b["id"]: b["revision"] for b in pack.manifest(out, app, approved=[TRACK])[0]["builds"]
    }
    (out / "voice" / "ana" / "a2.opus").write_bytes(b"new take")
    after = {b["id"]: b["revision"] for b in pack.manifest(out, app, approved=[TRACK])[0]["builds"]}
    assert after[f"{TRACK}/seq1"] == before[f"{TRACK}/seq1"]
    assert after[f"{TRACK}/seq2"] != before[f"{TRACK}/seq2"]


def test_origins_come_from_the_app_the_option_and_the_local_file(tmp_path):
    local = tmp_path / "allow-origins.txt"
    local.write_text("# the preview\nhttps://example.org/\n", encoding="utf-8")
    origins = pack.allowed_origins(["https://other.test"], local=local)
    assert {"https://localhost", "https://example.org", "https://other.test"} <= origins


@pytest.fixture
def server(tree, monkeypatch):  # noqa: F811
    out, app = tree
    monkeypatch.setattr(pack.apk, "approved_tracks", lambda: [TRACK])

    def start(with_pack: bool):
        srv = serve.make_server("127.0.0.1", 0, app, out, {"https://ok.test"}, with_pack)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        return srv, f"http://127.0.0.1:{srv.server_address[1]}"

    made = []
    yield lambda with_pack=True: made.append(start(with_pack)) or made[-1][1]
    for srv, _ in made:
        srv.shutdown()
        srv.server_close()


def _get(url: str, origin: str | None = None, method: str = "GET"):
    req = urllib.request.Request(url, method=method, headers={"Origin": origin} if origin else {})
    return urllib.request.urlopen(req)


def test_the_server_offers_the_pack_only_when_asked(server):
    base = server(with_pack=False)
    with pytest.raises(urllib.error.HTTPError):
        _get(f"{base}/pack/manifest.json")


def test_the_server_serves_the_manifest_and_files_by_hash_to_allowed_pages(server):
    base = server()
    r = _get(f"{base}/pack/manifest.json", origin="https://ok.test")
    assert r.headers["Access-Control-Allow-Origin"] == "https://ok.test"
    m = json.loads(r.read())
    f = m["builds"][0]["files"][0]
    body = _get(f"{base}/pack/{f['sha256']}").read()
    assert hashlib.sha256(body).hexdigest() == f["sha256"]
    other = _get(f"{base}/pack/manifest.json", origin="https://evil.test")
    assert other.headers["Access-Control-Allow-Origin"] is None
    pre = _get(f"{base}/pack/manifest.json", origin="https://ok.test", method="OPTIONS")
    assert pre.status == 204 and pre.headers["Access-Control-Allow-Private-Network"] == "true"
    with pytest.raises(urllib.error.HTTPError):
        _get(f"{base}/pack/{'0' * 64}")  # only files of the pack, by hash


def test_the_public_preview_refuses_a_pack(tree):  # noqa: F811
    out, app = tree
    m, _ = pack.manifest(out, app, approved=[TRACK])
    (app / "pack").mkdir()
    (app / "pack" / "manifest.json").write_text(json.dumps(m, indent=1), encoding="utf-8")
    with pytest.raises(ApkError, match="go public"):
        pages.collect(out, app)


def test_a_stray_private_manifest_is_refused_too(tree):  # noqa: F811
    out, app = tree
    (app / "drills-manifest.json").write_text('{"format": 1, "private": true}', encoding="utf-8")
    with pytest.raises(ApkError, match="go public"):
        pages.collect(out, app)
