"""SOLVER 16: a figure shown with the figure that leads into it (the owner: "Cruzada lets
start with salida, call it salida + cruzada")."""

from pathlib import Path

import pytest

from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.solve import SolveError, solve_drill, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.validate import check_lead_in
from tango_sergeant.export import figure_data

LIB = load_library()
MOTION = load_motion()
APP = Path(__file__).resolve().parents[1] / "app"


def with_lead(fid: str, lead: str | None):
    fig = LIB.figures[fid].model_copy(update={"lead_in": lead})
    lib = LIB.__class__(**{**LIB.__dict__, "figures": {**LIB.figures, fid: fig}})
    return fig, lib


def test_the_cruzada_alone_begins_with_the_salida():
    fig, lib = with_lead("cruzada", "salida")
    couple = solve_figure(fig, MOTION, strict=True, lib=lib)
    salida = LIB.figures["salida"]
    entry = [s for s in couple.steps if s.kind == "entry"]
    assert [s.figure for s in entry] == ["salida"] * len(salida.steps)
    first = next(s for s in couple.steps if s.kind == "content")
    assert (first.figure, first.step_in_figure, first.land) == ("cruzada", 0, salida.counts)
    assert {s.figure for s in couple.steps if s.kind == "exit"} == {"resolution"}


def test_the_lead_in_fits_where_the_figure_starts():
    fig, lib = with_lead("cruzada", "salida")
    assert check_lead_in(fig, lib) == []


def test_a_lead_in_that_does_not_fit_is_an_error():
    fig, lib = with_lead("cruzada", "walk_in")
    assert check_lead_in(fig, lib)
    fig, lib = with_lead("cruzada", "nothing_such")
    assert "no other figure" in check_lead_in(fig, lib)[0].message
    with pytest.raises(SolveError):
        solve_figure(fig, MOTION, lib=lib)


def test_in_a_drill_the_lead_in_is_ignored():
    _, lib = with_lead("cruzada", "salida")
    seq = lib.sequences["seq1"]
    before = solve_drill(seq, LIB, MOTION, strict=False)
    after = solve_drill(seq, lib, MOTION, strict=False)
    assert [(s.figure, s.land) for s in after.steps] == [(s.figure, s.land) for s in before.steps]
    assert not any(s.kind == "entry" for s in after.steps)


def test_the_app_is_told_and_shows_the_way_in():
    _, lib = with_lead("cruzada", "salida")
    assert figure_data(lib)["figures"]["cruzada"]["lead_in"] == "salida"
    app = (APP / "app.js").read_text(encoding="utf-8")
    motion = (APP / "motion.js").read_text(encoding="utf-8")
    assert "The way in: " in app and 'step.kind === "entry"' in app
    assert 'new Set(["entry", "content", "exit"])' in motion
