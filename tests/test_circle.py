"""SOLVER 20.11: her circle round him in the molinetes (items 5, 7 and 8)."""

import pytest

from tango_sergeant.anim.checks import check, her_circle
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import sample
from tango_sergeant.anim.solve import refit_places, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.cli import _with_steps

MOTION = load_motion()
LIB = load_library()


def refitted(name: str, steps: list[str], motion=MOTION):
    """The figure with ``steps`` and her places refitted (`tango anim check --refit`)."""
    lib = _with_steps(LIB, steps)
    couple = solve_figure(lib.figures[name], motion, strict=False, lib=lib)
    fits = [
        f"{f}.{i}.follower.place={{x: {x:.4f}, y: {y:.4f}}}"
        for f, i, (x, y), _ in refit_places(couple)
    ]
    lib = _with_steps(LIB, steps + fits)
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


@pytest.mark.xfail(strict=True, reason="SOLVER 20.11, item 5: the molinetes' content is Fable's")
@pytest.mark.parametrize("name", ["molinete_right", "molinete_left"])
def test_her_circle_is_the_lessons(name):
    # Item 8: her feet at least 50 cm from his pelvis and 42 apart in the mean, her pelvis
    # 300 cm round him (today about 37, 31 and 240).
    couple = solve_figure(LIB.figures[name], MOTION, strict=False, lib=LIB)
    circle = her_circle(couple, sample(couple, MOTION))
    assert circle["circle_from_him"] >= 0.50
    assert circle["circle_apart"] >= 0.42
    assert circle["circle_path"] >= 3.00
