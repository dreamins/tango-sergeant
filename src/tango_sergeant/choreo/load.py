"""Load ``figures.yaml`` and ``drills.yaml`` into a validated library."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml
from pydantic import ValidationError

from ..paths import choreo_dir
from .model import Figure, Rule, Sequence

FIGURES = "figures.yaml"
DRILLS = "drills.yaml"


class LoadError(Exception):
    """A choreography file is missing, malformed or fails the schema."""


@dataclass
class Library:
    figures: dict[str, Figure] = field(default_factory=dict)
    sequences: dict[str, Sequence] = field(default_factory=dict)
    rules: list[Rule] = field(default_factory=list)


def _read(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise LoadError(f"{path.as_posix()}: not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise LoadError(f"{path.as_posix()}: expected a mapping at the top level")
    return data


def _format(exc: ValidationError, where: str) -> str:
    lines = [f"{where}:"]
    for err in exc.errors():
        loc = ".".join(str(p) for p in err["loc"])
        lines.append(f"  {loc}: {err['msg']}")
    return "\n".join(lines)


def load_library(directory: Path | None = None) -> Library:
    """Read the figure library and sequences; raise ``LoadError`` with every schema error."""
    directory = directory or choreo_dir()
    figures_raw = _read(directory / FIGURES).get("figures", {}) or {}
    drills = _read(directory / DRILLS)
    errors: list[str] = []
    library = Library()

    for fid, body in figures_raw.items():
        try:
            library.figures[fid] = Figure.model_validate({**(body or {}), "id": fid})
        except ValidationError as exc:
            errors.append(_format(exc, f"{FIGURES} figure {fid}"))
    for sid, body in (drills.get("sequences", {}) or {}).items():
        try:
            library.sequences[sid] = Sequence.model_validate({**(body or {}), "id": sid})
        except ValidationError as exc:
            errors.append(_format(exc, f"{DRILLS} sequence {sid}"))
    for i, body in enumerate(drills.get("rules", []) or []):
        try:
            library.rules.append(Rule.model_validate(body))
        except ValidationError as exc:
            errors.append(_format(exc, f"{DRILLS} rule {i + 1}"))

    if errors:
        raise LoadError("\n".join(errors))
    return library
