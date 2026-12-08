"""`--set`: try a motion value without editing motion.yaml."""

import pytest
import typer

from tango_sergeant.anim.params import load_motion
from tango_sergeant.cli import _with

MOTION = load_motion()


def test_a_value_is_set_and_validated():
    tried = _with(MOTION, ["steps.stride.S=0.45", "hips.reach_support=0.97"])
    assert tried.steps.stride["S"] == 0.45 and tried.steps.stride["Q"] == MOTION.steps.stride["Q"]
    assert tried.hips.reach_support == 0.97
    arm = _with(MOTION, ["embrace.her_left.elbow_up=-0.1"])
    assert arm.embrace.her_left.elbow_up == -0.1
    assert MOTION.steps.stride["S"] != 0.45  # the loaded values are left alone
    assert _with(MOTION, None) is MOTION


@pytest.mark.parametrize(
    "item", ["steps.strid=1", "steps.stride.S", "nothing.here=1", "embrace.her_left.elbow_up=high"]
)
def test_a_bad_value_is_refused(item):
    with pytest.raises(typer.Exit):
        _with(MOTION, [item])
