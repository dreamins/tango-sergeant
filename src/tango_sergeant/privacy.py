"""Detect personal or machine-specific strings before they are committed.

Flags home-directory paths, email addresses (noreply and example addresses
are allowed) and any term from a local denylist (case-insensitive).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

PATTERNS: dict[str, re.Pattern[str]] = {
    "windows home path": re.compile(r"\b[A-Za-z]:[\\/]+Users[\\/]+\w", re.IGNORECASE),
    "unix home path": re.compile(r"(?<![\w.])/(?:home|Users)/\w"),
    "email address": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
}
ALLOWED_EMAIL = re.compile(
    r"^(?:noreply@[\w.-]+|[\w.+-]+@users\.noreply\.github\.com|[\w.+-]+@example\.(?:com|org|net))$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    where: str
    line: int
    reason: str

    def __str__(self) -> str:
        return (
            f"{self.where}:{self.line}: {self.reason}"
            if self.line
            else f"{self.where}: {self.reason}"
        )


def load_denylist(path: Path) -> list[str]:
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    return [s.strip().lower() for s in lines if s.strip() and not s.lstrip().startswith("#")]


def scan_text(text: str, where: str, denylist: Iterable[str] = ()) -> list[Finding]:
    terms = list(denylist)
    found: list[Finding] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for label, pattern in PATTERNS.items():
            for match in pattern.finditer(line):
                if label == "email address" and ALLOWED_EMAIL.match(match.group(0)):
                    continue
                found.append(Finding(where, number, label))
                break
        lowered = line.lower()
        found.extend(Finding(where, number, "denylisted term") for t in terms if t in lowered)
    return found


def scan_name(name: str, denylist: Iterable[str]) -> list[Finding]:
    lowered = name.lower()
    return [Finding(name, 0, "denylisted term in file name") for t in denylist if t in lowered]
