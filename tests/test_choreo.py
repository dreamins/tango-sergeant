import shutil
from pathlib import Path

import pytest
import yaml

from tango_sergeant import choreo
from tango_sergeant.choreo.load import LoadError
from tango_sergeant.choreo.sheet import describe, render_sheet

FIXTURES = Path(__file__).parent / "fixtures" / "choreo"


@pytest.fixture
def lib_dir(tmp_path: Path) -> Path:
    for name in ("figures.yaml", "drills.yaml"):
        shutil.copy(FIXTURES / name, tmp_path / name)
    return tmp_path


def edit(path: Path, change) -> None:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def errors(lib) -> list[str]:
    return [p.message for p in choreo.validate(lib) if p.level == "error"]


def test_fixture_library_is_valid(lib_dir: Path):
    lib = choreo.load_library(lib_dir)
    assert set(lib.figures) == {"walk_pair", "closing", "change"}
    assert errors(lib) == []
    assert lib.figures["closing"].counts == 4


def test_moving_the_weighted_foot_is_an_error(lib_dir: Path):
    def break_it(d):
        d["figures"]["walk_pair"]["steps"][1]["leader"]["foot"] = "LF"

    edit(lib_dir / "figures.yaml", break_it)
    msgs = errors(choreo.load_library(lib_dir))
    assert any("leader moves LF (fwd) while standing on it" in m for m in msgs)


def test_declared_end_weight_is_checked(lib_dir: Path):
    edit(
        lib_dir / "figures.yaml",
        lambda d: d["figures"]["closing"].update(end={"leader": "RF", "follower": "RF"}),
    )
    msgs = errors(choreo.load_library(lib_dir))
    assert any("leader ends with weight on LF" in m for m in msgs)


def test_figures_that_do_not_chain_are_an_error(lib_dir: Path):
    def reorder(d):
        d["sequences"]["basic"]["items"] = [{"figure": "closing"}, {"figure": "walk_pair"}]

    edit(lib_dir / "drills.yaml", reorder)
    msgs = errors(choreo.load_library(lib_dir))
    assert any("walk_pair starts with leader weight on RF" in m for m in msgs)


def test_unknown_figure_in_a_sequence(lib_dir: Path):
    edit(
        lib_dir / "drills.yaml",
        lambda d: d["sequences"]["basic"]["items"].append({"figure": "nope"}),
    )
    assert any("unknown figure 'nope'" in m for m in errors(choreo.load_library(lib_dir)))


def test_followed_by_rule(lib_dir: Path):
    def drop_change(d):
        d["sequences"]["basic"]["items"].pop()

    edit(lib_dir / "drills.yaml", drop_change)
    msgs = errors(choreo.load_library(lib_dir))
    assert any("closing must be followed by change" in m for m in msgs)


def test_end_free_rule(lib_dir: Path):
    edit(lib_dir / "drills.yaml", lambda d: d["rules"][1].update(foot="LF"))
    msgs = errors(choreo.load_library(lib_dir))
    assert any("must end with leader LF free, but leaves RF free" in m for m in msgs)


def test_schema_errors_name_the_place(lib_dir: Path):
    def bad(d):
        d["figures"]["walk_pair"]["steps"][0]["cue"]["short"] = "walk forward now please"
        d["figures"]["closing"]["steps"][0]["leader"].pop("foot")

    edit(lib_dir / "figures.yaml", bad)
    with pytest.raises(LoadError) as exc:
        choreo.load_library(lib_dir)
    text = str(exc.value)
    assert "figure walk_pair" in text and "1-2 words" in text
    assert "figure closing" in text and "needs a foot" in text


def test_expand_and_pad(lib_dir: Path):
    lib = choreo.load_library(lib_dir)
    steps = choreo.expand_sequence(lib.sequences["basic"], lib.figures)
    # 2 x walk_pair (4 counts each) + closing (4) + change (2) = 14 counts
    assert [s.start for s in steps] == [0, 2, 4, 6, 8, 9, 10, 12]
    assert steps[-1].end == 14
    assert {s.rep for s in steps if s.figure == "walk_pair"} == {0, 1}
    padded = choreo.pad_to_phrase(steps)
    assert padded[-1].end == 16
    assert [s.step.cue.short for s in padded if s.padding] == ["WAIT", "WAIT"]
    assert not any(s.verified for s in steps)


def test_hold_and_inline_items(lib_dir: Path):
    def add(d):
        d["sequences"]["basic"]["items"] += [
            {"hold": 2},
            {
                "steps": [
                    {
                        "count": "Q",
                        "leader": {"foot": "LF", "action": "change"},
                        "follower": {"foot": "RF", "action": "change"},
                        "cue": {"short": "CHANGE"},
                    }
                ]
            },
        ]

    edit(lib_dir / "drills.yaml", add)
    lib = choreo.load_library(lib_dir)
    assert errors(lib) == []
    steps = choreo.expand_sequence(lib.sequences["basic"], lib.figures)
    assert steps[-1].end == 17


def test_warnings_for_incomplete_content(lib_dir: Path):
    lib = choreo.load_library(lib_dir)
    warnings = [p for p in choreo.validate(lib) if p.level == "warning" and "closing" in p.where]
    text = " ".join(p.message for p in warnings)
    assert "no L1 call script" in text and "no reference clip" in text
    assert "explain text missing" in text and "what" not in text.split("missing:")[1].split(",")[0]


def test_sheet_lists_unverified_figures_and_escapes(lib_dir: Path):
    edit(
        lib_dir / "figures.yaml", lambda d: d["figures"]["change"].update(name="Change <in place>")
    )
    html = render_sheet(choreo.load_library(lib_dir))
    assert html.count('class="badge unverified"') == 3
    assert "Change &lt;in place&gt;" in html
    assert "Left... forward" in html


def test_describe():
    step = choreo.RoleStep(foot="LF", action="cross", cross="front", partner_side="outside-right")
    assert describe(step) == "LF cross front outside right"
    assert describe(None) == "hold"


def test_l1_lines_off_the_call_grammar_are_warned():
    lib = choreo.load_library(FIXTURES)
    problems = choreo.validate(lib)
    grammar = [p for p in problems if "call grammar" in p.message]
    assert grammar and all(p.level == "warning" for p in grammar)
    assert any("'Left... forward'" in p.message and "'Left, walk!'" in p.message for p in grammar)
    real = choreo.load_library(Path(__file__).parents[1] / "choreo")
    assert not [p for p in choreo.validate(real) if "call grammar" in p.message]


def warnings_of(lib) -> list[str]:
    return [f"{p.where}: {p.message}" for p in choreo.validate(lib) if p.level == "warning"]


def test_torso_cues_and_tips(lib_dir: Path):
    """SPEC 5: a torso cue's spoken form is at most 3 words (error); a step with one role's cue
    and not the other's, and a tip over 8 words, are warned; how_to_follow is expected on every
    figure once one figure has it."""

    def add(d):
        steps = d["figures"]["walk_pair"]["steps"]
        steps[0]["lead"] = {"short": "Chest forward", "long": "Your chest goes first"}
        steps[0]["feel"] = {"short": "He comes, back"}
        steps[1]["lead"] = {"short": "Chest forward"}
        calls = d["figures"]["walk_pair"].setdefault("calls", {})
        calls["tip"] = {"leader": "Chest first, then the foot.", "follower": "x " * 9}
        d["figures"]["walk_pair"].setdefault("explain", {})["how_to_follow"] = "Wait for him."

    edit(lib_dir / "figures.yaml", add)
    lib = choreo.load_library(lib_dir)
    step = lib.figures["walk_pair"].steps[0]
    assert step.torso("leader").short == "Chest forward"
    assert step.torso("follower").short == "He comes, back"
    msgs = warnings_of(lib)
    assert any("walk_pair step 2" in m and "'lead' without" in m for m in msgs)
    assert not any("walk_pair step 1" in m and "torso" in m for m in msgs)
    assert any("follower tip over 8 words" in m for m in msgs)
    assert any("figure closing" in m and "how_to_follow" in m for m in msgs)

    edit(
        lib_dir / "figures.yaml",
        lambda d: d["figures"]["walk_pair"]["steps"][0]["lead"].update(short="a b c d"),
    )
    with pytest.raises(LoadError, match="at most 3 words"):
        choreo.load_library(lib_dir)


def test_how_to_follow_is_not_expected_before_any_figure_has_it(lib_dir: Path):
    assert not any("how_to_follow" in m for m in warnings_of(choreo.load_library(lib_dir)))


def test_a_hidden_figure_is_kept_out_of_the_app_and_of_sequences():
    # The owner, 2026-12-13, of the tango close with a turn: "eh idk". Hidden until the
    # teacher has shown it: loaded and checked, not exported, and no sequence may use it.
    # The owner, 2026-12-16: "So for traveling ochos the LEAD goes forward with zigzag not
    # the follow." The forward ochos that travel, he walking backward, are hidden with it.
    from tango_sergeant import export
    from tango_sergeant.choreo.validate import check_systems

    lib = choreo.load_library()
    hidden = [name for name, fig in lib.figures.items() if fig.hidden]
    assert hidden == ["travelling_forward_ochos", "resolution_turn_left"]
    shown = export.figure_data(lib)["figures"]
    assert not set(hidden) & set(shown) and "resolution" in shown
    assert "travelling_back_ochos" in shown and "forward_ochos" in shown
    assert not [p for p in choreo.validate(lib) if "hidden" in p.message]
    seq = lib.sequences["seq2"]
    ref = type(seq.items[0])(figure="resolution_turn_left")
    bad = seq.model_copy(update={"items": [*seq.items, ref]})
    problems = check_systems(bad, lib)
    assert [p.level for p in problems if "is hidden" in p.message] == ["error"]


def test_anim_render_skips_a_hidden_figure_unless_named():
    # SOLVER 20.8, 5: `tango anim render` with no names makes every figure but the hidden ones;
    # named, a hidden figure is rendered.
    from tango_sergeant.cli import _render_names

    lib = choreo.load_library()
    names = _render_names(lib, None)
    hidden = ("resolution_turn_left", "travelling_forward_ochos")
    assert not set(hidden) & set(names) and "resolution" in names
    assert names == [n for n in lib.figures if n not in hidden]
    assert _render_names(lib, ["travelling_forward_ochos"]) == ["travelling_forward_ochos"]
    assert _render_names(lib, ["resolution_turn_left"]) == ["resolution_turn_left"]
