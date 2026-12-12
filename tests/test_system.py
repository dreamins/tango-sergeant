"""P25, SPEC section 5: parallel and cross system, worked out from the feet and checked."""

from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import Figure, Sequence
from tango_sergeant.choreo.sheet import render_sheet
from tango_sergeant.choreo.validate import check_figure, check_systems, feet_system
from tango_sergeant.export import figure_data

LIB = load_library()


def figure(steps, start=("LF", "RF"), **extra) -> Figure:
    def step(lead, foll):
        return {
            "count": "S",
            "cue": {"short": "step"},
            "leader": {"foot": lead[0], "action": lead[1]} if lead else None,
            "follower": {"foot": foll[0], "action": foll[1]} if foll else None,
        }

    return Figure.model_validate(
        {
            "name": "test",
            "start": {"leader": start[0], "follower": start[1]},
            "steps": [step(a, b) for a, b in steps],
            **extra,
        }
    )


WALK = [(("RF", "fwd"), ("LF", "back")), (("LF", "fwd"), ("RF", "back"))]
# He changes weight in place, then she steps alone: the feet are the same for a while.
SOLO = [(("RF", "close"), None), (None, ("LF", "back"))]


def system_errors(fig):
    return [p for p in check_figure(fig) if p.level == "error" and "system" in p.message]


def test_walking_together_is_parallel():
    assert feet_system(figure(WALK)) == "parallel"
    assert system_errors(figure(WALK)) == []


def test_the_same_foot_throughout_is_cross():
    cross = figure([(("RF", "fwd"), ("RF", "back"))], start=("LF", "LF"))
    assert feet_system(cross) == "cross"


def test_one_stepping_alone_in_the_middle_is_parallel_solo():
    fig = figure(SOLO)
    assert feet_system(fig) == "parallel-solo"
    assert system_errors(fig)  # declared parallel by default: an error
    assert system_errors(figure(SOLO, system="parallel-solo")) == []


def test_a_figure_that_ends_in_cross_is_an_error():
    fig = figure([(("RF", "close"), None)])
    assert feet_system(fig) is None
    assert "does not start and end in parallel" in system_errors(fig)[0].message


def test_the_library_is_parallel_but_for_those_where_she_steps_alone():
    solo = {fid for fid, f in LIB.figures.items() if feet_system(f) == "parallel-solo"}
    # The forward ochos left this set on 2026-12-11: he changes weight with each of her steps.
    assert solo == {
        "cadencia_right_turn",
        "molinete_left",
        "molinete_right",
    }
    assert all(feet_system(f) != "cross" for f in LIB.figures.values())


def test_a_cross_figure_next_to_a_parallel_one_is_an_error():
    cross = figure([(("RF", "fwd"), ("RF", "back"))], start=("LF", "LF"), system="cross")
    lib = LIB.__class__(**{**LIB.__dict__, "figures": {**LIB.figures, "x_cross": cross}})
    seq = Sequence.model_validate(
        {
            "start": {"leader": "LF", "follower": "RF"},
            "items": [{"figure": "walk_in"}, {"figure": "x_cross"}],
        }
    ).model_copy(update={"id": "t"})
    problems = check_systems(seq, lib)
    assert problems and "no figure between them changes the system" in problems[0].message


def test_the_app_and_the_sheet_name_the_system():
    data = figure_data(LIB)
    assert data["figures"]["cruzada"]["system_line"] == "Parallel system"
    assert all(s.get("system_line") == "Parallel system" for s in data["sequences"].values())
    assert "Parallel system" in render_sheet(LIB, include_verified=True)


def test_the_app_has_a_system_switch_and_cross_says_it_is_not_there_yet():
    """The owner, 2026-12-08: a parallel/cross switch; cross says it is not implemented."""
    from pathlib import Path

    app = Path(__file__).parents[1] / "app"
    html = (app / "index.html").read_text(encoding="utf-8")
    js = (app / "app.js").read_text(encoding="utf-8")
    assert 'id="system"' in html and 'id="system-switch"' in html
    assert "not implemented yet" in html and "Cross system is not implemented yet" in js
    assert 'setSystem("parallel")' in js  # opens on parallel
