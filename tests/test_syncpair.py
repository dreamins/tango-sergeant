"""`tango sync pair` (SPEC 11, "Two phones in sync"; P18 stage B): the computer as the partner's
phone, over the app's own protocol (app/pairlink.js, app/transfer.js)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tango_sergeant import syncpair
from tango_sergeant.cli import app
from tango_sergeant.syncpeer import open_packet, seal

KEY = "abcdefghjkmn"
ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which("node")


def library(tmp_path: Path, ids=("t/seq1", "t/seq1-half"), sizes=(5000, 2000)) -> syncpair.Library:
    """Builds of track t whose files are real files under tmp_path."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    lib = syncpair.Library()
    for i, bid in enumerate(ids):
        files = []
        for k, size in enumerate(sizes):
            path = tmp_path / f"{bid.replace('/', '_')}-{k}.bin"
            path.write_bytes(bytes((i * 31 + k * 7 + n) % 256 for n in range(size)))
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            lib.blobs[sha] = path
            files.append({"path": f"out/{bid}-{k}", "size": size, "sha256": sha})
        seq = bid.split("/")[1].removesuffix("-half")
        lib.builds[bid] = {
            "id": bid,
            "revision": f"r{i}",
            "entry": {"id": bid, "track": "t", "sequence": seq, "half_time": bid.endswith("-half")},
            "fingerprint": None,
            "files": files,
        }
    return lib


def wait(cond, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


@pytest.fixture
def two(tmp_path):
    """A host listening and a joiner dialing it, both computers, over UDP on localhost."""
    made = []

    def make(host_lib=None, joiner_lib=None, joiner_content="c1", auto=True):
        logs = {"host": [], "joiner": []}
        (tmp_path / "h").mkdir(exist_ok=True)
        (tmp_path / "j").mkdir(exist_ok=True)
        host = syncpair.Pair(
            KEY,
            "host",
            True,
            tmp_path / "h",
            content="c1",
            auto=auto,
            log=logs["host"].append,
            library=host_lib if host_lib is not None else library(tmp_path / "h"),
        )
        joiner = syncpair.Pair(
            KEY,
            "joiner",
            False,
            tmp_path / "j",
            content=joiner_content,
            auto=auto,
            log=logs["joiner"].append,
            library=joiner_lib if joiner_lib is not None else syncpair.Library(),
        )
        listener = syncpair.Listener(host, host="127.0.0.1", port=0)
        dialer = syncpair.Dialer(joiner, "127.0.0.1", listener.port)
        made.extend([dialer, listener])
        return host, joiner, logs

    yield make
    for end in made:
        end.close()


def test_pairing_over_udp_with_the_clock_exchange(two, tmp_path):
    host_lib = library(tmp_path / "h")
    joiner_lib = library(tmp_path / "j2")  # the same ids and revisions: both have every drill
    host, joiner, logs = two(host_lib, joiner_lib)
    assert wait(lambda: host.state == "up" and joiner.state == "up")
    # The host picks the drill both have; the joiner is ready; the host starts 3.5 s ahead.
    assert wait(lambda: any(m["type"] == "start" for m in joiner.messages), 6)
    start = next(m for m in joiner.messages if m["type"] == "start")
    assert start["at"] - start["sent"] == syncpair.START_LEAD_MS
    assert any("1 of this computer's 1 drills are on both" in line for line in logs["host"])
    # Both stamp one computer's clock: the dialer's measured offset is near 0.
    assert wait(lambda: any(line.startswith("clock: 40 round trips") for line in logs["joiner"]))
    assert abs(joiner.offset) < 5


def test_another_app_build_refuses(two):
    host, joiner, _ = two(joiner_content="c2")
    assert wait(lambda: host.state == "refused" and joiner.state == "refused")


def test_a_drill_is_sent_checked_and_listed(two, tmp_path):
    host, joiner, logs = two()
    assert wait(lambda: host.state == "up" and joiner.state == "up")
    assert host.offer("t/seq1")
    assert wait(lambda: "t/seq1" in joiner.library.builds, 10), logs["joiner"]
    got = joiner.library.builds["t/seq1"]
    assert got["from"] == "partner"
    for f in got["files"]:
        stored = tmp_path / "j" / syncpair.RECEIVED / "files" / f["sha256"]
        assert hashlib.sha256(stored.read_bytes()).hexdigest() == f["sha256"]
    # The host hears the joiner's new list; a received drill is not sent on.
    assert wait(lambda: "t/seq1" in (host.partner or {}).get("builds", {}))
    assert not joiner.offer("t/seq1")


def test_a_file_with_a_wrong_hash_is_refused(two, tmp_path):
    lib = library(tmp_path / "h")
    host, joiner, logs = two(host_lib=lib)
    assert wait(lambda: host.state == "up" and joiner.state == "up")
    sha = lib.builds["t/seq1"]["files"][1]["sha256"]
    lib.blobs[sha].write_bytes(bytes(2000))  # the size it says, not the bytes
    host.offer("t/seq1")
    assert wait(lambda: any("wrong hash" in line for line in logs["joiner"]), 10)
    assert wait(lambda: any(c.get("kind") == "done" and not c["ok"] for c in host.controls), 10)
    assert "t/seq1" not in joiner.library.builds
    assert not (tmp_path / "j" / syncpair.RECEIVED / "files" / sha).exists()


def test_a_browser_speaks_over_http_and_a_wrong_key_is_refused(tmp_path):
    pair = syncpair.Pair(KEY, "host", True, tmp_path, content="c1", log=lambda _: None)
    listener = syncpair.Listener(pair, host="127.0.0.1", port=0)
    try:
        url = f"http://127.0.0.1:{listener.port}/pair"
        hello = {"v": 1, "type": "hello", "proto": 1, "role": "joiner", "content": "c1"}
        req = urllib.request.Request(url, data=seal(KEY, hello | {"builds": {}}), method="POST")
        with urllib.request.urlopen(req, timeout=2) as r:
            assert r.headers["Access-Control-Allow-Origin"] == "*"
            replies = [open_packet(KEY, line) for line in r.read().split(b"\n") if line]
        assert replies[0]["type"] == "hello" and replies[0]["reply"] is True
        assert pair.state == "up"
        bad = urllib.request.Request(url, data=seal("zzzzzzzzzzzz", hello), method="POST")
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(bad, timeout=2)
    finally:
        listener.close()


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_the_apps_link_pairs_with_the_computer_and_receives_a_drill(tmp_path):
    """app/pairlink.js, pairwire.js and transfer.js (in Node) against this end."""
    lib = library(tmp_path)
    logs: list[str] = []
    pair = syncpair.Pair(KEY, "host", True, tmp_path, content="c1", log=logs.append, library=lib)
    listener = syncpair.Listener(pair, host="127.0.0.1", port=0)
    try:
        proc = subprocess.Popen(
            [NODE, str(ROOT / "tests/js/pair_cli.mjs"), str(listener.port), KEY, "c1", "5"],
            stdout=subprocess.PIPE,
            text=True,
        )
        assert wait(lambda: pair.state == "up", 8), logs
        pair.pick_drill("t/seq1")
        assert wait(lambda: any(m["type"] == "ready" for m in pair.messages), 5), logs
        assert pair.offer("t/seq1")  # what the partner lacks of it: the half-time build
        out, _ = proc.communicate(timeout=20)
    finally:
        listener.close()
    got = json.loads(out.strip().splitlines()[-1])
    assert got["states"][0] == "up"
    assert {"role", "drill", "speed", "ready"} <= set(got["messages"])
    assert got["received"] == [{"id": "t/seq1-half", "files": 2}]
    assert got["refused"] == 0
    assert abs(got["offset"]) > 0  # node's clock and python's differ; it was measured


def test_codes_from_a_phone_are_read_as_the_app_writes_them():
    code = syncpair.parse_code(
        "tangosergeant://pair?a=192.168.43.1%2C10.0.0.2&p=47101&k=abcdefghjkmn"
    )
    assert code == {"addresses": ["192.168.43.1", "10.0.0.2"], "port": 47101, "key": KEY}
    assert syncpair.parse_code("192.168.1.5:47100 abcd-efgh-jkmn")["key"] == KEY
    link = syncpair.pair_link(["192.168.1.5"], 47100, KEY)
    assert syncpair.parse_code(link)["addresses"] == ["192.168.1.5"]
    with pytest.raises(ValueError):
        syncpair.parse_code("192.168.1.5:47100 short")


def test_the_command_prints_the_line_and_the_link(tmp_path, monkeypatch):
    monkeypatch.setenv("TANGO_OUT", str(tmp_path))
    result = CliRunner().invoke(
        app, ["sync", "pair", "--port", "0", "--seconds", "0.3", "--key", "abcd-efgh-jkmn"]
    )
    assert result.exit_code == 0, result.output
    assert "abcd-efgh-jkmn" in result.output
    assert "tangosergeant://pair?" in result.output
    bad = CliRunner().invoke(app, ["sync", "pair", "--join", "1.2.3.4 nope", "--seconds", "0.1"])
    assert bad.exit_code == 1


def test_the_words_a_paired_run_says_are_rendered_with_every_drill():
    """app/pairclock.js and pairsession.js speak these in a rest; compile.py renders them."""
    import re

    from tango_sergeant.compile import APP_WORDS

    said = set()
    for name in ("pairclock.js", "pairsession.js"):
        text = (ROOT / "app" / name).read_text(encoding="utf-8")
        said |= set(
            re.findall(r'export const (?:LINK_LOST|OUT_OF_STEP|PARTNER_ASKED\w*) = "([^"]+)"', text)
        )
    assert said == {"Link lost.", "Out of step. Pause and tap along.", "Partner asked. Wait."}
    assert said <= set(APP_WORDS)
