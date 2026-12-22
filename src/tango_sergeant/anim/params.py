"""Motion parameters (``choreo/motion.yaml``) and body measurements.

Every field has a default here, so the YAML file only needs the values being tuned. Body
measurements come from ``rig_metrics.json`` once P7 measures the rig; until then from ``rig``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ..paths import choreo_dir

MOTION = "motion.yaml"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class Steps(_M):
    stride: dict[str, float] = Field(default_factory=lambda: {"S": 0.55, "Q": 0.40})
    reference_leg: float = 0.90
    side: float = 0.45
    cross: dict[str, float] = Field(default_factory=lambda: {"x": 0.07, "y": 0.25})
    collected: float = 0.125
    turnout: float = 5.0
    replace_within: float = 0.03
    lift: float = 0.02
    cross_clearance: float = 0.25
    tight_cross: float = 0.20
    early: float = 0.20  # her back and side steps touch this share of a slow window early (A2)


class Split(_M):
    release: float  # fraction of the preparation window


class Timing(_M):
    slow: Split = Split(release=0.10)
    quick: Split = Split(release=0.10)
    # SOLVER 19.3, 2: a close on a slow lands this share of its own duration after its count,
    # its weight shift centred on that landing (0: on the count, as before).
    close_late: float = Field(0.35, ge=0.0, lt=0.5)


class Pitch(_M):
    peel: float = 20.0
    back_reach: float = 10.0
    flat_fraction: float = 0.20
    heel_lower: float = 0.20
    max_sole: float = 75.0
    rise_fade: float = 0.10
    carry_from_collected: float = 0.30


class PivotTiming(_M):
    start: float = 0.30  # fraction of the preparation window
    end: float = 0.70  # fraction of the preparation window
    heel_raise: float = 0.01
    trail: float = 35.0  # degrees: the free foot of a one-foot pivot trails on its toe (A3)
    # SOLVER 18.4: in a one-foot pivot of tuck_from degrees or more the free ball comes in to
    # tuck from the standing ball (collected is further out); the shoes' width is 2 x 4.5 cm.
    tuck: float = 0.11
    tuck_from: float = 90.0
    tuck_in: float = 0.25  # fraction of the pivot by which the free ball is in at its tuck
    tuck_out: float = 0.2  # and the last fraction, over which it leaves for the next step
    # A step that pivots starts a stride away: its ball passes the tuck at this fraction of the
    # pivot, without stopping when the two are equal.
    step_tuck_in: float = 0.65
    step_tuck_out: float = 0.65
    late: float = 1.4  # SOLVER 18.5, C: a one-foot pivot of late_from or more starts slowly
    late_from: float = 90.0
    # SOLVER 20.6: through such a pivot's tuck the free toe is never higher than this (m): the
    # heel peels for it (the lessons keep the toe at the floor). None: no rule.
    toe_most: float | None = 0.015


class Weight(_M):
    before: float = 0.40  # fraction of the preparation window before the landing
    after: float = 0.40  # fraction of the step's own duration after it
    support_back: float = 0.04
    # SOLVER 19.8, 6: before, after and flow.arrive on a step where either dancer is in a run of
    # pivots, makes a couple turn or a flow pivot (None: the same values as elsewhere).
    turning: float | None = None


class Hips(_M):
    stand: float = 0.96
    reach: float = 0.995
    reach_support: float = 0.975  # the leg under the body keeps its bend (SOLVER 12, A1)
    smooth: float = 0.15
    contra: float = 6.0  # degrees: the pelvis turns with the stepping leg (SOLVER 4.4)
    # SOLVER 19.8, 8: his standing knee gives: his pelvis comes down by this share of what the
    # standing bend alone would give with the feet apart, and by give_max (m) at most.
    give: float = 0.0
    give_max: float = 0.015
    # SOLVER 20.12, item 2, her hips: a foot the hips leave in front of it (a back step's
    # front foot: its heel rising would not reach further) is drawn along with them, sooner
    # on its way, and a foot reaching back touches when the hips have come over it, before
    # they come down more than this (m) for either. None: each keeps its time (as before).
    level: float | None = Field(0.015, ge=0.0)
    # SOLVER 18.5, A: her pelvis gives back toward him over the standing foot, degrees.
    release: float = 25.0
    release_from: float = 40.0  # degrees from her heading to him: none below
    release_full: float = 90.0  # all of it from here


class Chest(_M):
    limit: float = 45.0
    max_lean: float = 7.0  # degrees: the torso leans toward the partner (SOLVER 4.5)
    # degrees: the lean over her hips out (`hips_out`, SOLVER 20.11, item 4), its own cap
    max_lean_out: float = 13.0
    press: float = 0.01  # m: how far the chests press into each other at the lean
    # SOLVER 18.5, B: before and through her pivots of lead_from degrees or more her chest may
    # take the twist her hips allow up to ahead (of the window) later, and stretch beyond limit.
    ahead: float = 0.15
    stretch: float = 15.0
    lead_from: float = 45.0
    # SOLVER 18.7, A: his chest never points more than this (degrees) away from her pelvis.
    keep: float = 180.0


class Flow(_M):
    """SOLVER 18.9: the pivot is part of the step. A flow pivot is a one-foot pivot of ``from``
    degrees or more on a step that takes weight, the step before having taken weight too."""

    from_: float = Field(45.0, alias="from")
    # Off: every pose is the solver before 18.9 (test 17 still measures the runs).
    apply: bool = True
    # A: a flow pivot turns over this part of its step's window, eased evenly (no pivot.late).
    start: float = 0.05
    end: float = 0.85
    # B: the pelvis passes over the ball at mid-turn at carry x the mean speed of the two legs,
    # and for dwell counts goes on at that speed through it (a larger dwell keeps it nearer).
    pass_over: bool = True
    carry: float = 0.5
    dwell: float = 0.0
    # C: on a step of his whose partner step has a flow pivot his shift runs on from his last
    # arrival, with no hold, and arrives this share of the step after its landing.
    keep_moving: bool = True
    arrive: float = 0.5
    # SOLVER 18.9, for Opus 1: the free foot of a flow pivot that tucks, while its ball is
    # within ``near`` shoe lengths (ball to heel and the toe) of the standing ball, has the
    # standing shoe's heading and the turnout (0: off, as before), gone over to evenly from
    # its release: by ``near_ease`` of its travel if it sets off that near, else when it comes
    # near or by ``near_turn`` of its travel, whichever is later (sooner, her toe rose to 1.8
    # cm over the standing foot). Within ``near_frame`` shoe lengths it turns with the standing
    # shoe, its way to the tuck and the keep-out in that shoe's current frame (from a whole
    # shoe length, her foot was 54% along its way at his lead: test 14).
    near: float = Field(1.0, ge=0.0)
    near_ease: float = Field(0.15, ge=0.0, le=1.0)
    near_turn: float = Field(0.45, ge=0.0, le=1.0)
    near_frame: float = Field(0.6, ge=0.0)
    # SOLVER 20.12, item 1: on its way in to the tuck that free foot keeps outside the standing
    # shoe's outline, the two shoes' half widths and this much more apart (m), round the heel
    # or in front of the toes, whichever is shorter. None: as before (the heel turning swept
    # through it in the larger ochos).
    round_clear: float | None = Field(0.01, ge=0.0)
    # ... from where it last comes within this much (m) of that outline before going into it.
    round_from: float = Field(0.05, ge=0.0)
    # SOLVER 20.8, 1: a flow pivot in a quick's window (after a quick) starts where the weight
    # starts onto its standing foot (weight.before), once that foot is down, if that is before
    # ``start``. False: at ``start``, as before.
    early: bool = False


class Lead(_M):
    """The lead comes first (SOLVER 4.8): a window before each landing, as fractions of the
    step's preparation window, and the upper bodies' incline toward a travelling step."""

    start: float = 0.70  # lead_from = L - start * w
    at: float = 0.50  # lead_at = L - at * w
    intent: float = 2.5  # degrees: both torsos incline in the step's direction
    travel_min: float = 0.03  # m: a step whose support moves less than this stops


class Couple(_M):
    distance: float = 0.35
    side: dict[str, float] = Field(
        default_factory=lambda: {"inside": 0.0, "outside-right": -0.25, "outside-left": 0.25}
    )
    max_correction: float = 0.15
    # SOLVER 18.8, 1: true aims her landing at his frame with the first degrees of his next
    # lone pivot in it, as before; false (built) leaves that pivot out.
    aim_next_pivot: bool = False
    # SOLVER 19.8, 6: her landing is aimed at his frame this share of the step's own duration
    # after its landing, apart from where the weight shift ends (weight.after).
    aim_after: float = 0.40
    # SOLVER 19.5, 2 and 19.7, 5: a couple turn's pivot of this many degrees or more, each
    # dancer's, on a weight step of both, is spread over the step.
    spread_from: float = 10.0


class HerLeft(_M):
    """Where the bake puts her left hand and elbow on the rig (AUDIT finding 3), metres. The
    solver's ``follower_left`` and ``elbow_pole`` only measure the frame; these are what is seen."""

    right: float = 0.08  # her hand: this far to his right of his spine, on his shoulder blade
    below: float = 0.05  # ... and this far below his right shoulder
    elbow_up: float = 0.07  # her elbow: this far above his right shoulder
    elbow_front: float = 0.07  # ... and this far in front of it
    elbow_out: float = 0.0  # ... and this far to his right: round the outside of his shoulder
    # Her arm may rest on him this deep (cloth, flesh) before the bake moves it clear of him.
    rest: float = 0.0
    # The bake lifts her hand at most this far to keep her forearm out of him (it tried up to
    # 0.14 m, for millimetres: a low arm round his shoulder needs a small cap).
    lift_max: float = 0.14


class GiveReach(_M):
    """SOLVER 13.2: a hand's place fits when shoulder-to-wrist is this share of the arm."""

    lo: float = 0.55
    hi: float = 0.90


class Embrace(_M):
    leader_right: tuple[float, float, float] = (-0.08, -0.06, -0.12)
    follower_left: tuple[float, float, float] = (-0.04, -0.22, -0.10)
    joined: tuple[float, float, float] = (0.25, 0.45, -0.17)
    elbow_pole: tuple[float, float, float] = (-0.10, 0.35, -0.25)
    her_left: HerLeft = Field(default_factory=lambda: HerLeft())
    # The embrace gives (SOLVER 13): a resting hand moves along its track on the partner when
    # the chests turn apart; past this much of track from home, at most give_speed m a count,
    # the far end this far above the partner's elbow.
    give_on: bool = True  # SOLVER 13.6: on; false gives the fixed embrace back
    give_from: float = 0.03
    give_speed: float = 0.6
    give_far_above_elbow: float = 0.05
    give_elbow_out: float = 0.12  # his elbow goes out this far with his hand at her arm (13.1)
    give_elbow_up: float = 0.08  # her elbow rises this far with her hand across his back (13.1)
    # What moves a hand along its track: the chest's turn (13.1) or the arm's fit (13.2).
    give_rule: Literal["rigid", "reach"] = "reach"
    give_reach: GiveReach = Field(default_factory=lambda: GiveReach())
    give_return_facing: float = 10.0  # degrees: a hand starts home once the chests are this square
    give_leave_facing: float = 20.0  # degrees: a hand at home leaves only past this (13.5)
    # 13.8: the most a resting hand's target moves and turns on the partner's body, per count.
    hold_shift: float = Field(0.45, gt=0.0, le=2.0)  # m
    hold_turn: float = Field(300.0, gt=0.0, le=1080.0)  # degrees
    # 17.15: the fastest the wrist's lift out of the partner grows or shrinks, per count.
    lift_speed: float = Field(0.20, gt=0.0, le=2.0)  # m
    # SOLVER 20.13 item 27, step 1: her left hand's lie on him (item 23, step 9's frame), the
    # couple's and held in every clip in place of each clip's first sample's reading (degrees);
    # None, either of them: each clip's own reading.
    her_lie_pitch: float | None = Field(None, ge=-90.0, le=90.0)
    her_lie_heading: float | None = Field(None, ge=-180.0, le=180.0)

    max_frame_error: float = 0.05
    frame_error_counts: float = 0.25
    # Outside partner his right hand slides along her back toward her left side, up to this far
    # from its point (SOLVER "Embrace"); only beyond it is the miss a warning. HAND_SLIDE in the
    # bake is the same value.
    hand_slide: float = 0.15
    # SOLVER 20.13, item 7: the figures in which her hand keeps one place while the embrace is
    # open (items 4 and 5); elsewhere her place follows the line of 20.11 item 11.
    keep_place: tuple[str, ...] = ()
    # SOLVER 20.13, item 10: of those, the figures whose kept place is the mean of the reach
    # rule's alone (item 4 without item 5's greatest place).
    keep_place_mean: tuple[str, ...] = ()


class RestCounts(_M):
    drill: int = 8
    figure: int = 4


class Body(_M):
    leg: float
    hip_width: float
    ball_to_heel: float
    ball_to_ankle: float
    ankle_height: float
    heel_height: float
    shoulder_height: float
    shoulder_width: float
    arm_length: float
    eye_height: float
    # SOLVER 4.5: the front of the chest ahead of the upper-spine joint, and that joint's
    # height above the hip joints. Measured on the rig; these until it is.
    chest_depth: float = 0.14
    torso: float = 0.45
    # 20.13 item 26: the upper-spine joint ahead of the hip joints' middle (negative: behind),
    # so the front of the chest is the pelvis plus chest_ahead plus chest_depth. Measured on
    # the rig (`tango anim chest`); 0 until it is, the joint over the pelvis.
    chest_ahead: float = 0.0


LEADER_BODY = Body(
    leg=0.90,
    hip_width=0.18,
    ball_to_heel=0.19,
    ball_to_ankle=0.15,
    ankle_height=0.08,
    heel_height=0.025,
    shoulder_height=1.45,
    shoulder_width=0.40,
    arm_length=0.62,
    eye_height=1.68,
)
FOLLOWER_BODY = Body(
    leg=0.84,
    hip_width=0.17,
    ball_to_heel=0.17,
    ball_to_ankle=0.13,
    ankle_height=0.07,
    heel_height=0.07,
    shoulder_height=1.33,
    shoulder_width=0.36,
    arm_length=0.56,
    eye_height=1.55,
)


class Rig(_M):
    leader: Body = LEADER_BODY
    follower: Body = FOLLOWER_BODY

    def body(self, role: str) -> Body:
        return self.leader if role == "leader" else self.follower


class EmbraceCheck(_M):
    """Test 5: pelvis to pelvis within min to max, to max_open while the leader has the embrace
    open (SOLVER 20.11: the lessons' turn reaches 56 cm); each chest faces the other."""

    min: float = 0.25
    max: float = 0.50
    max_open: float = 0.56
    facing: float = 45.0


class Checks(_M):
    count_seconds: float = 0.5
    max_body_speed: float = 2.5
    max_foot_speed: float = 5.0  # SOLVER 20.11, item 7 (was 4.0)
    max_hip_drop: float = 0.09
    max_hip_drop_walk: float = 0.02
    max_c1_correction: float = 0.02
    clearance: float = 0.06
    # 7b. Shoes: each shoe is a capsule in plan from heel to toe; partners' shoes that are
    # both near the floor must not overlap. Geometry, not a limit: toe ahead of the
    # ball, half the shoe's width, and the height under which a shoe counts as low.
    shoe_toe: float = 0.05
    shoe_half_width: float = 0.045
    shoe_low: float = 0.08
    shoe_gap: float = 0.005  # the least gap allowed between partners' shoes, m
    # SOLVER 18.3, test 7c: a dancer's own shoes, while both balls are within own_shoe_low of
    # the floor, overlap in plan by no more than own_shoe_overlap (a warning until every clip
    # passes, then own_shoe_fails).
    own_shoe_low: float = 0.02
    own_shoe_overlap: float = 0.005
    own_shoe_fails: bool = False
    # SOLVER 20.12, item 1: deeper than this, two shoes of one dancer fail whatever
    # own_shoe_fails says (a foot through a foot is the fault the owner named first).
    own_shoe_fail: float = 0.03
    # SOLVER 18.9, test 17: through a run of steps solved as flow pivots neither pelvis turns
    # faster than flow_turn degrees a count; and between two travelling landings of a dancer
    # (taking weight with the balls flow_travel m or more apart) that dancer's pelvis is not
    # slower than flow_still_speed m a count for more than flow_still counts at a time.
    flow_turn: float = 260.0
    flow_still_speed: float = 0.05
    flow_still: float = 0.30
    flow_travel: float = 0.20
    flow_fails: bool = True
    # SOLVER 19.3, 4: between the landings of two weight steps in a row of one figure a pelvis
    # is not slower than flow_still_speed for more than step_still counts (a metric until
    # step_still_fails).
    step_still: float = 0.5
    step_still_fails: bool = False
    chest_gap: tuple[float, float] = (-0.02, 0.01)  # 5b: chest fronts in line, m
    landing: float = 0.001
    sliding: float = 0.001
    weight: float = 0.03
    embrace: EmbraceCheck = EmbraceCheck()
    loop: float = 0.01


class Motion(_M):
    samples_per_count: int = 30
    first_window: int = 2
    loop_exit: dict[str, str] = Field(
        default_factory=lambda: {"LF": "walk_in", "RF": "walk_in_right"}
    )
    loop_exit_cross: dict[str, str] = Field(default_factory=lambda: {"LF": "resolution"})
    steps: Steps = Steps()
    timing: Timing = Timing()
    pitch: Pitch = Pitch()
    pivot: PivotTiming = PivotTiming()
    weight: Weight = Weight()
    hips: Hips = Hips()
    chest: Chest = Chest()
    flow: Flow = Flow()
    lead: Lead = Lead()
    head: dict[str, float] = Field(default_factory=lambda: {"leader": 20.0, "follower": -25.0})
    couple: Couple = Couple()
    embrace: Embrace = Embrace()
    rest_counts: RestCounts = RestCounts()
    rig: Rig = Rig()
    checks: Checks = Checks()


def load_motion(directory: Path | None = None, rig_metrics: Path | None = None) -> Motion:
    """Read ``motion.yaml`` (defaults for anything missing) and, if given, ``rig_metrics.json``."""
    path = (directory or choreo_dir()) / MOTION
    data = {}
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    motion = Motion.model_validate(data)
    if rig_metrics is not None and rig_metrics.exists():
        measured = json.loads(rig_metrics.read_text(encoding="utf-8"))
        rig = motion.rig.model_dump()
        for role in ("leader", "follower"):
            rig[role].update(measured.get(role, {}))
        motion = motion.model_copy(update={"rig": Rig.model_validate(rig)})
    return motion
