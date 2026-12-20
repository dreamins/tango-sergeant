"""Drill packs (SPEC 11): the owner's drills, downloaded into the music-free app."""

from __future__ import annotations

import hashlib
import json
import shutil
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


def test_a_file_pack_holds_the_chosen_builds_and_their_files(tree, monkeypatch):  # noqa: F811
    import zipfile

    out, app = tree
    monkeypatch.setattr(pack, "out_dir", lambda: out)
    m, blobs = pack.manifest(out, app, approved=[TRACK])
    one = pack.choose(m, drills=["seq1"])
    assert [b["sequence"] for b in one["builds"]] == ["seq1"]
    dest = pack.write_file(one, blobs, out / "pack" / f"seq1{pack.EXTENSION}")
    with zipfile.ZipFile(dest) as z:
        names = set(z.namelist())
        written = json.loads(z.read("manifest.json"))
        assert written["private"] is True and written["id"] == m["id"]
        wanted = {f["sha256"] for f in one["builds"][0]["files"]}
        assert names == {"manifest.json"} | {f"files/{d}" for d in wanted}  # nothing of seq2
        for d in wanted:
            assert hashlib.sha256(z.read(f"files/{d}")).hexdigest() == d
        assert all(i.compress_type == zipfile.ZIP_STORED for i in z.infolist())


def test_a_file_pack_is_written_under_out_only(tree, monkeypatch, tmp_path):  # noqa: F811
    out, app = tree
    monkeypatch.setattr(pack, "out_dir", lambda: out)
    m, blobs = pack.manifest(out, app, approved=[TRACK])
    with pytest.raises(ValueError):
        pack.write_file(m, blobs, tmp_path / "elsewhere" / "x.tangopack")


def test_each_build_records_the_sequence_it_was_made_from(tree):  # noqa: F811
    out, app = tree
    figures = json.loads((out / "figures.json").read_text(encoding="utf-8"))
    figures.setdefault("sequences", {})["seq1"] = {"id": "seq1", "fingerprint": "abc"}
    (out / "figures.json").write_text(json.dumps(figures), encoding="utf-8")
    m, _ = pack.manifest(out, app, approved=[TRACK])
    prints = {b["sequence"]: b["fingerprint"] for b in m["builds"]}
    assert prints["seq1"] == "abc" and prints["seq2"] is None


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_app_reads_a_file_pack_stored_or_compressed(tmp_path):
    import subprocess
    import zipfile
    from pathlib import Path

    contents = {
        "manifest.json": b'{"format": 1}',
        "files/a": b"x" * 5000,
        "files/b": bytes(range(256)),
    }
    for compression in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        path = tmp_path / f"p{compression}.tangopack"
        with zipfile.ZipFile(path, "w", compression=compression) as z:
            for name, data in contents.items():
                z.writestr(name, data)
        cli = Path(__file__).parent / "js" / "zip_cli.mjs"
        run = subprocess.run(
            [shutil.which("node"), str(cli), str(path)], capture_output=True, text=True, check=True
        )
        read = json.loads(run.stdout)
        assert read == {n: hashlib.sha256(d).hexdigest() for n, d in contents.items()}


def test_the_site_is_the_full_app_with_the_browser_files(tree, monkeypatch):  # noqa: F811
    out, app = tree
    monkeypatch.setattr(pack.apk, "approved_tracks", lambda: [TRACK])
    monkeypatch.setenv("TANGO_OUT", str(out))
    for name in ("sw.js", "manifest.webmanifest"):
        if not (app / name).is_file():
            (app / name).write_text("// browser only\n", encoding="utf-8")
    files = pack.site(out, app).files
    assert "sw.js" in files and "manifest.webmanifest" in files
    assert any("/drills/" in a for a in files) and any(a.endswith(".opus") for a in files)
    dest, build = pack.write_site()
    assert dest == (out / "site").resolve() and (dest / "stamp").is_file() and build
    library = json.loads((dest / "out" / "library.json").read_text(encoding="utf-8"))
    assert library["builds"] and not library.get("preview")
    m = json.loads((dest / "pack" / "manifest.json").read_text(encoding="utf-8"))
    for f in m["builds"][0]["files"]:
        body = (dest / "pack" / f["sha256"]).read_bytes()
        assert hashlib.sha256(body).hexdigest() == f["sha256"]
    with pytest.raises(ValueError, match="under"):
        pack.write_site(out.parent / "elsewhere")
