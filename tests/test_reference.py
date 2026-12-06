"""Reference videos: where they go, and that a bad id is refused before anything runs."""

import pytest

from tango_sergeant.paths import out_dir
from tango_sergeant.reference import contact_sheet, ref_dir


def test_ref_dir_is_under_out_ref():
    assert ref_dir("Hc-UMQ_k-Fk") == out_dir() / "ref" / "Hc-UMQ_k-Fk"


def test_a_bad_id_is_refused():
    with pytest.raises(ValueError):
        ref_dir("../../etc")
    with pytest.raises(ValueError):
        contact_sheet("not an id", 0.0, 1.0, 1.0)
