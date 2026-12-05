from pathlib import Path

import pytest

from tango_sergeant.privacy import load_denylist, scan_name, scan_text

# Assembled at runtime so this file does not trip the privacy check itself.
AT = "@"
WIN = "C:" + "\\Users"
NIX = "/ho" + "me"
MAC = "/Us" + "ers"


def reasons(text: str, terms=()) -> list[str]:
    return [f.reason for f in scan_text(text, "f", terms)]


@pytest.mark.parametrize(
    "line",
    [
        WIN + r"\someone\music.wav",
        "D:/" + WIN[3:] + "/x/file",
        "cd " + NIX + "/someone/project",
        "see " + MAC + "/someone/Desktop",
    ],
)
def test_home_paths_are_flagged(line):
    assert any("home path" in r for r in reasons(line))


@pytest.mark.parametrize(
    "line",
    [
        "out/abc/beats.json",
        "https://example.com/Users/list",
        "src/tango_sergeant/home/x.py",
    ],
)
def test_ordinary_paths_pass(line):
    assert reasons(line) == []


def test_emails():
    assert reasons("mail me at someone" + AT + "gmail.com") == ["email address"]
    assert reasons("Co-Authored-By: Bot <noreply@anthropic.com>") == []
    assert reasons("12345+user@users.noreply.github.com") == []
    assert reasons("dev@example.com") == []


def test_denylist_is_case_insensitive():
    assert reasons("Taught by SOMEBODY today", ["somebody"]) == ["denylisted term"]
    assert scan_name("notes/Somebody.yaml", ["somebody"])


def test_load_denylist_skips_comments_and_blanks(tmp_path: Path):
    path = tmp_path / "deny.txt"
    path.write_text("\ufeff# comment\n\nAlpha\n  beta  \n", encoding="utf-8")
    assert load_denylist(path) == ["alpha", "beta"]
    assert load_denylist(tmp_path / "missing.txt") == []


def test_line_numbers():
    findings = scan_text("ok\nx" + AT + "gmail.com\n", "file.txt")
    assert [(f.where, f.line) for f in findings] == [("file.txt", 2)]
