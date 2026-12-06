"""Motion solver: SOLVER.md section 8 tests on the real C1 content and on golden cases."""

from __future__ import annotations

import math

import numpy as np
import pytest

from tango_sergeant.anim.checks import check
from tango_sergeant.anim.curves import erode_smooth
from tango_sergeant.anim.output import plan_svg, poses_json, steps_json
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import sample
from tango_sergeant.anim.solve import SolveError, couple_scale, solve_drill, solve_figure
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import Figure

LIB = load_library()
MOTION = load_motion()


def figure(steps: list[tuple[str, dict | None, dict | None]], start=("RF", "LF")) -> Figure:
    return Figure.model_validate(
        {
            "id": "test",
            "name": "test",
            "start": {"leader": start[0], "follower": start[1]},
            "steps": [
                {"count": c, "leader": lead, "follower": foll, "cue": {"short": "X"}}
                for c, lead, foll in steps
            ],
        }
    )


def solved(fig: Figure):
    couple = solve_figure(fig, MOTION, lib=LIB)
    return couple, sample(couple, MOTION)


ALL = [("sequence", s) for s in LIB.sequences] + [("figure", f) for f in LIB.figures]


@pytest.mark.parametrize(("kind", "name"), ALL, ids=[n for _, n in ALL])
def test_section_8_checks_pass_on_c1_content(kind, name):
    if kind == "sequence":
        couple = solve_drill(LIB.sequences[name], LIB, MOTION)
    else:
        couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    report = check(couple, sample(couple, MOTION), MOTION)
    assert report.failures == []


@pytest.mark.parametrize("name", list(LIB.sequences))
def test_drills_repeat_seamlessly(name):
    couple = solve_drill(LIB.sequences[name], LIB, MOTION)
    poses = sample(couple, MOTION)
    assert poses.loop["error"] < MOTION.checks.loop
    first = MOTION.first_window
    assert poses.u[0] == -first
    assert poses.u[-1] == pytest.approx(couple.total_counts - first)


def test_rest_returns_to_neutral():
    # seq2 ends with the leader's weight on the left: the rest adds a change.
    seq2 = solve_drill(LIB.sequences["seq2"], LIB, MOTION)
    rest = [s for s in seq2.steps if s.kind == "rest"][0]
    assert rest.step.leader is not None and rest.step.leader.action == "change"
    assert rest.land == seq2.content_counts
    # seq1b ends with a walk, the free foot behind: it closes without weight on the first count
    # after the walk, in the padding (SOLVER section 6).
    seq1b = solve_drill(LIB.sequences["seq1b"], LIB, MOTION)
    close = [s for s in seq1b.steps if s.step.leader and s.step.leader.weight == "none"][-1]
    assert (close.kind, close.land, close.step.leader.action) == ("padding", 22.0, "close")
    # seq1 already ends in neutral.
    seq1 = solve_drill(LIB.sequences["seq1"], LIB, MOTION)
    rest = [s for s in seq1.steps if s.kind == "rest"][0]
    assert rest.step.leader is None and rest.step.follower is None


def test_output_is_deterministic():
    a = solve_drill(LIB.sequences["seq1"], LIB, MOTION)
    b = solve_drill(LIB.sequences["seq1"], LIB, MOTION)
    assert poses_json(sample(a, MOTION)) == poses_json(sample(b, MOTION))
    assert steps_json(a) == steps_json(b)
    assert plan_svg(a, sample(a, MOTION)).startswith("<svg")


WALK = [
    ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
    ("S", {"foot": "RF", "action": "fwd"}, {"foot": "LF", "action": "back"}),
]


def test_golden_four_walks_move_four_strides():
    couple, poses = solved(figure(WALK + WALK))
    moved = poses.leader.pelvis[-1, :2] - poses.leader.pelvis[0, :2]
    stride = MOTION.steps.stride["S"] * couple_scale(MOTION)  # the couple's stride
    assert moved[0] == pytest.approx(0.0, abs=1e-6)  # along the line of dance (+Y) only
    assert moved[1] == pytest.approx(4 * stride, abs=1e-6)
    follower = poses.follower.pelvis[-1, :2] - poses.follower.pelvis[0, :2]
    assert follower == pytest.approx(moved, abs=1e-6)  # the follower comes along


def test_golden_resolution_ends_collected():
    couple, poses = solved(LIB.figures["resolution"])
    for d in (couple.leader, couple.follower):
        assert d.free_collected(float(couple.content_counts))


def test_golden_pivot_turns_half_round_on_a_fixed_ball():
    fig = figure(
        [("S", {"foot": "RF", "action": "pivot", "pivot": {"degrees": 180}}, None)],
    )
    couple = solve_figure(fig, MOTION, strict=False)
    leader = couple.leader
    t0 = -MOTION.first_window - 0.5  # still in neutral
    before, after = leader.foot("RF", t0), leader.foot("RF", 1.5)
    assert (after.x, after.y) == pytest.approx((before.x, before.y), abs=1e-9)
    assert after.yaw - before.yaw == pytest.approx(math.pi)
    assert leader.yaw(1.5) - leader.yaw(t0) == pytest.approx(math.pi)
    # The free foot is carried round the standing ball, keeping its distance.
    r0 = math.dist(leader.foot("LF", t0).xy, before.xy)
    r1 = math.dist(leader.foot("LF", 1.5).xy, before.xy)
    assert r1 == pytest.approx(r0)


def test_golden_baldosa_returns_to_its_start():
    couple, poses = solved(LIB.figures["baldosa"])
    end = poses.index(float(couple.content_counts))
    for d in (poses.leader, poses.follower):
        assert np.linalg.norm(d.pelvis[end, :2] - d.pelvis[0, :2]) < 0.05


def test_mismatched_footwork_is_a_validation_error():
    # The leader walks forward, the follower steps to the side: not the same movement.
    fig = figure(
        [("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "side", "dir": "R"})]
    )
    with pytest.raises(SolveError, match="does not describe the same movement"):
        solve_figure(fig, MOTION)


def test_moving_the_weighted_foot_is_an_error():
    fig = figure([("S", {"foot": "RF", "action": "fwd"}, {"foot": "LF", "action": "back"})])
    with pytest.raises(SolveError, match="while standing on it"):
        solve_figure(fig, MOTION)


def test_rock_steps_replace_without_lifting_the_foot():
    couple, poses = solved(LIB.figures["cadencia_in_place"])
    replaced = [r for r in couple.leader.landings if r.replace]
    assert len(replaced) == 3  # every step after the first rock forward
    last = couple.steps[3].land  # the rest that follows closes the free foot
    k0, k1 = poses.index(0.0), poses.index(last) + 1
    assert poses.leader.contact["LF"][k0:k1].all()
    assert poses.leader.contact["RF"][k0:k1].all()


def test_lane_change_moves_the_leader_not_the_follower():
    couple, _ = solved(LIB.figures["walk_out"])
    first = couple.follower.landings[0]
    assert first.correction is not None and first.correction < 0.05
    lead = couple.leader.landings[0]
    # The leader's first step lands 0.20 m further left (-x when facing +Y) than a straight walk.
    straight_x = couple.leader.foot("RF", -1.0).x - MOTION.steps.collected
    assert lead.target[0] == pytest.approx(straight_x - 0.20, abs=0.01)


def test_hip_height_filter_never_rises_above_its_input():
    rng = np.random.default_rng(1)
    values = rng.uniform(0.6, 1.0, 400)
    smooth = erode_smooth(values, 3)
    assert (smooth <= values + 1e-12).all()
    assert len(smooth) == len(values)


def solved_content(kind: str, name: str):
    if kind == "sequence":
        couple = solve_drill(LIB.sequences[name], LIB, MOTION)
    else:
        couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    return couple, sample(couple, MOTION)


@pytest.mark.parametrize(("kind", "name"), ALL, ids=[n for _, n in ALL])
def test_8_11_hips_stay_up(kind, name):
    _, poses = solved_content(kind, name)
    for d in (poses.leader, poses.follower):
        drop = (d.stand - d.lower) - d.pelvis[:, 2]
        assert drop.max() <= MOTION.checks.max_hip_drop


def test_8_11_leader_walks_level():
    _, poses = solved_content("figure", "walk_in")
    d = poses.leader
    assert ((d.stand - d.lower) - d.pelvis[:, 2]).max() <= MOTION.checks.max_hip_drop_walk


@pytest.mark.parametrize(("kind", "name"), ALL, ids=[n for _, n in ALL])
def test_8_12_every_clip_loops(kind, name):
    _, poses = solved_content(kind, name)
    assert poses.loop["error"] <= MOTION.checks.loop


@pytest.mark.parametrize(("kind", "name"), ALL, ids=[n for _, n in ALL])
def test_8_13_c1_corrections_are_small(kind, name):
    couple, _ = solved_content(kind, name)
    worst = max((r.correction or 0.0) for r in couple.follower.landings)
    assert worst <= MOTION.checks.max_c1_correction


def test_figures_ending_outside_get_an_exit():
    couple, poses = solved_content("figure", "walk_out")
    exits = [s for s in couple.steps if s.kind == "exit"]
    assert [s.figure for s in exits] == ["walk_in", "walk_in"]
    assert poses.loop["error"] <= MOTION.checks.loop
    # A figure that ends crossed exits through the resolution (motion.yaml loop_exit_cross).
    couple, poses = solved_content("figure", "cruzada")
    assert {s.figure for s in couple.steps if s.kind == "exit"} == {"resolution"}
    assert poses.loop["error"] <= MOTION.checks.loop


def test_heel_rises_behind_and_stays_flat_in_front():
    # Mid-walk the trailing foot points; the leading foot stays in its shoe.
    couple, poses = solved_content("figure", "walk_in")
    d = poses.leader
    k = poses.index(0.1)  # just after the left foot lands, the right foot is behind
    assert d.pitch["RF"][k] < -math.radians(15)
    assert d.pitch["LF"][k] == pytest.approx(0.0, abs=1e-9)
    assert d.contact["RF"][k]
