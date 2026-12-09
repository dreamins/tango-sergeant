"""tango ref captions with several ids: one at a time, paced, skipping what is there, asking
again for what the host refused (Fable sent 36 in a row and 28 were refused)."""

import subprocess
from pathlib import Path

from typer.testing import CliRunner

from tango_sergeant import cli, fetch, reference

A, B, C = "aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"


def run(monkeypatch, tmp_path, answers, *args):
    monkeypatch.setattr(reference, "out_dir", lambda: tmp_path)
    slept, asked = [], []
    monkeypatch.setattr("time.sleep", slept.append)

    def fake(vid, directory):
        asked.append(vid)
        answer = answers[vid].pop(0)
        if answer == "refused":
            raise subprocess.CalledProcessError(1, "yt-dlp", "", "ERROR: Sign in to confirm")
        if answer == "none":
            raise RuntimeError(f"no captions in English or Spanish for {vid}")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "captions.en.txt").write_text("[0:00] hi\n", encoding="utf-8")
        return [directory / "captions.en.txt"]

    monkeypatch.setattr(fetch, "download_captions", fake)
    result = CliRunner().invoke(cli.app, ["ref", "captions", *args])
    return result, asked, slept


def test_refused_ones_are_asked_for_again_later(monkeypatch, tmp_path):
    answers = {A: ["ok"], B: ["refused", "ok"], C: ["ok"]}
    result, asked, slept = run(monkeypatch, tmp_path, answers, A, B, C, "--pause", "5")
    assert result.exit_code == 0, result.output
    assert asked == [A, B, C, B]
    assert slept == [5, 5, 15]  # paced, then a longer wait before asking again


def test_what_is_there_is_skipped(monkeypatch, tmp_path):
    (tmp_path / "ref" / A).mkdir(parents=True)
    (tmp_path / "ref" / A / "captions.en.txt").write_text("x", encoding="utf-8")
    result, asked, _ = run(monkeypatch, tmp_path, {B: ["ok"]}, A, B)
    assert result.exit_code == 0 and asked == [B]
    assert f"{A}: already fetched" in result.output


def test_captions_downloaded_before_are_turned_into_text_without_asking(monkeypatch, tmp_path):
    (tmp_path / "ref" / A).mkdir(parents=True)
    vtt = "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhola\n"
    (tmp_path / "ref" / A / "captions.en.vtt").write_text(vtt, encoding="utf-8")
    result, asked, _ = run(monkeypatch, tmp_path, {}, A)
    assert result.exit_code == 0 and asked == []
    assert "hola" in (tmp_path / "ref" / A / "captions.en.txt").read_text(encoding="utf-8")


def test_english_kept_when_the_spanish_is_refused(monkeypatch, tmp_path):
    def half(*args):
        out = Path(args[args.index("-o") + 1])
        out.with_name("captions.en.vtt").write_text(
            "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi\n", encoding="utf-8"
        )
        raise subprocess.CalledProcessError(1, "yt-dlp", "", "HTTP Error 429")

    monkeypatch.setattr(fetch, "_yt_dlp", half)
    files = fetch.download_captions(A, tmp_path / A)
    assert [f.name for f in files] == ["captions.en.txt"]


def test_still_refused_or_without_captions_fails_and_says_which(monkeypatch, tmp_path):
    answers = {A: ["refused"] * 3, B: ["none"]}
    result, asked, _ = run(monkeypatch, tmp_path, answers, A, B, "--retries", "2")
    assert result.exit_code != 0
    assert asked == [A, B, A, A]  # no captions at all is not asked for again
    assert A in result.output and B in result.output
