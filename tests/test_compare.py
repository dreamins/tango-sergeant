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


def test_the_lines_of_the_one_measure_are_read():
    lines = [
        "  NOTE contact her left arm: deepest 8.8 cm (forearm 100% in the partner's right "
        "upper arm, count 4.80); 1.25 counts over 2 cm, held 0.25 counts 6.1 cm",
        "  NOTE contact his right arm: deepest 1.0 cm (upper arm 40% in the partner's body, "
        "count 2.00); 0.00 counts over 2 cm, held 0.25 counts 0.4 cm",
    ]
    assert arm_times(lines) == {"her left": (1.25, 6.1), "his right": (0.0, 0.4)}
