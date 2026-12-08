"""`tango anim compare`: the arms' time inside the partner, before and after a change."""

from tango_sergeant.anim.compare import arm_times, worse

OFF = [
    "  NOTE arm in time, her left: 3.73 counts more than 2 cm into the partner; deepest held "
    "0.25 counts 7.5 cm",
    "  NOTE arm in time, his right: 3.07 counts more than 2 cm into the partner; deepest held "
    "0.25 counts 3.3 cm",
    "  NOTE something else",
]


def test_the_bake_lines_are_read():
    assert arm_times(OFF) == {"her left": (3.73, 7.5), "his right": (3.07, 3.3)}


def test_worse_beyond_the_tolerance_only():
    before = arm_times(OFF)
    assert worse(before, {"her left": (2.33, 3.4), "his right": (1.23, 3.2)}) == []
    assert worse(before, {"her left": (3.80, 7.9), "his right": (3.07, 3.3)}) == []
    found = worse(before, {"her left": (3.9, 7.8), "his right": (3.07, 3.9)})
    assert found == [
        "her left: 3.90 counts into the partner, was 3.73",
        "his right: 3.9 cm held, was 3.3",
    ]
    # More time at the 2 cm line, held no deeper (SOLVER 13.6): not worse.
    assert worse(before, {"her left": (3.73, 7.5), "his right": (3.6, 3.4)}) == []
    assert worse(before, {"her left": (0.0, 0.0)}) == ["his right: not measured"]
