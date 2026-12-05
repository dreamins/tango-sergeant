"""Persona definitions from ``choreo/personas.yaml``: voice, language and prosody per cue kind."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

import yaml

from ..paths import choreo_dir
from .dsp import Prosody

Kind = Literal["call", "call_relaxed", "count", "count_relaxed", "announce", "line", "explain"]
KINDS: tuple[str, ...] = (
    "call",
    "call_relaxed",
    "count",
    "count_relaxed",
    "announce",
    "line",
    "explain",
)

# Used when personas.yaml gives nothing for a kind.
BUILTIN: dict[str, Prosody] = {
    # "call"/"count" are the fast versions used only where a slot is tight; the app prefers the
    # relaxed versions whenever they fit (always in half time).
    "call": Prosody(speed=1.15, drive=0.3, compress=2.5, peak_db=-1.0),
    "call_relaxed": Prosody(speed=1.0, drive=0.3, compress=2.5, peak_db=-1.0),
    "count": Prosody(speed=1.2, drive=0.2, compress=2.0, peak_db=-1.5),
    "count_relaxed": Prosody(speed=1.05, drive=0.2, compress=2.0, peak_db=-1.5),
    "announce": Prosody(speed=1.0, drive=0.2, compress=2.0, peak_db=-2.0),
    "line": Prosody(speed=0.95, drive=0.1, compress=1.8, peak_db=-3.0),
    "explain": Prosody(speed=1.0, drive=0.0, compress=1.5, peak_db=-4.0),
}


@dataclass(frozen=True)
class Persona:
    id: str
    name: str
    voice: str
    lang: str = "en-us"
    description: str = ""
    prosody: dict[str, Prosody] = field(default_factory=dict)
    lines: dict[str, list[str]] = field(default_factory=dict)  # line bank per category

    def for_kind(self, kind: str) -> Prosody:
        if kind not in KINDS:
            raise ValueError(f"unknown cue kind {kind!r}; one of {', '.join(KINDS)}")
        return self.prosody.get(kind, BUILTIN[kind])


def personas_path() -> Path:
    return choreo_dir() / "personas.yaml"


def load_personas(path: Path | None = None) -> dict[str, Persona]:
    path = path or personas_path()
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    defaults = {
        k: {**BUILTIN[k].to_dict(), **(v or {})} for k, v in (data.get("defaults") or {}).items()
    }
    out: dict[str, Persona] = {}
    for pid, body in (data.get("personas") or {}).items():
        prosody: dict[str, Prosody] = {}
        for kind in KINDS:
            merged = {**BUILTIN[kind].to_dict(), **defaults.get(kind, {})}
            merged.update((body.get("prosody") or {}).get(kind) or {})
            prosody[kind] = Prosody(**merged)
        out[pid] = Persona(
            id=pid,
            name=body.get("name", pid),
            voice=body["voice"],
            lang=body.get("lang", "en-us"),
            description=body.get("description", ""),
            prosody=prosody,
            lines={k: list(v or []) for k, v in (body.get("lines") or {}).items()},
        )
    return out
