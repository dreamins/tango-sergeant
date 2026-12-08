"""tango ref channel: a lesson channel's uploads, to find its lessons on a figure."""

import json
import subprocess

import pytest

from tango_sergeant import fetch

CHANNEL = "UC" + "a" * 22


def test_a_channel_is_named_by_its_id_or_its_handle():
    assert fetch.channel_url(CHANNEL) == f"https://www.youtube.com/channel/{CHANNEL}"
    assert fetch.channel_url("@SomeSchool") == "https://www.youtube.com/@SomeSchool"


@pytest.mark.parametrize("bad", ["", "UCshort", "https://evil.example/x", "@a b", "--exec=x"])
def test_anything_else_is_refused(bad):
    with pytest.raises(ValueError):
        fetch.channel_url(bad)


def test_videos_and_shorts_are_listed_once(monkeypatch):
    pages = {
        "videos": [{"id": "aaaaaaaaaaa", "title": "Salida", "duration": 300}],
        "shorts": [
            {"id": "bbbbbbbbbbb", "title": "Ocho tip", "duration": None},
            {"id": "aaaaaaaaaaa", "title": "Salida", "duration": 300},
        ],
    }

    def fake(*args):
        tab = args[-1].rsplit("/", 1)[1]
        out = json.dumps({"entries": pages[tab]})
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(fetch, "_yt_dlp", fake)
    videos = fetch.channel_videos(CHANNEL)
    assert [v.id for v in videos] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]


def test_a_channel_without_shorts_still_lists_its_videos(monkeypatch):
    def fake(*args):
        if args[-1].endswith("/shorts"):
            raise subprocess.CalledProcessError(1, args, "", "no tab")
        out = json.dumps({"entries": [{"id": "aaaaaaaaaaa", "title": "Walk"}]})
        return subprocess.CompletedProcess(args, 0, out, "")

    monkeypatch.setattr(fetch, "_yt_dlp", fake)
    assert [v.title for v in fetch.channel_videos("@SomeSchool")] == ["Walk"]
