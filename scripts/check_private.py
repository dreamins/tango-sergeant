"""Fail if files or a commit message contain personal or machine-specific strings.

Usage:
  python scripts/check_private.py                 # every tracked or addable file
  python scripts/check_private.py --message FILE  # a commit message (commit-msg hook)
  python scripts/check_private.py --authors REV   # author/committer emails in REV (CI)
  python scripts/check_private.py --history       # every file version, message and author ever
                                                  # committed (before making the repo public)

Terms in local/denylist.txt (gitignored, one per line) are blocked too.
Runs without third-party dependencies so it also works in a bare CI step.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from tango_sergeant.privacy import (  # noqa: E402
    ALLOWED_EMAIL,
    Finding,
    load_denylist,
    scan_name,
    scan_text,
)

DENYLIST = Path("local/denylist.txt")
GITHUB_NOREPLY = re.compile(r"^(?:\d+\+)?([\w-]+)@users\.noreply\.github\.com$", re.IGNORECASE)


def git(*args: str) -> str:
    return subprocess.run(
        ["git", *args], capture_output=True, text=True, encoding="utf-8", check=True
    ).stdout


def check_files(terms: list[str]) -> list[Finding]:
    found: list[Finding] = []
    for name in git("ls-files", "--cached", "--others", "--exclude-standard").splitlines():
        path = Path(name)
        found.extend(scan_name(name, terms))
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue
        found.extend(scan_text(text, name, terms))
    return found


def check_message(path: Path, terms: list[str]) -> list[Finding]:
    return scan_text(path.read_text(encoding="utf-8"), "commit message", terms)


def github_login(email: str) -> str | None:
    match = GITHUB_NOREPLY.match(email)
    return match.group(1).lower() if match else None


def check_authors(rev: str, terms: list[str]) -> list[Finding]:
    """Emails must be noreply addresses; names must not contain denylisted terms.

    The GitHub login inside a commit's own noreply address is exempt: commits
    attributed to an account necessarily carry its public handle.
    """
    found: list[Finding] = []
    for line in git("log", "--format=%h%x00%an%x00%ae%x00%cn%x00%ce", rev).splitlines():
        commit, author, author_email, committer, committer_email = line.split("\0")
        for email in (author_email, committer_email):
            if not ALLOWED_EMAIL.match(email):
                found.append(Finding(f"commit {commit}", 0, f"non-noreply email {email}"))
        logins = {github_login(author_email), github_login(committer_email)}
        allowed = [t for t in terms if t not in logins]
        found.extend(scan_text(f"{author}\n{committer}", f"commit {commit} name", allowed))
    return found


def check_history(terms: list[str]) -> list[Finding]:
    """Everything a public repository would show: every version of every file on every branch,
    every commit message and every author and committer."""
    found = check_authors("--all", terms)
    for line in git("log", "--all", "--format=%h%x00%B%x01").split("\x01"):
        if "\0" in line:
            commit, message = line.strip("\n").split("\0", 1)
            found.extend(scan_text(message, f"commit {commit} message", terms))
    seen: set[str] = set()
    for line in git("rev-list", "--all", "--objects").splitlines():
        sha, _, name = line.partition(" ")
        if not name:
            continue  # a commit or a root tree
        found.extend(scan_name(name, terms))
        if sha in seen:
            continue
        seen.add(sha)
        kind = git("cat-file", "-t", sha).strip()
        if kind != "blob":
            continue
        data = subprocess.run(
            ["git", "cat-file", "blob", sha], capture_output=True, check=True
        ).stdout
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            continue
        found.extend(scan_text(text, f"{name} ({sha[:8]})", terms))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--message", type=Path, help="commit message file to check")
    group.add_argument("--authors", metavar="REV", help="revision range whose metadata to check")
    group.add_argument("--history", action="store_true", help="all history, before going public")
    args = parser.parse_args()

    terms = load_denylist(DENYLIST)
    if args.message:
        found = check_message(args.message, terms)
    elif args.history:
        found = check_history(terms)
    elif args.authors:
        found = check_authors(args.authors, terms)
    else:
        found = check_files(terms)

    for finding in found:
        print(finding, file=sys.stderr)
    if found:
        print(f"{len(found)} privacy problem(s) found", file=sys.stderr)
        return 1
    print(f"privacy check passed ({len(terms)} denylist terms)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
