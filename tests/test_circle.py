"""SOLVER 20.11: her circle round him in the molinetes (items 5, 7, 8 and 9)."""

import numpy as np
import pytest

from before_item5 import library
from tango_sergeant.anim.checks import check, her_circle
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import sample
from tango_sergeant.anim.solve import refit_places, solve_drill, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.cli import _with_steps
from test_reach import RIG

MOTION = load_motion()
LIB = load_library()
BEFORE = library()  # the molinetes as before SOLVER 20.11 item 5


def refitted(name: str, steps: list[str], motion=MOTION):
    """The figure with ``steps`` and her places refitted (`tango anim check --refit`)."""
    lib = _with_steps(BEFORE, steps)
    couple = solve_figure(lib.figures[name], motion, strict=False, lib=lib)
    fits = [
        f"{f}.{i}.follower.place={{x: {x:.4f}, y: {y:.4f}}}"
        for f, i, (x, y), _ in refit_places(couple)
    ]
    lib = _with_steps(BEFORE, steps + fits)
    return solve_figure(lib.figures[name], motion, strict=False, lib=lib)


def test_her_foot_round_a_larger_circle_is_within_check_6():
    # Item 7: 5.0 m/s (was 4.0). With 18 cm of opening through the turn her right foot swings
    # 84 cm from behind to ahead at 4.59 m/s, as the giro lesson's; it passes. The same swing
    # a sixth quicker, 5.3 m/s (a foot that is thrown), fails.
    assert MOTION.checks.max_foot_speed == 5.0
    couple = refitted("molinete_right", ["molinete_right.0.leader.open=0.18"])
    report = check(couple, sample(couple, MOTION), MOTION)
    speed = report.metrics["follower.foot_speed"]
    assert 4.4 < speed < 5.0
    assert not [f for f in report.failures if f.startswith("6 smoothness: follower")]
    quicker = MOTION.model_copy(
        update={
            "checks": MOTION.checks.model_copy(
                update={"count_seconds": MOTION.checks.count_seconds * speed / 5.3}
            )
        }
    )
    report = check(couple, sample(couple, quicker), quicker)
    assert report.metrics["follower.foot_speed"] == pytest.approx(5.3, abs=0.01)
    assert [f for f in report.failures if f.startswith("6 smoothness: follower")]


@pytest.mark.parametrize(
    "name",
    [
        "molinete_right",
        pytest.param(
            "molinete_left",
            marks=pytest.mark.xfail(
                strict=True,
                reason="SOLVER 20.11, item 5: eight steps round a leader who stays in one "
                "place; 48 and 36 cm at check 5's 56 cm of pelvises",
            ),
        ),
    ],
)
def test_her_circle_is_the_lessons(name):
    # Item 8: her feet at least 50 cm from his pelvis and 42 apart in the mean, her pelvis
    # 300 cm round him (before item 5 about 37, 31 and 240). Item 5, 2026-12-14: the right
    # molinete 52.0, 42.5 and 316 on the default sizes; the left 48.2, 36.4 and 345.
    couple = solve_figure(LIB.figures[name], MOTION, strict=False, lib=LIB)
    circle = her_circle(couple, sample(couple, MOTION))
    assert circle["circle_from_him"] >= 0.50
    assert circle["circle_apart"] >= 0.42
    assert circle["circle_path"] >= 3.00


def test_a_peel_is_let_go_at_a_rate():
    # SOLVER 20.11, item 9: her trailing left foot in molinete_right let go of its peel in one
    # anim sample at 10.40 (pitch -63 to -19, its yaw 24 degrees): the bake's foot turned 50
    # degrees, over the release gate's 45. Now, off the floor, a foot's pitch comes back and its
    # yaw turns at most 20 degrees an anim sample, and its heel comes down only with its ball
    # 3 cm off the floor (until the peel is let go; its landing is as written).
    from tango_sergeant.anim.pose import TOE_CLEAR

    for motion in (MOTION, RIG):
        for name in ("molinete_right", "molinete_left", "turns1"):
            if name in LIB.sequences:
                couple = solve_drill(LIB.sequences[name], LIB, motion, strict=False)
            else:
                couple = solve_figure(LIB.figures[name], motion, strict=False, lib=LIB)
            poses = sample(couple, motion)
            step = motion.samples_per_count // 15  # an anim sample
            foll = poses.follower
            for foot in ("LF", "RF"):
                free = ~foll.contact[foot]
                pitch = np.degrees(foll.pitch[foot])
                yaw = np.degrees(foll.foot_yaw[foot])
                for k in range(step, len(poses.u)):
                    if not (free[k] and free[k - step]):
                        continue
                    assert abs(yaw[k] - yaw[k - step]) <= 20.0 + 1e-6, (name, foot, poses.u[k])
                    assert pitch[k] - pitch[k - step] <= 20.0 + 1e-6, (name, foot, poses.u[k])
    couple = solve_figure(LIB.figures["molinete_right"], RIG, strict=False, lib=LIB)
    foll = sample(couple, RIG).follower
    k = np.searchsorted(sample(couple, RIG).u, 10.47)
    assert foll.ball["LF"][k, 2] >= TOE_CLEAR - 1e-6  # her heel comes down with her toe clear


def test_her_forward_steps_into_him_in_a_turn_are_marked_for_the_heads():
    # Item 13: the bake names the step a head's nearness falls in, and allows under 4 cm only
    # within her forward step into him in a turn, from its release to her next landing.
    couple = solve_figure(LIB.figures["molinete_right"], MOTION, strict=False, lib=LIB)
    steps = sample(couple, MOTION).her_steps
    into = [s for s in steps if "into" in s]
    assert [s["land"] for s in into] == [6.0, 10.0]
    assert all(s["what"].endswith(", fwd") for s in into)
    assert all(s["land"] - 1.0 < s["into"][0] < s["land"] < s["into"][1] for s in into)
    assert [s["into"][1] for s in into] == [7.0, 11.0]
    ochos = solve_figure(LIB.figures["forward_ochos"], MOTION, strict=False, lib=LIB)
    assert not [s for s in sample(ochos, MOTION).her_steps if "into" in s]  # no turn
