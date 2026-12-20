"""Reference videos: where they go, and that a bad id is refused before anything runs."""

import shutil
import subprocess

import pytest

from tango_sergeant.paths import out_dir
from tango_sergeant.reference import contact_sheet, ref_dir, video_sheet


def test_ref_dir_is_under_out_ref():
    assert ref_dir("Hc-UMQ_k-Fk") == out_dir() / "ref" / "Hc-UMQ_k-Fk"


def test_a_bad_id_is_refused():
    with pytest.raises(ValueError):
        ref_dir("../../etc")
    with pytest.raises(ValueError):
        contact_sheet("not an id", 0.0, 1.0, 1.0)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_any_video_makes_sheets(tmp_path):
    # Our own renders are sheeted the same way as a lesson video (tango anim sheet).
    clip = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x240:rate=10",
            "-t",
            "3",
            str(clip),
        ],
        check=True,
    )
    sheets = video_sheet(clip, tmp_path / "sheets", "x", 0.0, 3.0, 2.0, columns=2, rows=2)
    assert [s.name for s in sheets] == ["x_01.png", "x_02.png"]
    # From later in the video only what was asked for: no copies padding back to zero.
    sheets = video_sheet(clip, tmp_path / "sheets", "y", 1.0, 2.0, 2.0, columns=2, rows=2)
    assert [s.name for s in sheets] == ["y_01.png"]

    # A region of the frame at full resolution, for hands and the grip; a malformed one is refused.
    sheets = video_sheet(clip, tmp_path / "sheets", "z", 0.0, 1.0, 2.0, 2, 1, crop="40:30:200:150")
    assert [s.name for s in sheets] == ["z_01.png"]
    with pytest.raises(ValueError):
        video_sheet(clip, tmp_path / "sheets", "w", 0.0, 1.0, 2.0, crop="40:30:200")
