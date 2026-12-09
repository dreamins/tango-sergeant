"""SPEC 11, "The sequence card": what the export gives the card, and the card in the page."""

from pathlib import Path

from tango_sergeant.choreo import expand_sequence, load_library
from tango_sergeant.export import figure_data

LIB = load_library()
APP = Path(__file__).resolve().parents[1] / "app"


def test_every_sequence_lists_its_items_with_the_steps_each_takes():
    data = figure_data(LIB)
    for sid, seq in LIB.sequences.items():
        card = data["sequences"][sid]
        # the app maps the bake's steps to the items by these counts: they must add up
        assert sum(i["steps"] for i in card["items"]) == len(expand_sequence(seq, LIB.figures))
        assert card["notes"] == seq.notes
        assert card["counts"] == sum(s.counts for s in expand_sequence(seq, LIB.figures))
        assert card["phrases"] * 8 >= card["counts"] > (card["phrases"] - 1) * 8
        assert all("note" in i for i in card["items"])


def test_a_repeated_item_and_a_hold_are_one_item_each():
    data = figure_data(LIB)
    hes = next(i for i in data["sequences"]["seq2"]["items"] if i.get("figure") == "hesitation")
    assert hes["reps"] == 2 and hes["steps"] == 2 * len(LIB.figures["hesitation"].steps)
    hold = next(i for i in data["sequences"]["seq1"]["items"] if "hold" in i)
    assert hold == {"hold": 2, "steps": 2, "note": hold["note"]}


def test_a_sequence_is_checked_only_when_it_and_all_its_figures_are():
    data = figure_data(LIB)
    for sid, seq in LIB.sequences.items():
        used = {i.figure for i in seq.items if hasattr(i, "figure")}
        expected = seq.verified and all(LIB.figures[f].verified for f in used)
        assert data["sequences"][sid]["verified"] is expected


def test_each_step_carries_both_roles_l1_lines():
    step = figure_data(LIB)["figures"]["cadencia_in_place"]["steps"][0]
    assert step["l1"]["leader"] == LIB.figures["cadencia_in_place"].calls.l1[0]
    assert step["l1"]["follower"]  # generated from her own feet, never the leader's line
    assert step["l1"]["follower"] != step["l1"]["leader"]


def test_the_page_has_the_sequence_card_and_the_glossary_tabs():
    html = (APP / "index.html").read_text(encoding="utf-8")
    js = (APP / "app.js").read_text(encoding="utf-8")
    for id_ in ("glossary-tabs", "sequence-list", "sequence", "seq-3d", "seq-chips", "seq-steps"):
        assert f'id="{id_}"' in html
    assert 'id="seq-copy"' in html and 'id="explain-copy"' in html  # Copy a note on both cards
    assert "<summary>From the notes</summary>" in html
    assert 'from "./sequence.js"' in js
    # "Drill this" is absent in the preview, not greyed
    assert '$("seq-drill").hidden = preview ||' in js
    # a reload onto a new build comes back to the sequence, and keeps a link not yet opened
    assert "#sequence=${encodeURIComponent(seqCard.id)}" in js
    assert 'here === "#" && location.hash ? location.hash' in js
