"""`tango sync peer` (SPEC 11, "Clock"; P18 item 3a): the computer's end of the clock exchange.

A client here speaks the phones' protocol (ClockLink.java, app/clocklink.js) over UDP and HTTP.
"""

from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from typer.testing import CliRunner

from tango_sergeant import syncpeer
from tango_sergeant.cli import app
from tango_sergeant.syncpeer import Sample, exchange_stats, open_packet, seal, verdict

FIXTURE = Path(__file__).parent / "js" / "clock_samples.json"
KEY = "abcdefghjkmn"


def client(port: int, key: str = KEY, count: int = 40, run: int = 7) -> tuple[list[Sample], int]:
    """The phone's side: `count` round trips over UDP, each carrying the one before."""
    samples: list[Sample] = []
    lost = 0
    prev = None
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.5)
        for seq in range(1, count + 1):
            message = {"v": 1, "type": "clock", "run": run, "seq": seq}
            if prev:
                message["prev"] = prev
            t1 = syncpeer.now_us()
            message["t1"] = t1
            sock.sendto(seal(key, message), ("127.0.0.1", port))
            try:
                data, _ = sock.recvfrom(4096)
            except TimeoutError:
                lost += 1
                prev = None
                continue
            t4 = syncpeer.now_us()
            reply = open_packet(key, data)
            assert reply is not None and reply["seq"] == seq and reply["t1"] == t1
            prev = {"seq": seq, "t1": t1, "t2": reply["t2"], "t3": reply["t3"], "t4": t4}
            samples.append(Sample(**prev))
        if prev:
            sock.sendto(
                seal(key, {"v": 1, "type": "report", "run": run, "prev": prev}), ("127.0.0.1", port)
            )
    return samples, lost


@pytest.fixture
def peer():
    lines: list[str] = []
    p = syncpeer.Peer(KEY, log=lines.append)
    running = syncpeer.Running(p, host="127.0.0.1", port=0)
    p.lines = lines
    yield p, running.port
    running.close()


def test_forty_round_trips_on_one_clock(peer):
    p, port = peer
    samples, lost = client(port)
    assert lost == 0 and len(samples) == 40
    stats = exchange_stats(samples)
    assert abs(stats["offset"]) < 2.0  # both ends stamp the same computer's clock
    assert stats["least"] < 30 and verdict(stats) == ""
    time.sleep(0.6)
    p.flush()
    assert len(p.finished) == 1 and p.finished[0]["n"] == 40  # 39 carried along, 1 reported
    assert "40 round trips" in p.lines[0] and "pass" in p.lines[0]


def test_a_wrong_key_is_dropped(peer):
    p, port = peer
    samples, lost = client(port, key="zzzzzzzzzzzz", count=3)
    assert samples == [] and lost == 3
    assert p.bad == 3


def test_the_http_variant_answers_the_same_packets(peer):
    p, port = peer
    t1 = syncpeer.now_us()
    body = seal(KEY, {"v": 1, "type": "clock", "run": 9, "seq": 1, "t1": t1})
    req = urllib.request.Request(f"http://127.0.0.1:{port}/clock", data=body, method="POST")
    with urllib.request.urlopen(req, timeout=2) as r:
        assert r.headers["Access-Control-Allow-Origin"] == "*"
        reply = open_packet(KEY, r.read())
    assert reply["seq"] == 1 and reply["t1"] == t1 and reply["t3"] >= reply["t2"] >= t1
    bad = urllib.request.Request(
        f"http://127.0.0.1:{port}/clock", data=seal("zzzzzzzzzzzz", {"seq": 1}), method="POST"
    )
    with pytest.raises(urllib.error.HTTPError):
        urllib.request.urlopen(bad, timeout=2)
    report = {
        "v": 1,
        "type": "report",
        "run": 9,
        "prev": {"seq": 1, "t1": 1, "t2": 2, "t3": 3, "t4": 4},
    }
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/clock", data=seal(KEY, report), method="POST"
    )
    with urllib.request.urlopen(req, timeout=2) as r:
        assert r.status == 204  # taken, nothing to answer


def test_pairing_refuses_a_slow_link():
    """A peer that holds every answer 35 ms: the least round trip is over 30 ms."""
    p = syncpeer.Peer(KEY, delay_ms=35, log=lambda _: None)
    running = syncpeer.Running(p, host="127.0.0.1", port=0)
    try:
        samples, _ = client(running.port, count=10)
    finally:
        running.close()
    assert "least round trip" in verdict(exchange_stats(samples))


def test_the_stats_match_the_apps_on_the_same_round_trips():
    doc = json.loads(FIXTURE.read_text(encoding="utf-8"))
    stats = exchange_stats([Sample(**s) for s in doc["samples"]])
    for k, v in doc["stats"].items():
        assert stats[k] == pytest.approx(v, abs=1e-6)
    d = syncpeer.drift([tuple(x) for x in doc["points"]])
    assert d["rate_ppm"] == pytest.approx(doc["drift"]["rate_ppm"], abs=1e-6)
    assert d["rate_ppm"] == pytest.approx(12.0, abs=0.2)  # the slope the points were made with


def test_keys_are_typed_as_printed():
    key = syncpeer.new_key()
    assert len(key) == 12 and set(key) <= set(syncpeer.KEY_ALPHABET)
    assert syncpeer.clean_key(syncpeer.show_key(key).upper()) == key


def test_the_command_prints_what_to_type():
    result = CliRunner().invoke(
        app, ["sync", "peer", "--port", "0", "--seconds", "0.3", "--key", "abcd-efgh-jkmn"]
    )
    assert result.exit_code == 0, result.output
    assert "abcd-efgh-jkmn" in result.output
    bad = CliRunner().invoke(
        app, ["sync", "peer", "--port", "0", "--seconds", "0.1", "--key", "short"]
    )
    assert bad.exit_code == 1


def test_the_manifest_has_the_hotspot_permissions_and_no_microphone():
    """SPEC 11 (P18 item 9): the hotspot's permissions and no others; the microphone is not used."""
    manifest = (
        Path(__file__).parents[1] / "mobile/android/app/src/main/AndroidManifest.xml"
    ).read_text(encoding="utf-8")
    asked = set(
        re.findall(r'uses-permission\s+android:name="android\.permission\.(\w+)"', manifest)
    )
    assert asked == {
        "INTERNET",
        "FOREGROUND_SERVICE",
        "FOREGROUND_SERVICE_MEDIA_PLAYBACK",
        "POST_NOTIFICATIONS",
        "ACCESS_WIFI_STATE",
        "CHANGE_WIFI_STATE",
        "NEARBY_WIFI_DEVICES",
        "ACCESS_FINE_LOCATION",
        "ACCESS_COARSE_LOCATION",
        "CHANGE_NETWORK_STATE",  # the joiner's dialog to join the app hotspot (stage B)
    }
    assert "RECORD_AUDIO" not in manifest
    assert "CAMERA" not in manifest  # the QR code is read by the phone's own camera app
    assert 'usesPermissionFlags="neverForLocation"' in manifest
    for location in ("ACCESS_FINE_LOCATION", "ACCESS_COARSE_LOCATION"):
        assert re.search(rf'{location}"\s+android:maxSdkVersion="32"', manifest)
    # Those permissions imply hardware that Play would then require; none of it is needed.
    for feature in ("location", "location.gps", "location.network", "wifi"):
        assert re.search(
            rf'uses-feature\s+android:name="android\.hardware\.{re.escape(feature)}"'
            r'\s+android:required="false"',
            manifest,
        )
    assert not re.search(r'uses-feature[^>]*required="true"', manifest)
