"""Motion solver: SOLVER.md section 8 tests on the real C1 content and on golden cases."""

from __future__ import annotations

import json
import math

import numpy as np
import pytest
from pydantic import ValidationError

from old_figures import old_library
from tango_sergeant.anim.checks import (
    check,
    hips_out_in_force,
    open_in_force,
    pelvis_gap,
    weight_windows,
)
from tango_sergeant.anim.curves import erode_smooth, rotate, sub
from tango_sergeant.anim.lead import leads, windows
from tango_sergeant.anim.output import plan_svg, poses_json, steps_json
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import sample
from tango_sergeant.anim.solve import (
    Carried,
    ChestCue,
    Moving,
    Resting,
    SolveError,
    around,
    chest_at,
    couple_scale,
    couple_turn,
    pivots_out,
    solve_drill,
    solve_figure,
    turns_in_place,
)
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import COUNTS, Figure, RoleStep, Sequence

LIB = load_library()
# The figures of 2026-12-12 that solver mechanisms are tested on (tests/fixtures).
OLD = old_library(LIB)
MOTION = load_motion()
# As before SOLVER 18.9 (flow off, her landing aimed through his next pivot): the golden cases
# whose places were fitted then, and the features flow replaces on a flow pivot.
BEFORE_FLOW = MOTION.model_copy(
    update={
        "flow": MOTION.flow.model_copy(update={"apply": False}),
        "couple": MOTION.couple.model_copy(update={"aim_next_pivot": True}),
    }
)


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


@pytest.mark.parametrize("name", ["molinete_left", "molinete_right", "cadencia_right_turn"])
def test_a_run_of_pivots_is_one_continuous_turn(name):
    # The owner: "leader continuously rotates" (SOLVER 5, "A run of pivots is one continuous
    # turn"): from the first pivot's start to the last landing his heading never stops or turns
    # back, and at every landing it is what each pivot on its own gives.
    couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    lead = couple.leader
    run = sorted(lead.runs)
    assert len(run) >= 4
    t0, t1 = lead.runs[run[0]][0], lead.runs[run[-1]][1]
    u = np.linspace(t0, t1, 400)
    yaw = np.array([lead.yaw(x) for x in u])
    step = np.diff(yaw)
    sign = np.sign(step[len(step) // 2])
    assert np.all(step[1:-1] * sign > 0)  # moving all the way, one way
    for i in run:
        land = couple.steps[i].land
        assert lead.yaw(land) == pytest.approx(lead.step_yaw(land), abs=math.radians(0.1))


@pytest.mark.parametrize("name", ["walk_in", "cruzada", "back_ochos", "molinete_left"])
def test_the_leg_carrying_the_weight_keeps_its_bend(name):
    # SOLVER 12, A1: a leg with 70% or more of the weight is never longer than reach_support.
    from tango_sergeant.anim.pose import weight_share

    couple, poses = solved(LIB.figures[name])
    for role in ("leader", "follower"):
        d, dp = couple.dancer(role), getattr(poses, role)
        share = weight_share(d, poses.u)
        for foot in ("LF", "RF"):
            length = np.linalg.norm(dp.hip[foot] - dp.ankle[foot], axis=1) / d.body.leg
            held = (share[foot] >= 0.7) & dp.contact[foot]
            if held.any():
                assert length[held].max() <= MOTION.hips.reach_support + 1e-3


@pytest.mark.parametrize("name", ["molinete_left", "molinete_right"])
def test_the_free_foot_of_a_pivot_trails_on_its_toe(name):
    # SOLVER 12, A3: through each of his one-foot pivots the free foot is heel up `trail`, its
    # ball on the floor; between two of them in a run it stays up. Out of a run on both feet
    # the pivot is on one foot once that foot leaves the floor (SOLVER 20.10, item 8).
    couple, poses = solved(LIB.figures[name])
    lead = couple.leader
    trail = math.radians(MOTION.pivot.trail)
    seen = 0
    for foot in ("LF", "RF"):
        for c in lead.tracks[foot]:
            if not (isinstance(c, Carried) and c.trail):
                continue
            seen += 1
            t0 = max(c.spin.t0, c.t0)
            span = c.spin.t1 - t0
            w = (poses.u > t0 + 0.25 * span) & (poses.u < c.spin.t1 - 0.25 * span)
            assert np.all(poses.leader.pitch[foot][w] <= -trail + 1e-6)
            assert np.all(poses.leader.ball[foot][w, 2] < 1e-6)
            if c.hold:
                assert lead.foot(foot, c.spin.t1).pitch == pytest.approx(-trail)
    assert seen >= 2


def test_her_foot_arrives_before_her_weight():
    # SOLVER 12, A2: on her back steps after a slow the foot is down at its target `early` of
    # the window before the count; her weight still arrives on the count. Quick windows: as before.
    couple, _ = solved(LIB.figures["walk_in"])
    her = couple.follower
    early = [x for f in ("LF", "RF") for x in her.tracks[f] if getattr(x, "touch", None)]
    assert early
    for mv in early:
        window = mv.land - mv.a
        assert window >= 2
        assert mv.touch == pytest.approx(mv.land - MOTION.steps.early * window)
        foot = next(f for f in ("LF", "RF") if mv in her.tracks[f])
        down, landed = her.foot(foot, mv.touch + 0.01), her.foot(foot, mv.land - 0.01)
        assert down.contact and down.xy == pytest.approx(landed.xy)
        assert down.xy == pytest.approx(her.foot(foot, mv.land).xy)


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
    # Walks that end on the foot the drill starts on, the free foot behind: it closes without
    # weight on the first count after the last walk, in the padding (SOLVER section 6).
    walks = Sequence.model_validate(
        {
            "name": "Walks",
            "start": {"leader": "RF", "follower": "LF"},
            "items": [{"figure": "walk_in"}],
        }
    )
    drill = solve_drill(walks, LIB, MOTION)
    last = [s for s in drill.steps if s.kind == "content" and s.step.leader][-1]
    close = [s for s in drill.steps if s.step.leader and s.step.leader.weight == "none"][-1]
    assert (close.kind, close.step.leader.action) == ("padding", "close")
    assert close.land == last.land + 2
    # seq1b ends on the other foot: its free foot is drawn in during the padding, not left out
    # until the rest's change.
    seq1b = solve_drill(LIB.sequences["seq1b"], LIB, MOTION)
    poses = sample(seq1b, MOTION)
    rest = [s for s in seq1b.steps if s.kind == "rest"][0]
    assert rest.step.leader is not None and rest.step.leader.action == "change"
    k = poses.index(float(seq1b.content_counts) - 2)
    feet = poses.leader.ball
    assert np.linalg.norm(feet["LF"][k, :2] - feet["RF"][k, :2]) < 0.2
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
    """The box ends where it began: both feet back on their marks (the close takes no
    weight, so the pelvis stands over the other foot until the rest)."""
    couple, poses = solved(LIB.figures["baldosa"])
    end = poses.index(float(couple.content_counts))
    for d in (poses.leader, poses.follower):
        for foot in ("LF", "RF"):
            assert np.linalg.norm(d.ball[foot][end, :2] - d.ball[foot][0, :2]) < 0.02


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
    # The change back after the rock forward and the change forward again: one step, three
    # weights (the owner, 2026-12-13: no step after the rock).
    assert len(replaced) == 2
    last = couple.steps[2].land
    k0, k1 = poses.index(0.0), poses.index(last) + 1
    assert poses.leader.contact["LF"][k0:k1].all()
    assert poses.leader.contact["RF"][k0:k1].all()


def test_a_close_after_a_turn_turns_the_foot():
    # SOLVER 20.8, 2: his right foot closes with `turn: 45`; his left foot is then already where
    # the close puts it, but 45 degrees off the new heading. It was left there unturned (a
    # replace) and the loop failed by 14.9 cm; it is set down again, turned.
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
            (
                "S",
                {"foot": "RF", "action": "close", "turn": 45},
                {"foot": "LF", "action": "close", "turn": 45},
            ),
            ("S", {"foot": "LF", "action": "close"}, {"foot": "RF", "action": "close"}),
        ]
    )
    couple = solve_figure(fig, MOTION, strict=False, lib=LIB)
    lead = couple.leader
    close = lead.landings[2]
    assert close.foot == "LF" and not close.replace
    end = close.land + 1.0
    turnout = math.radians(MOTION.steps.turnout)
    assert math.remainder(lead.foot("LF", end).yaw - lead.yaw(end) - turnout, math.tau) == (
        pytest.approx(0.0, abs=1e-9)
    )
    report = check(couple, sample(couple, MOTION), MOTION)
    assert report.metrics["loop_error"] <= MOTION.checks.loop


def test_after_the_cadencia_the_walking_foot_goes_on_without_collecting():
    # SOLVER 4.2; the owner: "you are not supposed to collect your walking foot when you are
    # doing cadenzia you keep going". After the rock his left foot stands ahead, free, and goes
    # on forward into the full step: it never comes back toward the right foot.
    couple = solve_figure(OLD.figures["cadencia_in_place"], MOTION, lib=OLD)
    lead = couple.leader
    walk = next(mo for mo in lead.tracks["LF"] if isinstance(mo, Moving) and mo.mode == "onward")
    yaw = lead.yaw(walk.land)
    along = [
        lead.foot("LF", u).x * math.cos(yaw) + lead.foot("LF", u).y * math.sin(yaw)
        for u in np.linspace(walk.t0, walk.land, 40)
    ]
    assert all(b >= a - 1e-9 for a, b in zip(along, along[1:], strict=False))


def test_a_figure_leaving_his_free_foot_ahead_walks_on():
    # SOLVER 6: solved alone, it takes the loop_exit walk, not a close (the collect the owner
    # ruled out); a figure ending with the free foot behind him does not.
    # (travelling_back_ochos; the cadencia turn to the left did until it was given a close.)
    ahead = solve_figure(LIB.figures["travelling_back_ochos"], MOTION, lib=LIB)
    assert any(s.kind == "exit" for s in ahead.steps)
    behind = solve_figure(LIB.figures["cadencia_in_place"], MOTION, lib=LIB)
    assert not any(s.kind == "exit" for s in behind.steps)


def test_a_foot_beside_the_standing_foot_still_collects():
    # SOLVER 4.2: only a foot at least 10 cm past its collected position goes on; the molinete's
    # opening step, a few centimetres out, collects first.
    couple = solve_figure(LIB.figures["molinete_right"], MOTION, lib=LIB)
    moves = [mo for mo in couple.leader.tracks["RF"] if isinstance(mo, Moving)]
    assert moves and all(mo.mode != "onward" for mo in moves)


def test_lane_change_moves_the_leader_not_the_follower():
    couple, _ = solved(LIB.figures["walk_out"])
    first = couple.follower.landings[0]
    assert first.correction is not None and first.correction < 0.05
    lead = couple.leader.landings[0]
    # The leader's first step lands the outside offset further left (-x when facing +Y) than a
    # straight walk.
    straight_x = couple.leader.foot("RF", -1.0).x - MOTION.steps.collected
    offset = abs(MOTION.couple.side["outside-right"])
    assert lead.target[0] == pytest.approx(straight_x - offset, abs=0.01)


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


def test_his_standing_knee_gives():
    # SOLVER 19.8, 8: with the feet apart and the weight between them his pelvis comes down by
    # half of what the standing bend alone would give, 1.5 cm at most; never above standing.
    for name in ("walk_in", "salida", "baldosa"):
        _, poses = solved_content("figure", name)
        d = poses.leader
        z = d.pelvis[:, 2]
        assert 0.008 <= np.ptp(z) <= 0.015, name
        assert z.max() <= d.stand + 1e-9
        assert ((d.stand - d.lower) - z).max() <= MOTION.checks.max_hip_drop_walk
    level = MOTION.model_copy(update={"hips": MOTION.hips.model_copy(update={"give": 0.0})})
    couple = solve_figure(LIB.figures["walk_in"], level, lib=LIB)
    assert np.ptp(sample(couple, level).leader.pelvis[:, 2]) < 1e-9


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
    # Mid-walk the trailing foot points; the leading foot stays in its shoe. (About 13 degrees
    # at the 0.45 m slow stride; it was over 15 at 0.55.)
    couple, poses = solved_content("figure", "walk_in")
    d = poses.leader
    k = poses.index(0.1)  # just after the left foot lands, the right foot is behind
    assert d.pitch["RF"][k] < -math.radians(10)
    assert d.pitch["LF"][k] == pytest.approx(0.0, abs=1e-9)
    assert d.contact["RF"][k]


# -- Cases the C1 content does not use (review of P6; SOLVER 4.2-4.4 as of 2026-12-05) -------


def speeds(poses, role: str) -> tuple[float, float]:
    """Peak pelvis and ball speeds in m/s at the check tempo."""
    d = poses.dancer(role)
    dt = MOTION.checks.count_seconds / MOTION.samples_per_count
    pelvis = np.linalg.norm(np.diff(d.pelvis[:, :2], axis=0), axis=1).max() / dt
    feet = max(np.linalg.norm(np.diff(d.ball[f], axis=0), axis=1).max() for f in ("LF", "RF"))
    return float(pelvis), float(feet / dt)


def test_pivot_keeps_the_free_foot_collected():
    # Step, then pivot half round on the new foot: the free foot collects and is carried round,
    # and the pelvis stays over the ball (SOLVER 4.2).
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
            ("S", {"foot": "LF", "action": "pivot", "pivot": {"degrees": 180}}, None),
        ]
    )
    couple = solve_figure(fig, MOTION, strict=False)
    poses = sample(couple, MOTION)
    leader = couple.leader
    t0, t1 = couple.leader.landings[1].pivot
    assert leader.free_collected(t1)
    assert speeds(poses, "leader")[1] <= MOTION.checks.max_foot_speed
    ball = leader.foot("LF", t1).xy
    arrive = leader.landings[0].arrive
    for u in np.linspace(t0, t1, 9):
        # The last of the weight is still arriving when the pivot starts (HANDOFF: 2.4 cm).
        limit = 0.01 if u >= arrive else 0.03
        assert math.dist(leader.pelvis(float(u)), ball) < limit


def test_follower_pivot_stays_over_her_ball_without_extra_correction():
    # The follower steps back and pivots on that foot: she is placed with the ball under the
    # pelvis the leader needs (SOLVER 4.2). Her own footwork puts the ball where the plain step
    # does, so the correction grows by support_back (reported in HANDOFF).
    back = ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"})
    pivot = ("S", None, {"foot": "RF", "action": "pivot", "pivot": {"degrees": 180}})
    plain = solve_figure(figure([back]), MOTION, strict=False)
    turned = solve_figure(figure([back, pivot]), MOTION, strict=False)
    assert turned.follower.landings[0].correction == pytest.approx(
        plain.follower.landings[0].correction + MOTION.weight.support_back, abs=1e-6
    )
    t0, t1 = turned.follower.landings[1].pivot
    ball = turned.follower.foot("RF", t1).xy
    arrive = turned.follower.landings[0].arrive
    for u in np.linspace(t0, t1, 9):
        limit = 0.01 if u >= arrive else 0.03
        assert math.dist(turned.follower.pelvis(float(u)), ball) < limit


def test_a_small_pivot_turns_the_support_point_with_the_foot():
    # SOLVER 5, forward ochos: a pivot of 90 degrees or less turns the foot about its ball, the
    # support point support_back behind the ball along the foot. A landing before a small turn
    # in place is aimed for after it: the turn brings the pelvis onto the required point.
    back = ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"})
    pivot = ("S", None, {"foot": "RF", "action": "pivot", "pivot": {"degrees": 60}})
    plain = solve_figure(figure([back]), MOTION, strict=False)
    turned = solve_figure(figure([back, pivot]), MOTION, strict=False)
    f, rec = turned.follower, turned.follower.landings[1]
    t0, t1 = rec.pivot
    ball = f.foot("RF", t0).xy
    for u in np.linspace(t0, t1, 9):
        pose = f.foot("RF", float(u))
        assert math.dist(pose.xy, ball) < 1e-9
        assert math.dist(f.pelvis(float(u)), f.support_of(pose)) < 1e-9
    # After the turn the pelvis is where the plain step's partner frame wants it.
    lead = turned.leader
    at = turned.follower.landings[0].land + MOTION.weight.after * 2  # her arrival, a slow
    want = (
        lead.pelvis(at)[0] + MOTION.couple.distance * math.cos(lead.yaw(at)),
        lead.pelvis(at)[1] + MOTION.couple.distance * math.sin(lead.yaw(at)),
    )
    assert math.dist(f.pelvis(t1), want) < 1e-6
    assert plain.follower.landings[0].correction is not None


def test_only_the_leader_takes_chest():
    with pytest.raises(ValueError, match="chest"):
        figure([("S", None, {"foot": "RF", "action": "back", "chest": 20})])
    figure([("S", {"action": "hold", "chest": 20}, None)])  # a hold may carry it


def test_chest_is_reached_before_her_pivot_and_held():
    cues = [ChestCue(0.2, 1.2, math.radians(25)), ChestCue(2.2, 3.2, 0.0)]
    assert chest_at(cues, 0.0) == (0.0, 0.0)
    assert chest_at(cues, 1.5) == pytest.approx((math.radians(25), 1.0))
    off, led = chest_at(cues, 0.7)
    assert 0.0 < off < math.radians(25) and 0.0 < led < 1.0
    assert chest_at(cues, 4.0) == pytest.approx((0.0, 0.0))  # 0 gives it back to the aim


def test_forward_ochos_lead_with_his_chest_and_pivot_her_on_her_axis():
    couple = solve_figure(LIB.figures["forward_ochos"], MOTION, strict=False, lib=LIB)
    poses = sample(couple, MOTION)
    spc = MOTION.samples_per_count
    u = -MOTION.first_window + np.arange(len(poses.leader.chest_yaw)) / spc
    # Since 2026-12-11 (the owner: "It needs to move and change weight from one foot to the
    # other") he changes weight with each of her steps, turning on the foot he stands on toward
    # the side she steps to. Since 2026-12-13 ("Again the guy STEPS to the side") the free foot
    # comes in and steps out to the side, and since later that day ("Parallel, step every
    # ocho") with every one of her four steps, giving ground: each foot ends 22 cm from where
    # it began, and his hips turn to either side and come back.
    for foot in ("LF", "RF"):
        ball = np.array([couple.leader.foot(foot, float(x)).xy for x in u])
        assert 0.15 < np.linalg.norm(ball - ball[0], axis=1).max() < 0.30
    hips = np.degrees(np.array([couple.leader.yaw(float(x)) for x in u]))
    assert 65 < hips.max() - hips.min() < 75  # 40 to his right, 30 to his left
    assert hips[-1] == pytest.approx(hips[0], abs=1e-6)
    leads = [s.step.leader for s in couple.steps if s.kind == "content"]
    assert [(rs.action, rs.foot, rs.transfers) for rs in leads] == [
        ("side", "LF", True),
        ("side", "RF", True),
        ("side", "LF", True),
        ("side", "RF", True),
        ("close", "LF", False),
    ]
    # Before flow her pelvis is still through every pivot over 90 degrees; through a small one
    # it stays support_back from the still ball. (With flow it passes over the ball: test_flow.)
    still = solve_figure(LIB.figures["forward_ochos"], BEFORE_FLOW, strict=False, lib=LIB)
    stood = sample(still, BEFORE_FLOW)
    for i, rec in enumerate(still.follower.landings):
        if rec.pivot is None:
            continue
        a, b = rec.pivot
        degrees = still.steps[i].step.follower.pivot.degrees
        inside = (u >= a) & (u <= b)
        hers = stood.follower.pelvis[inside, :2]
        if abs(degrees) > 90:
            assert np.abs(hers - hers[0]).max() < 1e-6
        else:
            rs = still.steps[i].step.follower
            foot = rs.foot if rs.action == "pivot" else ("LF" if rs.foot == "RF" else "RF")
            for x in np.linspace(a, b, 5):
                ball = still.follower.foot(foot, float(x)).xy
                gap = math.dist(still.follower.pelvis(float(x)), ball)
                assert gap == pytest.approx(MOTION.weight.support_back, abs=1e-6)
    # His scripted chest: his hips plus the step's `chest` once reached, before she lands
    # (SOLVER 18.7's chest.keep off; with it on his chest also stays with her, test_reach).
    scripted = MOTION.model_copy(update={"chest": MOTION.chest.model_copy(update={"keep": 180.0})})
    led = sample(couple, scripted).leader.chest_yaw
    for i in range(3):
        offset = couple.steps[i].step.leader.chest
        k = int(round((couple.steps[i].land - 0.2 + MOTION.first_window) * spc))
        twist = led[k] - couple.leader.yaw(float(u[k]))
        assert math.degrees(twist) == pytest.approx(offset, abs=0.5)
    # She lands where his chest puts her, every ocho within 1 cm.
    for rec in couple.follower.landings[:4]:
        assert rec.correction < 0.01


def side_step_and_changes() -> Figure:
    """forward_ochos with the leader's feet as the figure had them until 2026-12-11 (the owner's
    "steps to side but doesn't collect then changes weight"): he stands, steps to the side,
    changes back, stands with `free: stay`, closes. The solver features below are tested on
    it; her places are the present figure's, so it is solved without `strict`."""
    fig = LIB.figures["forward_ochos"]
    feet = [
        RoleStep(action="hold", chest=-12, open=0.08),
        RoleStep(
            foot="LF", action="side", dir="L", chest=12, open=0.03, place={"x": 0.0, "y": 0.10}
        ),
        RoleStep(foot="RF", action="change", chest=-12, open=0.07, place={"x": 0.0, "y": -0.10}),
        RoleStep(action="hold", chest=0, open=0, free="stay"),
    ]
    steps = [
        st.model_copy(update={"leader": lead}) for st, lead in zip(fig.steps, feet, strict=False)
    ]
    return fig.model_copy(update={"steps": [*steps, fig.steps[4]]})


def test_the_foot_freed_by_a_change_in_place_rests_on_its_toe():
    # SOLVER, Forward ochos: a freed foot that stays where it stands (after his side step, and
    # after the change back onto his right) rests on its toe: the heel rises to half of
    # pitch.peel with the ball where it is; it lowers as the foot takes weight again or moves,
    # and back at neutral.
    half = -0.5 * math.radians(MOTION.pitch.peel)
    couple = solve_figure(side_step_and_changes(), BEFORE_FLOW, strict=False, lib=LIB)
    lead = couple.leader
    shifts = [
        (s.land, s.step.leader.foot)
        for s in couple.steps
        if s.step.leader is not None
        and s.step.leader.action in ("side", "change")
        and s.kind == "content"
    ]
    assert len(shifts) == 2
    # The right, freed by the side step, waits for the weight to come back, and the left, freed
    # by the change, waits out the hold (free: stay, "again doesn't collect"): both on the toe.
    for (land, foot), tipped in zip(shifts, (True, True), strict=True):
        freed = "LF" if foot == "RF" else "RF"
        rests = [
            m
            for m in lead.tracks[freed]
            if isinstance(m, Resting) and m.t0 < land < m.t1 and m.pitch != 0.0
        ]
        assert [m.pitch for m in rests] == (pytest.approx([half]) if tipped else [])
    # After the side step the right stays where it stands, on its toe, until it takes weight.
    land, foot = shifts[0]
    # (sampled as the shift ends, weight.after 0.50 of a slow: the next shift starts there, so the
    # toe is up for that moment only, SOLVER 19.8, 6. It was 0.9 with a hold between the shifts.)
    before, after = lead.foot("RF", land - 1.0), lead.foot("RF", land + 1.0)
    assert after.pitch == pytest.approx(half, abs=1e-6)
    assert after.xy == pytest.approx(before.xy, abs=1e-9)
    assert after.contact
    assert lead.foot("LF", land + 0.9).pitch == pytest.approx(0.0, abs=1e-6)
    end = couple.total_counts - 1e-6
    assert lead.foot("LF", end).pitch == 0.0 and lead.foot("RF", end).pitch == 0.0
    # In a rock the foot freed by the first step stays where it stands until the weight comes
    # back onto it, so it rests on its toe too; the foot freed by the rock back moves on.
    rock = solve_figure(OLD.figures["cadencia_in_place"], MOTION, lib=OLD)
    for dancer, freed in ((rock.leader, "RF"), (rock.follower, "LF")):
        tipped = [m for m in dancer.tracks[freed] if isinstance(m, Resting) and m.pitch != 0.0]
        assert [m.pitch for m in tipped] == pytest.approx([half])
        assert not any(
            isinstance(m, Resting) and m.pitch != 0.0
            for m in dancer.tracks["LF" if freed == "RF" else "RF"]
        )


def test_a_hold_with_free_stay_leaves_the_free_foot_where_it_stands():
    # SOLVER, Forward ochos: "again doesn't collect". On a hold with free: stay his left, freed
    # by the change back onto his right, waits out the hold on its toe and closes only on the
    # next step; the same hold without it closes the foot mid-stride.
    fig = side_step_and_changes()
    steps = list(fig.steps)
    holds = [
        i for i, st in enumerate(steps) if st.leader is not None and st.leader.action == "hold"
    ]
    i = holds[-1]
    assert steps[i].leader.free == "stay" and steps[i + 1].leader.action == "close"
    steps[i] = steps[i].model_copy(
        update={"leader": steps[i].leader.model_copy(update={"free": None})}
    )
    stay, fig = fig, fig.model_copy(update={"steps": steps})
    half = -0.5 * math.radians(MOTION.pitch.peel)
    plain = solve_figure(fig, MOTION, strict=False, lib=LIB)
    kept = solve_figure(stay, MOTION, strict=False, lib=LIB)
    hold = [s.land for s in kept.steps if s.kind == "content"][i]
    assert [s for s in kept.steps if s.kind == "content"][i].step.leader.free == "stay"
    spot = kept.leader.foot("LF", hold - 1.5)
    on_hold = kept.leader.foot("LF", hold)
    assert on_hold.xy == pytest.approx(spot.xy, abs=1e-9)
    assert on_hold.pitch == pytest.approx(half, abs=1e-6) and on_hold.contact
    assert plain.leader.foot("LF", hold).xy != pytest.approx(spot.xy, abs=0.05)  # closed
    end = kept.total_counts - 1e-6
    assert kept.leader.free_collected(end) and kept.leader.foot("LF", end).pitch == 0.0
    with pytest.raises(ValueError):
        RoleStep(foot="LF", action="side", free="stay")


def half_turn() -> Figure:
    """The reference-sized cadencia turn of SOLVER 5, "The couple turn": 60 degrees a change.
    Her places refitted by 5.1 cm each for her aim without his next pivot (SOLVER 19.9)."""
    p = {"degrees": 60}
    return figure(
        [
            (
                "Q",
                {"foot": "LF", "action": "fwd", "place": {"x": 0.18, "y": 0.0}, "pivot": p},
                {"foot": "RF", "action": "back", "place": {"x": -0.315, "y": -0.234}, "pivot": p},
            ),
            (
                "Q",
                {"foot": "RF", "action": "back", "place": {"x": -0.18, "y": -0.12}, "pivot": p},
                {"foot": "LF", "action": "fwd", "place": {"x": 0.045, "y": -0.115}, "pivot": p},
            ),
            (
                "S",
                {"foot": "LF", "action": "fwd", "place": {"x": 0.18, "y": 0.0}, "pivot": p},
                {"foot": "RF", "action": "back", "place": {"x": -0.315, "y": -0.235}, "pivot": p},
            ),
            ("S", {"foot": "RF", "action": "close"}, {"foot": "LF", "action": "close"}),
        ]
    )


def test_a_couple_turn_is_both_turning_the_same_way_unled_by_his_chest():
    steps = half_turn().steps
    assert [couple_turn(s) for s in steps] == [True, True, True, False]
    lead, foll = steps[0].leader, steps[0].follower
    opposite = foll.model_copy(update={"pivot": foll.pivot.model_copy(update={"degrees": -60})})
    assert not couple_turn(steps[0].model_copy(update={"follower": opposite}))
    led = lead.model_copy(update={"chest": 10})
    assert not couple_turn(steps[0].model_copy(update={"leader": led}))
    small = foll.model_copy(update={"pivot": foll.pivot.model_copy(update={"degrees": 5})})
    tiny = lead.model_copy(update={"pivot": lead.pivot.model_copy(update={"degrees": 5})})
    assert not couple_turn(steps[0].model_copy(update={"leader": tiny, "follower": small}))


def test_in_a_couple_turn_she_goes_round_him():
    # SOLVER 5, the couple turn: her weight shifts start with the pivot and go round his pelvis,
    # so her distance from him stays between its two ends; the chests stay in contact (5b).
    # Solved as production aims her, without his next pivot (SOLVER 19.8, 7).
    motion = BEFORE_FLOW.model_copy(
        update={"couple": BEFORE_FLOW.couple.model_copy(update={"aim_next_pivot": False})}
    )
    couple = solve_figure(half_turn(), motion, strict=False)
    lead, foll = couple.leader, couple.follower
    pivots = {r.index: r.pivot for r in foll.landings if r.pivot is not None}
    turning = [s for s in foll.shifts if s.centre is not None]
    assert len(turning) == 3
    for shift in turning:
        assert any(abs(shift.t0 - a) < 1e-9 for a, _ in pivots.values())
        # The far end is measured from his support point at the landing: his next shift may
        # already have started by the end of this one.
        ends = [
            math.dist(shift.start, lead.pelvis(shift.t0)),
            math.dist(shift.end, shift.centre_end),
        ]
        later = [s.t0 for s in foll.shifts if s.t0 > shift.t0]
        stop = min([shift.t1, *later])
        for u in np.linspace(shift.t0, stop, 25):
            gap = math.dist(foll.pelvis(float(u)), lead.pelvis(float(u)))
            assert min(ends) - 1e-3 <= gap <= max(ends) + 1e-3
    report = check(couple, sample(couple, motion), motion)
    assert not [f for f in report.failures if f.startswith(("5 ", "5b", "7b", "13"))]
    assert report.metrics["correction_max"] < 0.02


def right_turn() -> Figure:
    """The draft cadencia turn to the right of SOLVER 5, "The pivot on two feet": he rocks,
    hooks his right foot behind with weight and turns half round on both feet while she goes
    round him; his weight goes between the feet and back over the right."""
    pivot = {"foot": "RF", "action": "pivot", "pivot": {"degrees": -45, "feet": "both"}}

    def hers(foot, action, x, y, **extra):
        return {"foot": foot, "action": action, "turn": -45, "place": {"x": x, "y": y}, **extra}

    return figure(
        [
            (
                "Q",
                {"foot": "LF", "action": "fwd", "place": {"x": 0.18, "y": 0.0}},
                {"foot": "RF", "action": "back", "place": {"x": -0.18, "y": 0.0}},
            ),
            (
                "Q",
                {"foot": "RF", "action": "cross", "cross": "behind"},
                {"foot": "LF", "action": "change", "place": {"x": 0.003, "y": -0.207}},
            ),
            ("Q", pivot, hers("RF", "fwd", -0.079, 0.42)),
            ("Q", pivot, hers("LF", "side", -0.062, 0.111, dir="L")),
            ("Q", pivot, hers("RF", "back", -0.057, 0.349)),
            ("Q", pivot, hers("LF", "side", -0.065, 0.068, dir="L")),
            (
                "S",
                {"foot": "LF", "action": "close", "weight": "none"},
                {"foot": "RF", "action": "close", "weight": "none"},
            ),
        ]
    )


def test_a_pivot_on_both_feet_needs_action_pivot():
    with pytest.raises(ValidationError):
        figure(
            [("Q", {"foot": "LF", "action": "fwd", "pivot": {"degrees": 45, "feet": "both"}}, None)]
        )


def test_on_a_pivot_on_both_feet_neither_foot_travels_and_the_weight_goes_between():
    # SOLVER 5, "The pivot on two feet": both feet turn on their own balls, in contact; over
    # the first pivot the body goes between the feet and is held there, and over the last it
    # goes back over the foot the step names; after half a turn the hook is undone.
    couple = solve_figure(right_turn(), MOTION, lib=LIB)
    lead = couple.leader
    pivots = [r.pivot for r in lead.landings if r.pivot is not None]
    assert len(pivots) == 4
    t0, t1 = pivots[0][0], pivots[-1][1]
    us = np.linspace(t0, t1, 60)
    for foot in ("LF", "RF"):
        poses = [lead.foot(foot, u) for u in us]
        assert all(p.contact for p in poses)
        assert max(math.dist(p.xy, poses[0].xy) for p in poses) < 1e-9
        turned = poses[-1].yaw - poses[0].yaw
        assert math.isclose(turned, math.radians(-180), abs_tol=1e-6)
    supports = [lead.support_of(lead.foot(f, t0)) for f in ("LF", "RF")]
    between = ((supports[0][0] + supports[1][0]) / 2, (supports[0][1] + supports[1][1]) / 2)
    held = np.linspace(pivots[0][1], pivots[-1][0], 30)
    assert max(math.dist(lead.pelvis(u), between) for u in held) < 1e-9
    # ... and goes back over the whole last step, from the start of its window to his arrival
    # (SOLVER 20.10, item 8): part of the way at the middle of the last pivot, over the foot
    # by the arrival.
    last = [r for r in lead.landings if r.pivot is not None][-1]
    arrive = last.land + MOTION.weight.after * 1.0  # a quick
    mid = (pivots[-1][0] + pivots[-1][1]) / 2
    back = math.dist(lead.pelvis(mid), between) / math.dist(between, lead.pelvis(arrive))
    assert 0.2 < back < 0.8
    assert math.dist(lead.pelvis(arrive), lead.support_of(lead.foot("RF", arrive))) < 1e-6
    after = t1 + 0.01
    right = rotate(-lead.yaw(after), sub(lead.foot("RF", after).xy, lead.foot("LF", after).xy))
    assert right[1] < 0  # the right foot is on his right again: uncrossed
    # Test 2 knows both feet turn. Her last place in the draft is still to be redone for the
    # return of his weight, so the other checks are asked of the figure in the library.
    report = check(couple, sample(couple, MOTION), MOTION)
    assert not [f for f in report.failures if f.startswith("2 ")]


def solved_by_name(name: str):
    if name in LIB.sequences:
        return solve_drill(LIB.sequences[name], LIB, MOTION)
    return solve_figure(LIB.figures[name], MOTION, lib=LIB)


@pytest.mark.parametrize(
    "name", ["molinete_right", "molinete_left", "cadencia_right_turn", "turns1"]
)
def test_out_of_a_run_on_both_feet_his_free_foot_waits_until_his_weight_is_over(name):
    # SOLVER 20.10, item 8: his weight comes back over the named foot across the whole last
    # step of the run, to his arrival, and his other foot does not leave the floor before.
    couple = solved_by_name(name)
    lead = couple.leader
    assert lead.run_ends
    for i in lead.run_ends:
        rec = next(r for r in lead.landings if r.index == i)
        named = rec.foot
        free = "LF" if named == "RF" else "RF"
        window = COUNTS[couple.steps[i].step.count]
        arrive = rec.land + MOTION.weight.after * window
        assert math.dist(lead.pelvis(arrive), lead.support_of(lead.foot(named, arrive))) < 1e-6
        a = rec.land - window
        assert all(lead.foot(free, u).contact for u in np.linspace(a, arrive - 1e-6, 60))
        # ... and the return is not over before the step's end: the foot did wait for it.
        assert math.dist(lead.pelvis(rec.land), lead.support_of(lead.foot(named, rec.land))) > 0.01


def test_out_of_the_molinete_his_weight_leaves_as_hers_leaves_her_ball():
    # SOLVER 20.10, item 9: on his step out of the run, while she makes a flow pivot, his
    # weight starts when her body leaves her pivoting ball, which the solver takes from her
    # content's timing (he is solved before her); her solve agrees with it.
    couple = solve_figure(LIB.figures["molinete_right"], MOTION, lib=LIB)
    lead, foll = couple.leader, couple.follower
    assert list(lead.out_of_run) == [10]
    for i, leaves in lead.out_of_run.items():
        hers = next(r for r in foll.landings if r.index == i)
        assert hers.pivot is not None
        assert math.isclose(leaves, (hers.pivot[0] + hers.pivot[1]) / 2, abs_tol=1e-9)
        assert any(abs(t - leaves) < 1e-9 for p in foll.passages for t in p.times)
        his = next(s for s in lead.shifts if abs(s.land - couple.steps[i].land) < 1e-9)
        assert math.isclose(his.t0, leaves, abs_tol=1e-9)
        assert his.t0 >= couple.steps[i].land - COUNTS[couple.steps[i].step.count]


@pytest.mark.parametrize("name", ["molinete_right", "molinete_left"])
def test_through_the_molinetes_her_pelvis_stays_where_the_content_puts_it(name):
    # SOLVER 20.10, items 8 and 9: 46.7 cm out of his run on both feet, and 42.5 out of his
    # turn, before; 40.99 and 40.93 at the most when built. SOLVER 20.11: not one number but
    # the content's: at most 4 cm further than couple.distance and the `open` in force, and
    # never beyond 56 cm (43 with today's 4 cm of opening).
    couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    gap = pelvis_gap(poses.leader, poses.follower)
    out = open_in_force(couple, poses.u) + hips_out_in_force(couple, poses.u)  # item 4
    wanted = MOTION.couple.distance + out
    assert (gap - wanted).max() <= 0.04
    assert gap.max() <= 0.56


def test_in_a_couple_turn_her_moving_foot_never_cuts_inside_the_arc():
    # SOLVER 5, "In a couple turn her feet go round him too": once in the air, her foot is
    # never nearer his pelvis than the arc from where it left to where it lands.
    couple = solve_figure(right_turn(), MOTION, lib=LIB)
    lead, foll = couple.leader, couple.follower
    moves = [
        mo
        for foot in ("LF", "RF")
        for mo in foll.tracks[foot]
        if isinstance(mo, Moving) and mo.orbit is not None and mo._orbits()
    ]
    assert moves
    for mo in moves:
        start = mo.at(mo.t_r).xy
        r0 = math.dist(start, lead.pelvis(mo.t_r))
        r1 = math.dist(mo.target, lead.pelvis(mo.land))
        for u in np.linspace(mo.t_r, mo.land, 30, endpoint=False):
            assert math.dist(mo.at(u).xy, lead.pelvis(u)) >= min(r0, r1) - 1e-6


def test_in_the_zigzag_he_waits_for_her_pivot():
    # SOLVER 5, "Zigzag": on a step where she pivots and he travels, his weight shift starts
    # when her pivot ends, not before: he does not walk into her while she turns. With flow
    # (SOLVER 18.9, C) he keeps moving through her flow pivots instead, so this is the solver
    # with flow off; her places are fitted with flow on, hence no `strict`.
    couple = solve_figure(LIB.figures["travelling_back_ochos"], BEFORE_FLOW, strict=False, lib=LIB)
    lead, foll = couple.leader, couple.follower
    assert lead.wait_for_her
    for i in lead.wait_for_her:
        her = next(r for r in foll.landings if r.index == i)
        his = next(s for s in lead.shifts if s.land == couple.steps[i].land)
        assert her.pivot is not None and his.t0 >= her.pivot[1] - 1e-9
    flowing = solve_figure(LIB.figures["travelling_back_ochos"], MOTION, lib=LIB)
    assert check(flowing, sample(flowing, MOTION), MOTION).failures == []


def test_around_keeps_the_distance_and_turns_the_short_way():
    still = lambda u: (0.0, 0.0)  # noqa: E731
    a, b = (0.35, 0.0), (0.35 * math.cos(2.0), 0.35 * math.sin(2.0))
    for s in np.linspace(0.0, 1.0, 11):
        p = around(still, 0.0, a, b, float(s), 0.5)
        assert math.hypot(*p) == pytest.approx(0.35)
    # From just below the x axis to just above the negative x axis: the short way is clockwise,
    # half way straight down.
    a, b = (0.35, -0.01), (-0.35, 0.01)
    mid = around(still, 0.0, a, b, 0.5, 0.5)
    assert mid[1] < -0.34


def test_5b_allows_her_turned_foot_before_a_turn_in_place():
    # SOLVER 8, 5b: from the landing aimed for after a small turn in place until the turn ends,
    # the lower limit drops by support_back (1 - cos a); the check reports it as a note.
    couple = solve_figure(LIB.figures["forward_ochos"], MOTION, strict=False, lib=LIB)
    report = check(couple, sample(couple, MOTION), MOTION)
    assert any(n.startswith("5b before a turn in place") for n in report.notes)
    # The same on the way out: her first pivot, out of neutral, until she lands on the other foot.
    # In the zigzag, where that pivot is a small one; with the embrace closed, as 5b is not
    # tested while it is open (the figure opens it 3 cm over the two quicks since flow).
    zigzag = LIB.figures["travelling_back_ochos"]
    closed = [
        s.model_copy(update={"leader": s.leader.model_copy(update={"open": None})})
        for s in zigzag.steps
    ]
    zigzag = zigzag.model_copy(update={"steps": closed})
    couple = solve_figure(zigzag, MOTION, strict=False, lib=LIB)
    report = check(couple, sample(couple, MOTION), MOTION)
    out = pivots_out(couple)
    first = next(r for r in couple.follower.landings if r.pivot is not None)
    assert out and out[0][0] == first.pivot[0] and out[0][1] == first.land
    assert all(t1 not in {e for _, _, e, _ in turns_in_place(couple)} for _, t1, _ in out)
    assert any(n.startswith("5b out of a small pivot") for n in report.notes)
    walk = solve_figure(LIB.figures["walk_in"], MOTION, lib=LIB)
    notes = check(walk, sample(walk, MOTION), MOTION).notes
    assert [n for n in notes if n.startswith("5b")] == []


def test_pivot_on_a_tight_cross_keeps_its_support():
    # The cross keeps its support point through a pivot: no jump of the pelvis.
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "cross", "cross": "front"}, None),
            ("S", {"foot": "LF", "action": "pivot", "pivot": {"degrees": 90}}, None),
        ]
    )
    couple = solve_figure(fig, MOTION, strict=False)
    poses = sample(couple, MOTION)
    assert couple.leader.landings[0].tight
    assert speeds(poses, "leader")[0] <= MOTION.checks.max_body_speed


def test_lower_is_held_and_counted_once():
    walk = [
        ("S", {"foot": "LF", "action": "fwd", "lower": 0.05}, {"foot": "RF", "action": "back"}),
        ("S", {"foot": "RF", "action": "fwd"}, {"foot": "LF", "action": "back"}),
        ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
    ]
    couple = solve_figure(figure(walk), MOTION, strict=False)
    poses = sample(couple, MOTION)
    leader = couple.leader
    assert leader.lower_at(4.0) == pytest.approx(0.05)  # held, not reset by the next steps
    d = poses.leader
    k = poses.index(4.0)
    drop = d.stand - d.pelvis[k, 2]
    assert drop == pytest.approx(0.05, abs=MOTION.checks.max_hip_drop_walk)  # not 0.10


def test_loop_check_sees_height():
    # A lower that is never undone: the clip ends lower than it starts and does not loop.
    fig = figure(
        [
            (
                "S",
                {"foot": "LF", "action": "change", "lower": 0.05},
                {"foot": "RF", "action": "change"},
            )
        ]
    )
    couple = solve_figure(fig, MOTION, strict=False)
    poses = sample(couple, MOTION)
    assert poses.loop["error"] >= 0.04
    assert any(f.startswith("12 loop") for f in check(couple, poses, MOTION).failures)


def test_hold_mid_stride_closes_the_free_foot():
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
            ("S", {"action": "hold"}, {"action": "hold"}),
            ("S", {"foot": "RF", "action": "fwd"}, {"foot": "LF", "action": "back"}),
        ]
    )
    couple = solve_figure(fig, MOTION)
    poses = sample(couple, MOTION)
    for dancer in (couple.leader, couple.follower):
        assert dancer.free_collected(2.0)  # closed on the hold's count
        assert (dancer.landings[1].action, dancer.landings[1].transfers) == ("close", False)
    report = check(couple, poses, MOTION)
    assert report.failures == []


def test_a_close_on_a_slow_arrives_during_the_slow():
    # SOLVER 19.3, 2: the closing foot lands close_late of the slow after its count, the weight
    # shift centred on that landing; the body arrives on the standing foot on the count.
    fig = figure(
        [
            ("Q", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
            (
                "Q",
                {"foot": "RF", "action": "side", "dir": "R"},
                {"foot": "LF", "action": "side", "dir": "L"},
            ),
            ("S", {"foot": "LF", "action": "close"}, {"foot": "RF", "action": "close"}),
        ]
    )
    couple = solve_figure(fig, MOTION)
    late = MOTION.timing.close_late * 2.0
    assert late > 0.0
    for dancer in (couple.leader, couple.follower):
        side, close = dancer.landings[1], dancer.landings[2]
        assert close.down == pytest.approx(2.0 + late)
        assert close.arrive == pytest.approx(2.0 + 2 * late)
        assert side.arrive == pytest.approx(2.0)  # passing the standing foot on the count
        foot = close.foot
        assert dancer.foot(foot, 2.0 + late - 0.05).contact is False
        assert math.dist(dancer.foot(foot, 2.0 + late).xy, close.target) < 1e-9
    report = check(couple, sample(couple, MOTION), MOTION)
    assert report.failures == []
    on_time = MOTION.model_copy(
        update={"timing": MOTION.timing.model_copy(update={"close_late": 0.0})}
    )
    before = solve_figure(fig, on_time)
    assert before.leader.landings[2].down is None
    assert before.leader.landings[1].arrive < 2.0


def test_test_17_measures_the_stop_between_any_two_weight_steps():
    # SOLVER 19.3, 4: the stillness of test 17 over every weight step after a weight step of
    # one figure, a note until checks.step_still_fails.
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "fwd"}, {"foot": "RF", "action": "back"}),
            ("S", {"foot": "RF", "action": "fwd"}, {"foot": "LF", "action": "back"}),
        ]
    )
    couple = solve_figure(fig, MOTION)
    poses = sample(couple, MOTION)
    assert [w[0] for w in weight_windows(couple, "leader")] == [1]
    report = check(couple, poses, MOTION)
    still = report.metrics["leader.step_still"]
    assert 0.0 < still < 2.0
    assert not any(f.startswith("17 steps") for f in report.failures)
    strict = MOTION.model_copy(
        update={
            "checks": MOTION.checks.model_copy(
                update={"step_still": still / 2, "step_still_fails": True}
            )
        }
    )
    assert any(f.startswith("17 steps") for f in check(couple, poses, strict).failures)


def test_a_change_of_weight_ends_a_run_without_stopping_the_turn():
    # SOLVER 19.6, 3 (19.8, 9): pivots on the left foot, then the right foot closes with weight
    # and a pivot the same way: one turn, the heading moving until that landing.
    p = {"foot": "LF", "action": "pivot", "pivot": {"degrees": 45}}
    fig = figure(
        [
            ("S", {"foot": "LF", "action": "side", "dir": "L"}, None),
            ("Q", p, None),
            ("Q", p, None),
            ("Q", p, None),
            ("Q", {"foot": "RF", "action": "close", "pivot": {"degrees": 45}}, None),
            ("S", {"foot": "LF", "action": "close", "weight": "none"}, None),
        ]
    )
    couple = solve_figure(fig, MOTION, strict=False)
    lead = couple.leader
    assert sorted(lead.runs) == [1, 2, 3, 4]
    assert lead.runs[4][3] == "last"
    change = next(r for r in lead.landings if r.index == 4)
    assert change.transfers and change.pivot == pytest.approx((lead.runs[4][0], change.land))
    u = np.linspace(lead.runs[1][0], change.land, 300)
    yaw = np.array([lead.yaw(float(t)) for t in u])
    assert (np.diff(yaw) > 0.0).all()
    assert math.degrees(yaw[-1] - yaw[0]) == pytest.approx(180.0)
    assert lead.weighted == "RF"
    report = check(couple, sample(couple, MOTION), MOTION)
    assert not [f for f in report.failures if f.startswith(("4 ", "6 ", "7"))]


def test_a_couple_turn_spreads_its_pivot_over_the_step():
    # SOLVER 19.5, 2: both dancers pivot the same way on a weight step: the heading turns from
    # the first stepping foot's release to the end of the last weight shift, one monotone
    # curve through the turning steps; the standing foot turns until each landing.
    fig = OLD.figures["cadencia_left_turn"]
    couple = solve_figure(fig, MOTION, lib=OLD)
    lead = couple.leader
    assert {0, 1, 2} <= lead.spread_turns
    first, last = lead.landings[0], lead.landings[2]
    t0 = first.land - 2.0 + MOTION.timing.slow.release * 2.0  # the first step: a window of 2
    t1 = last.land + MOTION.weight.turning * 2.0  # the last turning step is a slow
    assert lead.landings[1].pivot[1] == pytest.approx(lead.landings[1].land)
    u = np.linspace(t0, t1, 400)
    yaw = np.degrees([lead.yaw(float(t)) for t in u])
    rate = np.diff(yaw) / (u[1] - u[0])
    assert (rate > 0.0).all()  # turning left all through, no stop
    mean = (yaw[-1] - yaw[0]) / (t1 - t0)
    assert rate.max() <= 2.0 * mean
    assert check(couple, sample(couple, MOTION), MOTION).failures == []
    # Below couple.spread_from it is the swivel before the step, as before.
    high = MOTION.model_copy(
        update={"couple": MOTION.couple.model_copy(update={"spread_from": 31.0})}
    )
    assert solve_figure(fig, high, lib=OLD).leader.spread_turns == set()


def test_the_chest_leads_a_run_and_gives_it_back():
    # SOLVER 19.6, 4: the chest led on the first step of a run is ahead of the hips early in
    # the first pivot and back on them by the run's last landing.
    # Solved with a lead of 20 degrees, the value the item's 10 degrees were written for; the
    # figure itself leads with 15 (20 put her shoes into each other, SOLVER 19.9).
    fig = OLD.figures["molinete_left"]
    steps = [
        st.model_copy(update={"leader": st.leader.model_copy(update={"chest": 20.0})})
        if st.leader.chest == 15
        else st
        for st in fig.steps
    ]
    assert steps != list(fig.steps)
    couple = solve_figure(fig.model_copy(update={"steps": steps}), MOTION, lib=OLD)
    poses = sample(couple, MOTION)
    lead, d = couple.leader, poses.leader
    run = sorted(lead.runs)
    s0, s1 = lead.runs[run[0]][0], lead.runs[run[0]][1]
    chest, hips = np.unwrap(d.chest_yaw), np.unwrap(d.heading)
    k0, q = poses.index(s0), poses.index(s0 + 0.25 * (s1 - s0))
    ahead = (chest[q] - chest[k0]) - (hips[q] - hips[k0])
    assert math.degrees(ahead) >= 10.0
    end = poses.index(lead.runs[run[-1]][1])
    assert abs(math.degrees(chest[end] - hips[end])) <= 2.0


def test_a_long_turn_turns_the_foot_the_same_way():
    fig = figure([("S", {"foot": "LF", "action": "fwd", "turn": 190}, None)])
    couple = solve_figure(fig, MOTION, strict=False)
    leader = couple.leader
    u = np.linspace(-2.0, 0.0, 41)
    yaw = np.array([leader.foot("LF", float(t)).yaw for t in u])
    assert (np.diff(yaw) >= -1e-9).all()  # anticlockwise all the way, like the hips
    assert yaw[-1] - yaw[0] == pytest.approx(math.radians(190), abs=math.radians(1))


def test_overlapping_weight_shifts_do_not_jump():
    # Tuned so that each shift starts before the last has ended: the body carries on smoothly.
    slow = MOTION.model_copy(
        update={"weight": MOTION.weight.model_copy(update={"before": 0.6, "after": 0.6})}
    )
    couple = solve_figure(figure(WALK + WALK), slow, strict=False)
    poses = sample(couple, slow)
    d = poses.leader
    step = np.linalg.norm(np.diff(d.pelvis[:, :2], axis=0), axis=1)
    assert step.max() < 0.02  # under 1.2 m/s at the check tempo; a jump was 4.5 cm


def test_hold_cannot_turn_and_brush_has_no_place():
    with pytest.raises(ValueError, match="a hold cannot turn"):
        figure([("S", {"action": "hold", "turn": 90}, None)])
    with pytest.raises(ValueError, match="a brush has no place"):
        figure([("S", {"foot": "LF", "action": "brush", "place": {"x": 0.1, "y": 0.0}}, None)])


def test_shoe_segments_measure_their_gap():
    from tango_sergeant.anim.checks import segment_distance

    a = np.array([[0.0, 0.0], [0.0, 0.0]])
    b = np.array([[1.0, 0.0], [1.0, 0.0]])
    # parallel 10 cm apart, and crossing
    c = np.array([[0.0, 0.1], [0.5, -0.5]])
    d = np.array([[1.0, 0.1], [0.5, 0.5]])
    gap = segment_distance(a, b, c, d)
    assert abs(gap[0] - 0.1) < 1e-12
    assert gap[1] == 0.0


def test_the_step_out_of_the_cruzada_does_not_collect_into_his_foot():
    # SOLVER 4.3 (R1): out of a tight cross the free foot goes along the hips first; through the
    # collected position her right foot met his left foot coming forward.
    couple, poses = solved(LIB.figures["cruzada"])
    report = check(couple, poses, MOTION)
    assert report.metrics["shoe_gap_min"] >= MOTION.checks.shoe_gap
    assert "own_shoe_gap_min_follower" in report.metrics


def test_in_her_pivots_the_free_toe_stays_on_the_floor():
    # AUDIT second round, S2: the lessons keep the free foot touching the floor in a pivot.
    couple, poses = solved(LIB.figures["forward_ochos"])
    report = check(couple, poses, MOTION)
    # (Under 2 cm: 1.6 cm with flow, 1.4 before it.)
    assert 0.0 <= report.metrics["follower.pivot_free_toe_max"] < 0.02
    # He turns on one foot too since 2026-12-11 (he changes weight with each of her steps).
    assert 0.0 <= report.metrics["leader.pivot_free_toe_max"] < 0.015


def test_the_hips_twist_with_the_stepping_leg_and_the_chest_does_not():
    """SOLVER 4.4 contra-body: at a forward landing the pelvis is turned -sigma * contra from
    the heading; the chest yaw ignores the twist; the twist loops with the clip."""
    couple = solve_figure(LIB.figures["walk_in"], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    lead = poses.leader
    twist = lead.pelvis_yaw - lead.heading
    contra = math.radians(MOTION.hips.contra)
    for r in couple.leader.landings:
        if r.action != "fwd" or r.foot is None:
            continue
        k = int(np.argmin(np.abs(poses.u - r.land)))
        sigma = 1.0 if r.foot == "LF" else -1.0
        assert twist[k] == pytest.approx(-sigma * contra, abs=1e-6)
    assert twist[0] == pytest.approx(twist[-1], abs=1e-9)
    no_twist = MOTION.model_copy(update={"hips": MOTION.hips.model_copy(update={"contra": 0.0})})
    plain = sample(solve_figure(LIB.figures["walk_in"], no_twist, lib=LIB), no_twist)
    assert np.allclose(plain.leader.chest_yaw, lead.chest_yaw)


def test_a_replace_keeps_the_twist_of_the_landing_before():
    """SOLVER 4.4: the cadencia's changes of weight land where the foot stood; the pelvis keeps
    the twist of the rock forward instead of squaring up while the feet are split."""
    couple = solve_figure(LIB.figures["cadencia_in_place"], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    lead = poses.leader
    twist = lead.pelvis_yaw - lead.heading
    landings = sorted(
        (r for r in couple.leader.landings if r.foot is not None), key=lambda r: r.land
    )
    replaces = [i for i, r in enumerate(landings) if r.replace]
    assert replaces, "the cadencia has changes of weight in place"
    for i in replaces:
        if i == 0:
            continue
        k = int(np.argmin(np.abs(poses.u - landings[i].land)))
        before = int(np.argmin(np.abs(poses.u - landings[i - 1].land)))
        assert twist[k] == pytest.approx(twist[before], abs=1e-6)
    assert np.abs(twist).max() > 0.0


def test_the_lean_brings_the_chests_together_and_stops_at_its_limit():
    """SOLVER 4.5 and test 5b: in line the chest fronts end `press` into each other; with the
    hips further apart the lean stops at max_lean."""
    couple = solve_figure(LIB.figures["walk_in"], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    report = check(couple, poses, MOTION)
    assert report.metrics["chest_gap_min"] == pytest.approx(-MOTION.chest.press, abs=1e-6)
    assert not [f for f in report.failures if f.startswith("5b")]
    apart = MOTION.model_copy(update={"couple": MOTION.couple.model_copy(update={"distance": 0.6})})
    wide = sample(solve_figure(LIB.figures["walk_in"], apart, lib=LIB), apart)
    assert np.degrees(wide.leader.lean.max()) == pytest.approx(MOTION.chest.max_lean)


def test_the_bake_slides_the_hand_as_far_as_the_solver_allows():
    """SOLVER "Embrace": his right hand slides along her back up to embrace.hand_slide; the
    bake (run inside Blender, not importable here) keeps the same value as HAND_SLIDE."""
    import re
    from pathlib import Path

    bake = (
        Path(__file__).resolve().parents[1] / "src/tango_sergeant/anim/blender/bake.py"
    ).read_text(encoding="utf-8")
    found = re.search(r"^HAND_SLIDE = ([0-9.]+)$", bake, re.M)
    assert found and float(found.group(1)) == MOTION.embrace.hand_slide


def _lead_measures(couple, poses, motion):
    """Per travelling content step: (spine displacement / target, pelvis fraction, her ball
    fraction or None) at lead_at (SOLVER test 14)."""
    lead, foll = poses.leader, poses.follower
    tilt = lead.tilt()
    spine, alone = lead.spine(tilt), lead.spine(tilt - lead.intent)
    want = math.sin(math.radians(motion.lead.intent)) * lead.torso
    wins = windows(couple)
    hers = {r.index: r for r in couple.follower.landings}
    out = []
    for ld in leads(couple, motion):
        step = couple.steps[ld.index]
        if step.kind != "content" or ld.kind != "travel":
            continue
        k = poses.index(ld.t_at)
        unit = np.array([ld.dx, ld.dy]) / math.hypot(ld.dx, ld.dy)
        shown = float((spine[k, :2] - alone[k, :2]) @ unit) / want
        p0 = lead.pelvis[poses.index(ld.land - motion.weight.before * wins[ld.index]), :2]
        p1 = lead.pelvis[poses.index(ld.land + motion.weight.after * step.counts), :2]
        whole = float((p1 - p0) @ unit)
        pelvis = float((lead.pelvis[k, :2] - p0) @ unit) / whole if abs(whole) > 1e-6 else 0.0
        ball = None
        rec = hers.get(ld.index)
        if rec is not None and rec.foot is not None:
            path = foll.ball[rec.foot][
                poses.index(ld.land - wins[ld.index]) : poses.index(ld.land) + 1
            ]
            seg = np.linalg.norm(np.diff(path[:, :2], axis=0), axis=1)
            if seg.sum() > 0.03:
                ball = float(seg[: k - poses.index(ld.land - wins[ld.index])].sum() / seg.sum())
        out.append((ld.index, shown, pelvis, ball))
    return out


@pytest.mark.parametrize(("kind", "name"), ALL, ids=[n for _, n in ALL])
def test_14_the_lead_comes_first(kind, name):
    couple, poses = solved_content(kind, name)
    for index, shown, pelvis, ball in _lead_measures(couple, poses, MOTION):
        assert shown == pytest.approx(1.0, abs=0.10), index
        assert pelvis < 0.05, index
        assert ball is None or ball < 0.5, index


def test_14_without_the_intention_nothing_else_moves():
    couple = solve_figure(LIB.figures["salida"], MOTION, lib=LIB)
    still = MOTION.model_copy(update={"lead": MOTION.lead.model_copy(update={"intent": 0.0})})
    a, b = sample(couple, MOTION), sample(couple, still)
    assert not b.leader.intent.any() and a.leader.intent.any()
    for x, y in ((a.leader, b.leader), (a.follower, b.follower)):
        assert np.array_equal(x.pelvis, y.pelvis)
        assert np.array_equal(x.lean, y.lean)
        for f in ("LF", "RF"):
            assert np.array_equal(x.ball[f], y.ball[f])


def test_14_every_step_has_a_lead_and_the_cruzada_close_settles():
    couple = solve_figure(LIB.figures["cruzada"], MOTION, lib=LIB)
    doc = json.loads(steps_json(couple, MOTION))
    assert all(s["lead"]["kind"] in ("travel", "settle", "stop") for s in doc["steps"])
    content = [s["lead"] for s in doc["steps"] if s["kind"] == "content"]
    assert [c["kind"] for c in content] == ["travel", "settle"]
    for c in content:
        assert c["from"] < c["at"]


def test_her_left_arm_reaches_the_bake():
    # AUDIT finding 3: the bake places her left arm on his back by embrace.her_left, which goes
    # to it in poses.json, so a value tried with --set shows in the render.
    couple = solve_figure(LIB.figures["walk_in"], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    doc = json.loads(poses_json(poses, MOTION))
    assert doc["her_left"] == MOTION.embrace.her_left.model_dump()
    low = MOTION.embrace.her_left.model_copy(update={"elbow_up": -0.10})
    tried = MOTION.model_copy(
        update={"embrace": MOTION.embrace.model_copy(update={"her_left": low})}
    )
    assert json.loads(poses_json(poses, tried))["her_left"]["elbow_up"] == -0.10
    assert "her_left" not in json.loads(poses_json(poses))
    # ... and so do the embrace's give values (SOLVER 13), on since 13.6.
    assert doc["give"] == {
        "on": True,
        "from": 0.03,
        "speed": 0.6,
        "far_above_elbow": 0.05,
        "elbow_out": 0.12,
        "elbow_up": 0.08,
        "rule": "reach",
        "reach": {"lo": 0.55, "hi": 0.90},
        "return_facing": 10.0,
        "leave_facing": 14.0,
    }


def test_collect_brings_the_foot_in_before_it_steps_out_again():
    # SOLVER 19.1: in the back ochos he steps to the side, collects while she pivots and steps
    # to the side again. His right foot is to land where it already stands; with `collect` it
    # still comes in beside the left foot on the way. Without the field it stays planted.
    from tango_sergeant.choreo.model import RoleStep

    fig = LIB.figures["back_ochos"]
    assert [st.leader.collect for st in fig.steps] == [False, True, True, True, False]
    lead = solve_figure(fig, MOTION, lib=LIB).leader
    second = solve_figure(fig, MOTION, lib=LIB).steps[1].land
    u = np.linspace(second - 2.0, second, 200)
    gap = [
        math.hypot(
            lead.foot("RF", x).x - lead.foot("LF", x).x, lead.foot("RF", x).y - lead.foot("LF", x).y
        )
        for x in u
    ]
    assert min(gap) < 0.6 * gap[0]  # it came in
    assert gap[-1] == pytest.approx(gap[0], abs=0.08)  # and went out again
    plain = [
        st.model_copy(update={"leader": st.leader.model_copy(update={"collect": False})})
        for st in fig.steps
    ]
    still = solve_figure(fig.model_copy(update={"steps": plain}), MOTION, lib=LIB).leader
    gap = [
        math.hypot(
            still.foot("RF", x).x - still.foot("LF", x).x,
            still.foot("RF", x).y - still.foot("LF", x).y,
        )
        for x in u
    ]
    assert min(gap) > 0.9 * gap[0]
    with pytest.raises(ValueError, match="collect"):
        RoleStep(foot="LF", action="close", collect=True)


# --- The owner's corrections of 2026-12-13 (docs/DANCE_RULES.md) ---------------------------


def _report(name):
    couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    return couple, check(couple, sample(couple, MOTION), MOTION)


def test_direct_belongs_to_a_travelling_step_and_excludes_collect():
    side = {"foot": "RF", "action": "side", "dir": "R"}
    assert RoleStep.model_validate({**side, "direct": True}).direct
    with pytest.raises(ValidationError, match="direct"):
        RoleStep.model_validate({**side, "direct": True, "collect": True})
    with pytest.raises(ValidationError, match="direct"):
        RoleStep.model_validate({"foot": "RF", "action": "close", "direct": True})


def test_a_direct_step_goes_straight_from_where_the_foot_stands():
    # SOLVER 20.7: his right foot, behind him after the rock, would go to its landing through
    # the collected point beside his left foot, where her front foot stands (the owner: "he
    # kicks her"). With `direct` it goes in one line, and without it by the old way.
    fig = LIB.figures["cadencia_left_turn"]
    assert fig.steps[1].leader.direct and fig.steps[1].leader.action == "side"

    def mode(figure):
        lead = solve_figure(figure, MOTION, strict=False, lib=LIB).leader
        land = lead.landings[1].land
        return next(
            mo.mode for mo in lead.tracks["RF"] if isinstance(mo, Moving) and mo.land == land
        )

    assert mode(fig) == "onward"
    steps = list(fig.steps)
    steps[1] = steps[1].model_copy(
        update={"leader": steps[1].leader.model_copy(update={"direct": False})}
    )
    assert mode(fig.model_copy(update={"steps": steps})) == "path"


@pytest.mark.parametrize(
    ("name", "least"), [("cadencia_left_turn", 0.03), ("cadencia_left_half_turn", 0.02)]
)
def test_the_cadencia_turn_steps_to_the_side(name, least):
    # The owner, 2026-12-13: "imagine cadenzia with a rotation when the back foot loses the
    # weight it does a step to the side." The rock is the cadencia's own, without a turn; the
    # foot left behind steps out to the side; and the partners' shoes, which passed 0.4 cm
    # apart, stay this far apart (check 7b's measure).
    fig = LIB.figures[name]
    rock, side = fig.steps[0].leader, fig.steps[1].leader
    assert (rock.action, rock.pivot) == ("fwd", None)
    assert (side.foot, side.action, side.direct) == ("RF", "side", True)
    _, report = _report(name)
    assert report.failures == []
    # The turn's own steps: the clip's exit is two walks, which since 2026-12-13 are 1.4
    # strides long and pass 0.7 cm from her standing foot (check 7b holds that, above). The
    # limit here was set with the walks at one stride, so that is what it is measured with.
    from tango_sergeant.cli import _with_steps

    walk = [f"walk_in.{i}.{role}.stride=1.0" for i in (0, 1) for role in ("leader", "follower")]
    lib = _with_steps(LIB, walk)
    couple = solve_figure(lib.figures[name], MOTION, lib=lib)
    turn = check(couple, sample(couple, MOTION), MOTION)
    assert turn.failures == []
    assert turn.metrics["shoe_gap_min"] >= least


def test_the_cadencia_is_one_step_and_three_weights():
    # The owner, 2026-12-13: "you cadenzia with left then immediately cadenzia with" right,
    # "you don't do a in-step in between": no foot steps after the rock, and in seq2 the
    # cadencia on the right foot follows the one on the left with nothing between.
    for name in ("cadencia_in_place", "cadencia_in_place_right"):
        steps = LIB.figures[name].steps
        assert [s.leader.action for s in steps] == ["fwd", "change", "change"]
        assert [s.follower.action for s in steps] == ["back", "change", "change"]
    items = [getattr(item, "figure", None) for item in LIB.sequences["seq2"].items]
    at = items.index("cadencia_in_place")
    assert items[at + 1] == "cadencia_in_place_right"


def test_the_leader_steps_to_the_side_in_the_forward_ochos():
    # The owner, 2026-12-13: "Again the guy STEPS to the side", and asked which ochos:
    # "Parallel, step every ocho". With each of her four ochos his free foot steps out to the
    # side, left, right, left, right (the opposite foot to hers), and takes the weight; his
    # feet are twice as far apart as when he closed on every step (16 cm).
    steps = LIB.figures["forward_ochos"].steps
    sides = (("LF", "RF", 0.16), ("RF", "LF", -0.18), ("LF", "RF", 0.18), ("RF", "LF", -0.14))
    for step, (foot, hers, y) in zip(steps[:4], sides, strict=True):
        assert step.leader.action == "side" and step.leader.transfers
        assert (step.leader.foot, step.follower.foot) == (foot, hers)
        assert step.leader.place.y == pytest.approx(y)
        assert step.follower.action == "fwd"
    couple, report = _report("forward_ochos")
    assert report.failures == []
    assert report.metrics["shoe_gap_min"] > 0.005  # check 7b's limit; 0.8 cm here (1.9 at 12 cm)
    poses = sample(couple, MOTION)
    apart = np.linalg.norm(poses.leader.ball["LF"] - poses.leader.ball["RF"], axis=1)
    assert apart.max() > 0.30
    # At every landing the feet are apart: nobody steps on the spot. (In place each foot
    # comes back near where it stood, so the measure is the feet, not the foot's travel.)
    hers = np.linalg.norm(poses.follower.ball["LF"] - poses.follower.ball["RF"], axis=1)
    for rec in couple.leader.landings[:4]:
        assert apart[poses.index(rec.land)] > 0.28
    for rec in couple.follower.landings[:4]:
        assert hers[poses.index(rec.land)] > 0.14


def test_both_partners_move_fully_in_the_turns():
    # The owner, 2026-12-13: "She doesn't do enough either", "Thats the problem they BOTH
    # don't do enough". In the molinetes her forward and back steps go along the circle: her
    # hips turn from her chest (35 to 60 degrees written, over 45 reached), where she had gone
    # round him square, 20 degrees at most. In the forward ochos his hips turn 70 degrees
    # from side to side.
    for name in ("molinete_left", "molinete_right"):
        steps = LIB.figures[name].steps
        hers = [s.follower for s in steps]
        around = [rs for rs in hers if rs.turn and rs.action in ("fwd", "back")]
        assert len(around) >= 3
        assert all(rs.pivot is not None and abs(rs.pivot.degrees) >= 35 for rs in around)
        couple, report = _report(name)
        assert report.failures == []
        poses = sample(couple, MOTION)
        twist = np.degrees(poses.follower.chest_yaw - poses.follower.pelvis_yaw)
        twist = (twist + 180.0) % 360.0 - 180.0
        assert np.abs(twist).max() > 45


@pytest.mark.parametrize(
    ("name", "least"),
    [("walk_in", 0.55), ("walk_in_right", 0.55), ("walk_out", 0.55), ("cadencia_in_place", 0.40)],
)
def test_the_walks_and_the_rock_are_a_dancers_size(name, least):
    # The owner, 2026-12-13: "more gusto :)". The walks are 1.4 strides (60 cm between the
    # feet on these bodies, 43 until then; the lesson's couple about 65 to 80) and the
    # cadencia's rock 42 cm (28 until then; the lesson's 50 to 60). Each role's feet are this
    # far apart as each of its steps lands, and nothing fails.
    couple, report = _report(name)
    assert report.failures == []
    poses = sample(couple, MOTION)
    for role in ("leader", "follower"):
        d = poses.dancer(role)
        own = [r for r in couple.dancer(role).landings if couple.steps[r.index].figure == name]
        assert own
        for r in own:
            k = poses.index(r.land)
            assert math.dist(d.ball["LF"][k][:2], d.ball["RF"][k][:2]) > least


@pytest.mark.parametrize(("name", "way"), [("molinete_left", 1), ("molinete_right", -1)])
def test_his_chest_leads_his_hips_into_the_molinete(name, way):
    # SOLVER 20.10, item 4, as ruled: his chest goes with her and his hips come after. His
    # first two-foot pivot is 25 degrees with his chest 20 the way of the turn, the fourth 65
    # with his chest back: from half a count after the first to the third's landing his chest
    # is 18 degrees or more ahead of his hips (it was 3 to 17 behind), and she is ahead of
    # his hips too. Nothing fails.
    steps = LIB.figures[name].steps
    both = [i for i, s in enumerate(steps) if s.leader.pivot and s.leader.pivot.feet == "both"]
    assert [steps[i].leader.pivot.degrees * way for i in both] == [25, 45, 45, 65]
    assert [steps[i].leader.chest for i in both] == [20 * way, None, None, 0]
    couple, report = _report(name)
    assert report.failures == []
    poses = sample(couple, MOTION)
    first = next(s for s in couple.steps if s.figure == name and s.step_in_figure == both[0])
    third = next(s for s in couple.steps if s.figure == name and s.step_in_figure == both[2])
    a, b = poses.index(first.land + 0.5), poses.index(third.land)
    lead, foll = poses.leader, poses.follower
    ahead = np.degrees(lead.chest_yaw[a : b + 1] - lead.heading[a : b + 1]) * way
    ahead = (ahead + 180.0) % 360.0 - 180.0
    assert ahead.min() >= 18
    to_her = foll.pelvis[a : b + 1, :2] - lead.pelvis[a : b + 1, :2]
    bearing = np.degrees(np.arctan2(to_her[:, 1], to_her[:, 0]) - lead.heading[a : b + 1]) * way
    bearing = (bearing + 180.0) % 360.0 - 180.0
    assert bearing.min() > 5


def test_back_ochos_are_larger_and_her_chest_has_met_him_before_her_foot_turns(monkeypatch):
    # SOLVER 20.10, item 3. His side steps are 30 cm and his chest 15 degrees (20 and 12 until
    # 2026-12-13, which was as far as check 15c let them go). 15c asked her chest for 10
    # degrees in the room before her foot turns; here it starts 11.3 degrees off him and he
    # comes 6.2 toward it with his own step, so it turns 4.2 and faces him (0.8 off) when the
    # foot starts: it has gone first, and has nothing left to turn. 15c passes a chest that is
    # within CHEST_THERE of him at that moment, and still fails this one without that.
    from tango_sergeant.anim import checks

    lead = [s.leader for s in LIB.figures["back_ochos"].steps[:4]]
    assert [rs.place.y for rs in lead] == [0.30, -0.30, 0.30, -0.30]
    assert [rs.chest for rs in lead] == [15, -15, 15, 0]
    couple, report = _report("back_ochos")
    assert report.failures == []
    poses = sample(couple, MOTION)
    assert checks.torso_hips_leg(couple, poses, MOTION, {}) == []
    monkeypatch.setattr(checks, "CHEST_THERE", 0.0)
    found = checks.torso_hips_leg(couple, poses, MOTION, {})
    assert [text for kind, text in found if kind == "fail" and text.startswith("15c")]


def test_his_side_steps_in_the_forward_ochos_do_not_collect():
    # The owner, 2026-12-07: "he steps to side but doesn't collect then changes weight and
    # again doesn't collect". SOLVER 20.10, ruling of 2026-12-14: his foot coming in crossed
    # hers in the air and held his chest at 12 degrees; going straight out it turns 16 and
    # her first three steps land with her feet 22, 33 and 29 cm apart (16, 25, 25 before).
    # At 20 degrees (33 and 33 cm) the bake put their heads 2 cm into each other.
    steps = LIB.figures["forward_ochos"].steps
    lead = [s.leader for s in steps[:4]]
    assert [rs.action for rs in lead] == ["side"] * 4
    assert [bool(rs.direct) for rs in lead] == [False, True, True, True]
    assert not any(rs.collect for rs in lead)
    # 2026-12-14, SOLVER 20.11 item 13: 12 with her second ocho (16) and 12 cm of opening
    # (7): the heads touched as she landed in front of him at count 2.
    assert [rs.chest for rs in lead] == [-16, 12, -16, 0]
    couple, report = _report("forward_ochos")
    assert report.failures == []
    poses = sample(couple, MOTION)
    her = poses.dancer("follower")
    # 2026-12-14, SOLVER 20.12, written: the hips go out 5 cm and the embrace opens 16, 15
    # and 14 cm; her feet are 29, 46 and 44 cm apart as her first three steps land (22, 35,
    # 32) and her pelvis goes 152 cm (116). The lesson's are 55 to 60.
    for rec, least in zip(couple.follower.landings[:3], (0.27, 0.44, 0.42), strict=True):
        i = poses.index(rec.land)
        assert np.linalg.norm(her.ball["LF"][i, :2] - her.ball["RF"][i, :2]) >= least
    assert _pelvis_path(couple, poses, "follower") >= 1.45
    assert [rs.hips_out for rs in lead] == [0.05, None, None, 0]


def _pelvis_path(couple, poses, role):
    u = np.asarray(poses.u)
    p = poses.dancer(role).pelvis[(u >= 0) & (u <= couple.content_counts)]
    return float(np.linalg.norm(np.diff(p[:, :2], axis=0), axis=1).sum())


def test_the_travelling_forward_ochos_travel_as_far_as_a_walk():
    # SOLVER 20.12, gap 1 (2026-12-14): they were half the lessons' size and went 8 and 9 cm
    # a count, less than any walk. His steps back are 30 to 32 cm (20 to 24) and the hips go
    # out 9 cm: her feet are 40 and 41 cm apart at her second and third landings (30, 32),
    # his pelvis goes 107 cm and hers 124 (84, 92). Guessed sizes: the lessons have no
    # forward ochos that travel.
    couple, report = _report("travelling_forward_ochos")
    assert report.failures == []
    poses = sample(couple, MOTION)
    her = poses.dancer("follower")
    for rec, least in zip(couple.follower.landings[1:3], (0.39, 0.40), strict=True):
        i = poses.index(rec.land)
        assert np.linalg.norm(her.ball["LF"][i, :2] - her.ball["RF"][i, :2]) >= least
    assert _pelvis_path(couple, poses, "leader") >= 1.05
    assert _pelvis_path(couple, poses, "follower") >= 1.20


def test_the_zigzag_turns_her_hips_past_a_quarter_between_steps():
    # The owner, 2026-12-13: "ochos are infinity simbols she needs to travel and turn". Her
    # hips turn 65 to 75 degrees to either side of facing him (60 until then), and she still
    # travels: every step of hers is a step back.
    # Asked about the notes' "start QQ", the owner: "All slows" (the turns fit a quick since
    # SOLVER 20.8, 1: test_flow).
    steps = LIB.figures["travelling_back_ochos"].steps
    turns = [s.follower.pivot.degrees for s in steps]
    assert sum(turns) == 0
    assert [abs(d) >= 130 for d in turns] == [False, True, True, False]
    assert abs(turns[0]) > 60
    assert [s.count for s in steps] == ["S", "S", "S", "S"]  # the owner: "All slows"
    assert all(s.follower.action == "back" for s in steps)
    assert _report("travelling_back_ochos")[1].failures == []


@pytest.mark.parametrize(("name", "foot"), [("molinete_left", "LF"), ("molinete_right", "RF")])
def test_the_molinete_has_one_hook_and_his_shoes_stay_apart(name, foot):
    # The owner: "Molinette only one hook" (2026-12-06), "there needs to be a hook.. let's
    # travel then do molinette too" (2026-12-13). One hook with weight, entered from a walk,
    # undone by a half turn on both feet; and his own shoes, which stood 9 cm into each other
    # in the hook of 2026-12-06 ("physically impossible"), never meet (check 7c).
    fig = LIB.figures[name]
    hooks = [i for i, s in enumerate(fig.steps) if s.leader.action == "cross"]
    assert len(hooks) == 1
    hook = fig.steps[hooks[0]].leader
    assert (hook.foot, hook.cross, hook.weight) == (foot, "behind", None)
    both = [
        s.leader.pivot.degrees
        for s in fig.steps
        if s.leader.pivot and s.leader.pivot.feet == "both"
    ]
    assert abs(sum(both)) == 180
    walked = fig.lead_in == "walk_in" or fig.steps[0].leader.action == "fwd"
    assert walked and hooks[0] >= 1
    _, report = _report(name)
    assert report.failures == []
    assert not [w for w in report.warnings if w.startswith("7c") and "leader" in w]


def test_anim_check_prints_how_far_apart_the_partners_shoes_are():
    # SOLVER 20.8, 3: test 7b's measure (the partners' shoes in plan at the nearest), printed.
    from typer.testing import CliRunner

    from tango_sergeant.cli import app

    result = CliRunner().invoke(app, ["anim", "check", "walk_in"])
    assert result.exit_code == 0, result.output
    gap = _report("walk_in")[1].metrics["shoe_gap_min"]
    assert f"shoes {gap * 100:.1f} cm apart" in result.output


def test_anim_check_takes_a_step_and_says_where_the_shoes_meet():
    # SOLVER 20.10, item 1 (not built): `--step` on `tango anim check`, and test 7b names
    # whether each of the two shoes is on the floor or in the air where they meet. With his
    # chest at 20 degrees in the forward ochos as they were until 2026-12-14 (his side steps
    # collecting) the shoes meet with both feet in the air.
    from typer.testing import CliRunner

    from tango_sergeant.cli import app

    chest = [f"forward_ochos.{i}.leader.chest={c}" for i, c in enumerate((-20, 20, -20))]
    old = [
        f"forward_ochos.{i}.leader.{k}" for i in (1, 2, 3) for k in ("direct=false", "collect=true")
    ]
    args = ["anim", "check", "forward_ochos"]
    for item in old + chest:
        args += ["--step", item]
    result = CliRunner().invoke(app, args)
    assert result.exit_code == 1, result.output
    assert "leader LF (in the air) and follower RF (in the air)" in result.output
