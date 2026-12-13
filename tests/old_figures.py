"""Figures as they stood before the owner's corrections of 2026-12-13, for mechanism tests."""

import dataclasses
from pathlib import Path

import yaml

from tango_sergeant.choreo.model import Figure

PATH = Path(__file__).parent / "fixtures" / "figures_2026_12_12.yaml"


def old_library(lib):
    """`lib` with the fixture's figures in place of today's (see the file's header)."""
    figures = dict(lib.figures)
    for name, data in yaml.safe_load(PATH.read_text(encoding="utf-8"))["figures"].items():
        figures[name] = Figure.model_validate({**data, "id": name})
    return dataclasses.replace(lib, figures=figures)
