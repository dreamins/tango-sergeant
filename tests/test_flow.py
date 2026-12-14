"""SOLVER 18.8 and 18.9: her landing aimed at his frame as his step leaves it; flow."""

import math

import numpy as np
import pytest

from old_figures import old_library
from tango_sergeant.anim.checks import check, flow_measure, travelling
from tango_sergeant.anim.curves import progress, rotate
from tango_sergeant.anim.output import poses_json
from tango_sergeant.anim.params import load_motion
from tango_sergeant.anim.pose import sample
from tango_sergeant.anim.solve import (
    Moving,
    Passage,
    figure_steps,
    flow_interval,
    flow_pivot,
    flow_runs,
    flow_steps,
    near_span,
    pass_velocities,
    solve_drill,
    solve_figure,
)
from tango_sergeant.choreo import load_library
from tango_sergeant.choreo.model import RoleStep

LIB = load_library()
# The figures of 2026-12-12 that flow's mechanisms are tested on (tests/fixtures).
OLD = old_library(LIB)
MOTION = load_motion()


def _with(motion, section: str, **values):
    part = getattr(motion, section).model_copy(update=values)
    return motion.model_copy(update={section: part})


AIM_OWN = _with(MOTION, "couple", aim_next_pivot=False)
AIM_NEXT = _with(MOTION, "couple", aim_next_pivot=True)


def test_step_yaw_leaves_out_a_later_lone_pivot():
    # forward_ochos: he pivots on every step and has no `turn`, so as his step leaves his frame
    # (her target's time) the heading through his own step is his heading at its landing.
    couple = solve_figure(LIB.figures["forward_ochos"], AIM_OWN, lib=LIB)
    lead = couple.leader
    started = 0
    for rec in couple.follower.landings:
        if not rec.transfers:
            continue
        duration = couple.steps[rec.index].counts
        t = rec.land + MOTION.weight.after * duration
        own = lead.step_yaw(t, rec.index)
        assert own == pytest.approx(lead.yaw(rec.land), abs=1e-9)
        if abs(lead.step_yaw(t) - own) > math.radians(1.0):
            started += 1  # his next pivot has begun by then
    assert started >= 3


def test_aim_next_pivot_moves_her_landings_only_where_he_pivots_alone():
    def targets(name, motion):
        # Not strict: the library's places are fitted to the aim production uses (AIM_OWN), so
        # with the other aim her landings may be further off than a figure is allowed.
        couple = solve_figure(LIB.figures[name], motion, strict=False, lib=LIB)
        return [r.target for r in couple.follower.landings if r.target is not None]

    for name in ("walk_in", "molinete_left"):  # no lone pivot of his: a run, or none
        assert targets(name, AIM_OWN) == targets(name, AIM_NEXT)
    own, nxt = targets("forward_ochos", AIM_OWN), targets("forward_ochos", AIM_NEXT)
    assert max(math.dist(a, b) for a, b in zip(own, nxt, strict=True)) > 0.03


def _rs(action, degrees=None, **extra):
    data = {"foot": "LF", "action": action, **extra}
    if degrees is not None:
        data["pivot"] = {"degrees": degrees}
    return RoleStep.model_validate(data)


def test_a_flow_pivot_is_one_foot_on_a_weight_step_after_a_weight_step():
    walked = _rs("fwd")
    assert flow_pivot(_rs("fwd", 45), walked, 45.0)
    assert flow_pivot(_rs("close", -64), walked, 45.0)
    assert not flow_pivot(_rs("fwd", 44), walked, 45.0)  # too small
    assert not flow_pivot(_rs("fwd", 90), None, 45.0)  # the clip's start
    assert not flow_pivot(_rs("fwd", 90), _rs("hold"), 45.0)  # out of a hold
    assert not flow_pivot(_rs("pivot", 90), walked, 45.0)  # a turn in place
    assert not flow_pivot(_rs("close", 90, weight="none"), walked, 45.0)  # takes no weight


def test_flow_runs_go_from_the_landing_before_to_the_last_landing():
    steps = figure_steps(OLD.figures["forward_ochos"])
    # Her first pivot is out of the clip's start; her next three flow. His 36 and -32 are under
    # flow.from; in the ochos that travel his -50 flows and his 40 does not.
    assert flow_steps(steps, "follower", 45.0) == {1, 2, 3}
    assert flow_steps(steps, "leader", 45.0) == set()
    assert flow_steps(steps, "leader", 30.0) == {1, 2}
    # Today's forward ochos (he steps to the side with every ocho): his 60 and -60 flow, his
    # 35 back to the front is under flow.from.
    today = figure_steps(LIB.figures["forward_ochos"])
    assert flow_steps(today, "follower", 45.0) == {1, 2, 3}
    assert flow_steps(today, "leader", 45.0) == {1, 2}
    travelling = figure_steps(LIB.figures["travelling_forward_ochos"])
    assert flow_steps(travelling, "leader", 45.0) == {2}
    assert flow_runs(steps, MOTION.first_window, {1, 2, 3}) == [(0.0, 6.0)]
    assert flow_runs(steps, MOTION.first_window, {1, 3}) == [(0.0, 2.0), (4.0, 6.0)]
    assert flow_runs(steps, MOTION.first_window, set()) == []
    # In seq1 the cross before the ochos takes weight, so her first pivot would flow too, were
    # it not 40 degrees (under flow.from) since 2026-12-11.
    couple = solve_drill(LIB.sequences["seq1"], LIB, MOTION)
    first = next(i for i, s in enumerate(couple.steps) if s.figure == "forward_ochos")
    assert first not in flow_steps(couple.steps, "follower", 45.0)
    assert first in flow_steps(couple.steps, "follower", 40.0)


def test_flow_measure_finds_the_fastest_turn_and_the_longest_stop():
    spc = 10
    u = np.arange(0, 4.0 + 1e-9, 1 / spc)

    class D:
        pass

    d = D()
    x = np.where(u < 1.0, u * 0.2, np.where(u < 2.0, 0.2, 0.2 + (u - 2.0) * 0.2))
    d.pelvis = np.column_stack([x, np.zeros_like(u), np.ones_like(u)])
    d.pelvis_yaw = np.radians(np.where(u < 3.0, 0.0, (u - 3.0) * 300.0))
    fastest, fast_at, still, still_at = flow_measure(u, d, [(0.0, 4.0)], 0.05, spc)
    assert fastest == pytest.approx(300.0)
    assert fast_at >= 3.0
    assert still == pytest.approx(1.0) and still_at == pytest.approx(1.0)
    # Outside the runs nothing counts.
    assert flow_measure(u, d, [(2.0, 2.9)], 0.05, spc)[0] == 0.0
    # The stop only inside its own stretches, and it ends where one does; the turn as before.
    fastest, _, still, still_at = flow_measure(u, d, [(0.0, 4.0)], 0.05, spc, [(1.5, 3.0)])
    assert fastest == pytest.approx(300.0)
    assert still == pytest.approx(0.5) and still_at == pytest.approx(1.5)
    assert flow_measure(u, d, [(0.0, 4.0)], 0.05, spc, [])[2] == 0.0


FLOW = _with(AIM_OWN, "flow", apply=True)
STILL = _with(AIM_OWN, "flow", apply=False)


def test_flow_interval_is_its_share_of_the_window():
    assert flow_interval(4.0, 2.0, FLOW) == pytest.approx(
        (4.0 + 2.0 * FLOW.flow.start, 4.0 + 2.0 * FLOW.flow.end)
    )


@pytest.mark.parametrize("name", ["walk_in", "cruzada", "baldosa", "cadencia_right_turn"])
def test_no_flow_pivot_no_change(name):
    a = sample(solve_figure(LIB.figures[name], FLOW, lib=LIB), FLOW)
    b = sample(solve_figure(LIB.figures[name], STILL, lib=LIB), STILL)
    assert poses_json(a, FLOW) == poses_json(b, STILL)


def test_a_flow_pivot_turns_over_the_whole_transition_evenly():
    couple = solve_figure(LIB.figures["back_ochos"], FLOW, lib=LIB)
    foll = couple.follower
    flows = sorted(foll.flows)
    assert flows == [1, 2, 3]
    wins = [2.0] * len(couple.steps)
    for i in flows:
        rec = next(r for r in foll.landings if r.index == i)
        a = rec.land - wins[i]
        assert rec.pivot == pytest.approx(flow_interval(a, wins[i], FLOW))
        turn = next(t for t in foll.turns if t.pivot_of == i)
        assert turn.late == 1.0
        mid = (rec.pivot[0] + rec.pivot[1]) / 2
        assert turn.at(mid) == pytest.approx(turn.delta / 2)


def test_the_free_foot_turns_only_as_far_as_it_has_come_in():
    couple = solve_figure(LIB.figures["back_ochos"], FLOW, lib=LIB)
    foll = couple.follower
    rec = next(r for r in foll.landings if r.index == 2)
    moving = next(m for m in foll.tracks[rec.foot] if isinstance(m, Moving) and m.land == rec.land)
    assert moving.comes_in
    # Still on the floor where it was while the standing foot has begun to turn.
    start = moving.at(moving.a)
    during = moving.at(moving.t_r - 1e-6)
    assert moving.spin.angle(moving.t_r) > 0.0 or moving.spin.angle(moving.t_r) < 0.0
    assert (during.x, during.y, during.yaw) == pytest.approx((start.x, start.y, start.yaw))
    assert during.contact
    # On its target at the landing, turned all the way.
    end = moving.at(moving.land)
    assert (end.x, end.y) == pytest.approx(moving.target)
    assert end.yaw == pytest.approx(moving.yaw_end)


def test_test_17_fails_with_flow_fails_and_is_a_note_without():
    couple = solve_figure(LIB.figures["back_ochos"], MOTION, lib=LIB)
    poses = sample(couple, MOTION)
    assert MOTION.checks.flow_fails
    report = check(couple, poses, MOTION)
    assert report.metrics["flow_turn_max"] > 0.0 and "flow_still_max" in report.metrics
    assert not [f for f in report.failures if f.startswith("17")]
    strict = _with(MOTION, "checks", flow_turn=1.0)
    report = check(couple, poses, strict)
    assert [f for f in report.failures if f.startswith("17 flow")]
    metric = _with(MOTION, "checks", flow_turn=1.0, flow_fails=False)
    report = check(couple, poses, metric)
    assert not [f for f in report.failures if f.startswith("17")]
    assert [n for n in report.notes if n.startswith("17 flow")]


def test_runs_are_the_steps_solved_as_flow_pivots():
    # A couple turn is not solved as a flow pivot: her steps round him in the cadencia half
    # turn are flow pivots on the content and outside every run.
    figure = LIB.figures["cadencia_left_half_turn"]
    steps = figure_steps(figure)
    assert flow_steps(steps, "leader", 45.0) | flow_steps(steps, "follower", 45.0)
    couple = solve_figure(figure, MOTION, lib=LIB)
    assert not couple.leader.flows and not couple.follower.flows
    report = check(couple, sample(couple, MOTION), MOTION)
    assert "flow_turn_max" not in report.metrics


def _flow_report(name, motion=MOTION, lib=LIB):
    couple = solve_figure(lib.figures[name], motion, lib=lib)
    poses = sample(couple, motion)
    return couple, poses, check(couple, poses, motion)


def test_a_landing_travels_with_its_balls_apart():
    # Today's forward_ochos: he steps to the side with every ocho, so all four of his steps
    # travel. Since 2026-12-14 (the embrace 14 cm open with her first step) her first lands
    # 22 cm from the other foot, over the 20 that counts as travelling, so all four of hers
    # travel too and check 17 now watches her first step as well; until then it landed 15
    # to 16 cm away and only her other three counted.
    couple, poses, report = _flow_report("forward_ochos")
    assert travelling(couple, poses, "leader", MOTION.checks.flow_travel) == {0, 1, 2, 3}
    assert travelling(couple, poses, "follower", MOTION.checks.flow_travel) == {0, 1, 2, 3}
    # forward_ochos as on 2026-12-12: he closes beside his standing foot (balls 15 to 16 cm
    # apart) and does not travel; her second and third steps do (27 and 25 cm), her first
    # lands 11 cm from the other foot and her last 18.
    couple, poses, report = _flow_report("forward_ochos", lib=OLD)
    assert travelling(couple, poses, "leader", MOTION.checks.flow_travel) == set()
    assert travelling(couple, poses, "follower", MOTION.checks.flow_travel) == {1, 2}
    # A change of weight with the balls 12.5 cm apart travels at 10 cm.
    assert travelling(couple, poses, "leader", 0.10) == {0, 1, 2, 3}
    # A step that takes no weight never travels, however far it goes.
    held = {r.index for r in couple.follower.landings if not r.transfers}
    assert not held & travelling(couple, poses, "follower", 0.0)


def test_a_close_does_not_count_as_a_stop():
    # His closes in forward_ochos (as on 2026-12-12: a close with every step of hers) are not
    # counted: he was not travelling, so he did not stop.
    _, _, report = _flow_report("forward_ochos", lib=OLD)
    assert report.metrics["leader.flow_still_counted"] == 0.0
    assert report.metrics["leader.flow_still"] == 0.0
    assert report.metrics["follower.flow_still_counted"] == 1.0  # her steps 1 to 2
    assert report.ok
    # Counted as travelling, the same closes stop him 0.50 count and fail.
    near = _with(MOTION, "checks", flow_travel=0.10)
    _, _, report = _flow_report("forward_ochos", near, lib=OLD)
    assert report.metrics["leader.flow_still"] > near.checks.flow_still
    assert [f for f in report.failures if f.startswith("17 flow: the leader's pelvis is still")]


def test_a_stop_between_two_travelling_steps_fails():
    # back_ochos: he steps to the side with each of her back steps and collects between them
    # (SOLVER 19.1; until 2026-12-12 he changed weight where he stood, and was still 0.27
    # count). Kept moving he is still 0.13 count at most (0.20 until his steps grew to 30 cm,
    # 2026-12-13); waiting through her pivots (flow.keep_moving false), 0.67 (0.73 with the 20 cm
    # steps, 0.53 before the steps), and test 17 fails.
    _, _, report = _flow_report("back_ochos")
    assert report.metrics["leader.flow_still_counted"] == 3.0
    assert report.metrics["leader.flow_still"] == pytest.approx(0.13, abs=0.01)
    assert report.ok
    stays = _with(MOTION, "flow", keep_moving=False)
    _, _, report = _flow_report("back_ochos", stays)
    assert report.metrics["leader.flow_still"] == pytest.approx(0.67, abs=0.01)
    assert [f for f in report.failures if f.startswith("17 flow: the leader's pelvis is still")]


def test_pass_velocities_still_at_the_ends_carry_along_the_bisector():
    times = [0.0, 1.0, 2.0]
    points = [(0.0, 0.0), (0.3, 0.0), (0.3, 0.4)]  # 0.3 m in a count, then 0.4 m in a count
    v = pass_velocities(times, points, 0.5)
    assert v[0] == (0.0, 0.0) and v[-1] == (0.0, 0.0)
    assert math.hypot(*v[1]) == pytest.approx(0.5 * (0.3 + 0.4) / 2)
    assert v[1][0] == pytest.approx(v[1][1])  # between +x and +y
    # Back the way it came: it stops on the ball.
    assert pass_velocities(times, [(0.0, 0.0), (0.3, 0.0), (0.0, 0.0)], 0.5)[1] == (0.0, 0.0)
    # Never so fast that a leg turns back along its chord: at most 3 chords a leg's time.
    fast = pass_velocities([0.0, 0.1, 2.0], [(0.0, 0.0), (0.01, 0.0), (1.0, 0.0)], 1.0)
    assert fast[1][0] * 0.1 / 0.01 <= 3.0 + 1e-9


def test_a_passage_goes_through_its_waypoints_smoothly():
    p = Passage([0.0, 1.0, 2.0], [(0.0, 0.0), (0.3, 0.0), (0.3, 0.4)], "RF", 1.8, 0.5)
    for t, xy in zip(p.times, p.points, strict=True):
        assert p.at(t) == pytest.approx(xy)
    eps = 1e-5
    before = np.subtract(p.at(1.0), p.at(1.0 - eps)) / eps
    after = np.subtract(p.at(1.0 + eps), p.at(1.0)) / eps
    assert before == pytest.approx(after, abs=1e-3)  # C1 over the ball
    assert np.hypot(*after) > 0.1  # and not stopped there
    # A dwell keeps the speed across the ball for that long, still through it at its time.
    d = Passage([0.0, 1.0, 2.0], [(0.0, 0.0), (0.3, 0.0), (0.3, 0.4)], "RF", 1.8, 0.5, 0.4)
    assert d.at(1.0) == pytest.approx((0.3, 0.0))
    v = pass_velocities(d.times, d.points, 0.5)[1]
    assert d.at(0.9) == pytest.approx((0.3 - v[0] * 0.1, -v[1] * 0.1))
    # The next flow pivot on the foot it ends on: over that ball instead.
    p.extend(2.5, (0.35, 0.45), 3.5, (0.6, 0.5), "LF", 3.2)
    assert p.times == [0.0, 1.0, 2.5, 3.5] and p.foot == "LF"
    assert p.at(2.5) == pytest.approx((0.35, 0.45))


def test_her_pelvis_passes_over_the_ball_and_does_not_wait():
    couple = solve_figure(LIB.figures["back_ochos"], FLOW, lib=LIB)
    foll = couple.follower
    for i in sorted(foll.flows):
        rec = next(r for r in foll.landings if r.index == i)
        mid = (rec.pivot[0] + rec.pivot[1]) / 2
        standing = "LF" if rec.foot == "RF" else "RF"
        assert foll.pelvis(mid) == pytest.approx(foll.support(standing, mid), abs=1e-9)
    poses = sample(couple, FLOW)
    report = check(couple, poses, FLOW)
    assert report.metrics["follower.flow_still"] == 0.0
    assert not [f for f in report.failures if f.startswith("4 ")]
    held = _with(FLOW, "flow", pass_over=False)
    couple = solve_figure(LIB.figures["back_ochos"], held, lib=LIB)
    report = check(couple, sample(couple, held), held)
    assert report.metrics["follower.flow_still"] > 0.5


def test_near_span_finds_where_the_ball_comes_within_reach_and_leaves_it():
    # In from 40 cm in front along a straight line to a tuck 11 cm beside, out 40 cm behind.
    p0, p1, p2 = (0.40, 0.0), (0.0, 0.11), (-0.40, 0.0)

    def path(g):
        if g < 0.5:
            t = g / 0.5
            return (p0[0] + (p1[0] - p0[0]) * t, p0[1] + (p1[1] - p0[1]) * t)
        t = (g - 0.5) / 0.5
        return (p1[0] + (p2[0] - p1[0]) * t, p1[1] + (p2[1] - p1[1]) * t)

    at, out = near_span(path, 0.5, 0.22)
    assert 0.0 < at < 0.5 < out < 1.0
    assert math.hypot(*path(at)) <= 0.22 < math.hypot(*path(at - 0.01))
    assert math.hypot(*path(out)) > 0.22 >= math.hypot(*path(out - 0.01))
    assert near_span(path, 0.5, 0.5) == (0.0, 1.0)  # sets off near and stays near
    assert near_span(path, 0.5, 0.05) == (0.5, 0.5)  # never near: at the tuck, as before


def _flow_foot(name, index, motion=FLOW, lib=LIB):
    couple = solve_figure(lib.figures[name], motion, lib=lib)
    foll = couple.follower
    rec = next(r for r in foll.landings if r.index == index)
    moving = next(m for m in foll.tracks[rec.foot] if isinstance(m, Moving) and m.land == rec.land)
    return foll, rec, moving


def test_near_the_standing_foot_the_free_foot_is_in_its_frame():
    # back_ochos, her second step: in from a stride, a half turn on the standing foot.
    foll, rec, m = _flow_foot("back_ochos", 2)
    standing = "LF" if rec.foot == "RF" else "RF"
    assert m.near_yaw is not None and m.near_start is not None
    assert 0.0 < m.near_at < m.split < m.near_out <= 1.0
    assert m._travel(progress(m.t_r, m.land, m.time_at(0.3)), m.time_at(0.3)) == pytest.approx(0.3)
    turnout = math.radians(FLOW.steps.turnout) * (1 if rec.foot == "LF" else -1)
    u0, u1 = m.time_at(m.near_at), m.time_at(m.split)
    assert m.t_r < m.near_until < u1
    for k in range(1, 20):
        u = u0 + (u1 - u0) * k / 20
        free, stand = m.at(u), foll.foot(standing, u)
        # The heading is the standing shoe's and the turnout, once it has turned over ...
        if u >= m.near_until:
            assert math.remainder(free.yaw - stand.yaw - turnout, math.tau) == pytest.approx(0.0)
        # ... and the ball is on its way to the tuck in the standing shoe's current frame.
        g = m._travel(progress(m.t_r, m.land, u), u)
        here = rotate(-m.spin.angle(u), (free.x - stand.x, free.y - stand.y))
        assert here == pytest.approx(m._near_way(g), abs=1e-9)
    tuck = m.at(m.time_at(m.split))
    stand = foll.foot(standing, m.time_at(m.split))
    assert rotate(-m.spin.angle(m.time_at(m.split)), (tuck.x - stand.x, tuck.y - stand.y)) == (
        pytest.approx(m.p1)
    )
    # No jump where it comes near; on its target at the landing, turned all the way.
    a, b = m.at(u0 - 1e-7), m.at(u0 + 1e-7)
    assert (a.x, a.y, a.yaw) == pytest.approx((b.x, b.y, b.yaw), abs=1e-4)
    end = m.at(m.land)
    assert (end.x, end.y, end.yaw) == pytest.approx((*m.target, m.yaw_end))


def test_a_free_foot_that_sets_off_near_goes_over_to_turning_with_the_standing_foot():
    # forward_ochos as on 2026-12-12, her second step: the free foot starts beside the
    # standing one (today her first step lands 27 cm out, and the foot comes in first).
    foll, rec, m = _flow_foot("forward_ochos", 1, lib=OLD)
    standing = "LF" if rec.foot == "RF" else "RF"
    assert m.near_at == 0.0 and m.near_start is None
    assert m.near_until == pytest.approx(m.t_r + FLOW.flow.near_ease * (m.land - m.t_r))
    a, b = m.at(m.t_r - 1e-7), m.at(m.t_r + 1e-7)
    assert (a.x, a.y, a.yaw) == pytest.approx((b.x, b.y, b.yaw), abs=1e-4)
    u = m.near_until + 0.05
    free, stand = m.at(u), foll.foot(standing, u)
    turnout = math.radians(FLOW.steps.turnout) * (1 if rec.foot == "LF" else -1)
    assert math.remainder(free.yaw - stand.yaw - turnout, math.tau) == pytest.approx(0.0)


def test_a_smaller_pivot_and_near_0_keep_the_foot_as_before():
    # travelling_back_ochos pivots 60 degrees on one step: under tuck_from, no tuck, no rule.
    couple = solve_figure(LIB.figures["travelling_back_ochos"], FLOW, lib=LIB)
    flows = [m for t in couple.follower.tracks.values() for m in t if getattr(m, "comes_in", 0)]
    small = [m for m in flows if abs(math.degrees(m.spin.delta)) < FLOW.pivot.tuck_from]
    assert small and len(small) < len(flows)
    for m in flows:
        assert (m.near_yaw is None) == (m in small)
    off = _with(FLOW, "flow", near=0.0)
    _, _, m = _flow_foot("back_ochos", 2, off)
    assert m.comes_in and m.near_yaw is None


@pytest.mark.parametrize("name", ["forward_ochos", "back_ochos", "travelling_back_ochos"])
def test_her_own_shoes_stay_apart_through_flow_pivots(name):
    # SOLVER 18.9, for Opus 1: 7c back to 2 cm or less (5.2, 5.5 and 1.4 cm before).
    couple = solve_figure(LIB.figures[name], MOTION, lib=LIB)
    report = check(couple, sample(couple, MOTION), MOTION)
    assert report.metrics["own_shoe_overlap_follower"] <= 0.02
    assert report.metrics["follower.pivot_free_toe_max"] <= 0.0175
    assert report.ok


def test_he_keeps_moving_while_she_turns():
    # back_ochos: he changes weight with each of her back steps, and does not pivot.
    couple = solve_figure(LIB.figures["back_ochos"], FLOW, lib=LIB)
    lead = couple.leader
    assert lead.keeps == couple.follower.flows
    shifts = sorted(lead.shifts, key=lambda s: s.land)
    for i in sorted(lead.keeps):
        land, dur = couple.steps[i].land, couple.steps[i].counts
        n = next(k for k, s in enumerate(shifts) if s.land == land)
        assert shifts[n].t0 == pytest.approx(shifts[n - 1].t1)  # no hold
        # a turning step keeps weight.turning (SOLVER 19.8, 6): its arrival is the step's own
        assert shifts[n].t1 == pytest.approx(land + lead.weights(i)[2] * dur)
    report = check(couple, sample(couple, FLOW), FLOW)
    stays = _with(FLOW, "flow", keep_moving=False)
    couple = solve_figure(LIB.figures["back_ochos"], stays, lib=LIB)
    before = check(couple, sample(couple, stays), stays)
    assert report.metrics["leader.flow_still"] < before.metrics["leader.flow_still"]


def test_a_large_pivot_after_a_quick_starts_as_the_weight_starts():
    # SOLVER 20.8, 1: the zigzag on quick, quick, slow, slow with her 65, -140, 135 and -60.
    # Her -140 after the first quick starts as the weight starts onto the foot she turns on,
    # once that foot is down (her back step touched before its count), and the free foot goes
    # through its tuck when that hurries it least. Without it her hips (test 17) and her free
    # foot (test 6) are over their limits; after a slow nothing changes.
    # (The library's zigzag is four slows since the owner's "All slows", 2026-12-13: the two
    # quicks are put back here.)
    slows = LIB.figures["travelling_back_ochos"]
    steps = [st.model_copy(update={"count": c}) for st, c in zip(slows.steps, "QQSS", strict=True)]
    figure = slows.model_copy(update={"steps": steps})
    couple = solve_figure(figure, MOTION, lib=LIB)
    foll = couple.follower
    rec = {r.index: r for r in foll.landings}
    assert rec[0].touch is not None
    assert rec[0].touch - 1e-9 <= rec[1].pivot[0] < couple.steps[0].land
    free = next(m for m in foll.tracks["LF"] if isinstance(m, Moving) and m.land == rec[1].land)
    h0, h1 = free.tucked
    assert h0 == h1 and free.t_r < h0 < free.land
    window = couple.steps[2].counts  # after a slow: the plain flow interval
    assert rec[3].pivot == pytest.approx(flow_interval(rec[3].land - window, window, MOTION))
    report = check(couple, sample(couple, MOTION), MOTION)
    assert report.ok
    assert report.metrics["flow_turn_max"] < MOTION.checks.flow_turn
    assert report.metrics["follower.foot_speed"] < MOTION.checks.max_foot_speed
    late = _with(MOTION, "flow", early=False)
    couple = solve_figure(figure, late, lib=LIB)
    hurried = check(couple, sample(couple, late), late)
    assert any(f.startswith("17 flow") for f in hurried.failures)
    # Her free foot 4.83 m/s against 3.99: over test 6's 4.0 of the time, not its 5.0 since
    # SOLVER 20.11, item 7.
    speed = hurried.metrics["follower.foot_speed"]
    assert speed > 1.2 * report.metrics["follower.foot_speed"]
    assert speed > 4.0
