from pathlib import Path

import pytest

from tango_sergeant import tracks
from tango_sergeant.tracks import Track


def test_upsert_sorts_by_tempo_and_keeps_review_state(tmp_path: Path):
    path = tmp_path / "tracks.yaml"
    tracks.upsert(Track("bbbbbbbbbbb", "Fast", tempo=130.0), path)
    tracks.upsert(Track("aaaaaaaaaaa", "Slow", tempo=110.0), path)
    tracks.set_status("bbbbbbbbbbb", "approved", path)

    loaded = tracks.load(path)
    assert [t.title for t in loaded] == ["Slow", "Fast"]

    # Re-analysis updates measurements but not the owner's verdict or notes.
    entry = tracks.load(path)[1]
    entry.notes = "great for walks"
    tracks.save([tracks.load(path)[0], entry], path)
    tracks.upsert(Track("bbbbbbbbbbb", "Fast", tempo=128.0, warnings=["x"]), path)
    updated = {t.id: t for t in tracks.load(path)}["bbbbbbbbbbb"]
    assert (updated.status, updated.notes, updated.tempo, updated.warnings) == (
        "approved",
        "great for walks",
        128.0,
        ["x"],
    )


def test_unicode_titles_round_trip(tmp_path: Path):
    path = tmp_path / "tracks.yaml"
    tracks.upsert(Track("ccccccccccc", "Bahía Blanca", tempo=111.1), path)
    assert "Bahía Blanca" in path.read_text(encoding="utf-8")
    assert tracks.load(path)[0].title == "Bahía Blanca"


def test_set_status_errors(tmp_path: Path):
    path = tmp_path / "tracks.yaml"
    with pytest.raises(KeyError):
        tracks.set_status("ddddddddddd", "approved", path)
    tracks.upsert(Track("ddddddddddd", "X"), path)
    with pytest.raises(ValueError):
        tracks.set_status("ddddddddddd", "maybe", path)  # type: ignore[arg-type]
