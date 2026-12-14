"""Schema for figures, steps and sequences (SPEC sections 5-7).

Counts: Q = 1 count, S = 2 counts. A count is one quick step.
Everything that describes dance content carries ``verified`` (default
False): guessed footwork is never presented as certain.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Foot = Literal["LF", "RF"]
Role = Literal["leader", "follower"]
ROLES: tuple[Role, Role] = ("leader", "follower")
Action = Literal["fwd", "back", "side", "close", "cross", "pivot", "hold", "brush", "change"]
Direction = Literal["L", "R", "fwd", "back", "diag-L", "diag-R"]
PartnerSide = Literal["inside", "outside-right", "outside-left"]

COUNTS = {"Q": 1, "S": 2}

# Actions that never move weight to another foot.
WEIGHTLESS: frozenset[str] = frozenset({"hold", "pivot", "brush"})


def other(foot: Foot) -> Foot:
    return "RF" if foot == "LF" else "LF"


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Place(Strict):
    """Where the moving foot lands, metres, in the mover's own frame (x forward, y left)."""

    x: float
    y: float


class Pivot(Strict):
    degrees: float  # positive = counter-clockwise (to the left), seen from above
    # both: neither foot travels, each turns on its own ball (SOLVER 5, "The pivot on two feet")
    feet: Literal["both"] | None = None


# SOLVER 14: where the embrace may open (a close too: it gives the embrace back on the last
# step), and under how much, so the couple stays within test 5's distance band. fwd, back:
# SOLVER 18.2; pivot: 20.11, item 1 (the embrace breathes through a turn he makes in place).
OPEN_ACTIONS = ("hold", "change", "side", "close", "fwd", "back", "pivot")
OPEN_MAX = 0.21  # SOLVER 20.11: the lessons' pelvises at 48 to 56 cm, 13 to 21 over our 35
HIPS_OUT_MAX = 0.10  # SOLVER 20.11, item 4 (ruled): her hips out under her chest, at most
# SOLVER 15: a step's own length, a factor on its default place, on travelling steps only.
STRIDE_ACTIONS = ("fwd", "back", "side")
STRIDE_RANGE = (0.5, 1.5)
COLLECT_ACTIONS = ("fwd", "back", "side")  # SOLVER 19.1


class RoleStep(Strict):
    """What one dancer does on one step."""

    foot: Foot | None = None  # moving foot; for pivot, the foot pivoted on; None for hold
    action: Action
    dir: Direction | None = None
    weight: Literal["transfer", "none"] | None = None  # default depends on action
    place: Place | None = None
    turn: float = 0.0  # degrees the hips rotate during this step, positive = left
    pivot: Pivot | None = None  # pivot on the standing foot before the step
    cross: Literal["front", "behind"] | None = None
    partner_side: PartnerSide = "inside"
    lower: float | None = None  # extra knee bend in metres, held until changed (None: keep)
    # Leader only: his chest turned from his hips, degrees, positive = left, held until changed;
    # 0 gives the chest back to aiming at her (SOLVER 4.4, embrace and dissociation, item 4).
    chest: float | None = None
    # On a hold: the free foot stays where it stands, on its toe, instead of closing during the
    # hold (SOLVER, Forward ochos: "again doesn't collect").
    free: Literal["stay"] | None = None
    # Leader only: the embrace opens this far, metres, held until changed; her pelvis is wanted
    # at couple.distance + open along his chest (SOLVER 14). 0 closes it again.
    open: float | None = None
    # Leader only: her hips this much further out along his chest, metres, held until changed,
    # both torsos leaning in over the difference so that the chests stay where `open` puts them
    # (SOLVER 20.11, item 4). Where `open` may be; at most HIPS_OUT_MAX. 0 gives it back.
    hips_out: float | None = None
    # This step's length as a share of its default (SOLVER 15): the cruzada's step longer than
    # the salida's last. Not with `place`; the lane's sideways part is not scaled.
    stride: float | None = None
    # The stepping foot comes in beside the standing foot first and then goes out, even when it
    # already stands out on that side or where it is to land (SOLVER 19.1: step to the side,
    # collect, step to the side). Only on a side, fwd or back step.
    collect: bool = False
    # The stepping foot goes straight from where it stands to where it lands and does not come
    # in beside the standing foot on the way (SOLVER 20.7: after a rock forward the back foot
    # steps to the side from behind; coming in first, it would pass through her feet). Only on
    # a side, fwd or back step, and not with `collect`.
    direct: bool = False

    @model_validator(mode="after")
    def _consistent(self) -> RoleStep:
        if self.action != "hold" and self.foot is None:
            raise ValueError(f"action {self.action!r} needs a foot")
        if self.action in WEIGHTLESS and self.weight == "transfer":
            raise ValueError(f"action {self.action!r} cannot transfer weight")
        if self.action == "pivot" and self.pivot is None:
            raise ValueError("action 'pivot' needs pivot: {degrees: ...}")
        if self.pivot is not None and self.pivot.feet == "both" and self.action != "pivot":
            raise ValueError("pivot on both feet only applies to action 'pivot'")
        if self.action == "hold" and (self.turn or self.pivot is not None):
            raise ValueError("a hold cannot turn or pivot")
        if self.action == "brush" and self.place is not None:
            raise ValueError("a brush has no place: it goes to the collected position")
        if self.open is not None:
            if self.action not in OPEN_ACTIONS:
                raise ValueError(f"'open' does not apply to action {self.action!r}")
            if not 0.0 <= self.open < OPEN_MAX:
                raise ValueError(f"'open' must be from 0 to under {OPEN_MAX} m: {self.open}")
        if self.hips_out is not None:
            if self.action not in OPEN_ACTIONS:
                raise ValueError(f"'hips_out' does not apply to action {self.action!r}")
            if not 0.0 <= self.hips_out <= HIPS_OUT_MAX:
                raise ValueError(f"'hips_out' must be from 0 to {HIPS_OUT_MAX} m: {self.hips_out}")
        if self.stride is not None:
            if self.action not in STRIDE_ACTIONS:
                raise ValueError(f"'stride' does not apply to action {self.action!r}")
            if self.place is not None:
                raise ValueError("'stride' and 'place' together: a place is already the length")
            lo, hi = STRIDE_RANGE
            if not lo <= self.stride <= hi:
                raise ValueError(f"'stride' must be from {lo} to {hi}: {self.stride}")
        if self.collect and self.action not in COLLECT_ACTIONS:
            raise ValueError(f"'collect' does not apply to action {self.action!r}")
        if self.direct and self.action not in COLLECT_ACTIONS:
            raise ValueError(f"'direct' does not apply to action {self.action!r}")
        if self.direct and self.collect:
            raise ValueError("'direct' and 'collect' together: the foot comes in or it does not")
        if self.free is not None and self.action != "hold":
            raise ValueError("'free: stay' only applies to a hold")
        if self.cross is not None and self.action != "cross":
            raise ValueError("'cross' (front/behind) only applies to action 'cross'")
        return self

    @property
    def transfers(self) -> bool:
        if self.weight is not None:
            return self.weight == "transfer"
        return self.action not in WEIGHTLESS


class Cue(Strict):
    short: str  # called on the beat: 1-2 words
    long: str = ""  # shown on screen

    @model_validator(mode="after")
    def _short_is_short(self) -> Cue:
        if len(self.short.split()) > 2:
            raise ValueError(f"cue.short must be 1-2 words: {self.short!r}")
        return self


TORSO_WORDS = 3  # a torso cue's spoken form
TIP_WORDS = 8  # a tip between repetitions


class TorsoCue(Strict):
    """What the upper body does on a step (SPEC sections 5 and 7, torso cues): the leader's
    `lead` (what his chest does that causes the step) or the follower's `feel` (what she feels,
    then her answer)."""

    short: str = ""  # spoken in the torso layer: at most 3 words
    long: str = ""  # one sentence for the screen and the Learn card

    @model_validator(mode="after")
    def _short_is_short(self) -> TorsoCue:
        if len(self.short.split()) > TORSO_WORDS:
            raise ValueError(f"torso cue short must be at most {TORSO_WORDS} words: {self.short!r}")
        return self

    def __bool__(self) -> bool:
        return bool(self.short or self.long)


class Step(Strict):
    count: Literal["Q", "S"]
    leader: RoleStep | None = None  # None = stays still (hold)
    follower: RoleStep | None = None
    cue: Cue
    lead: TorsoCue = TorsoCue()  # the leader's chest
    feel: TorsoCue = TorsoCue()  # what the follower feels and answers
    verified: bool = False
    note: str = ""  # the owner's original wording, when this step came from notes

    @property
    def counts(self) -> int:
        return COUNTS[self.count]

    @model_validator(mode="after")
    def _chest_is_his(self) -> Step:
        if self.follower is not None and self.follower.chest is not None:
            raise ValueError("only the leader's step takes 'chest': her chest aims at him")
        if self.follower is not None and self.follower.open is not None:
            raise ValueError("only the leader's step takes 'open': he lets her out")
        if self.follower is not None and self.follower.hips_out is not None:
            raise ValueError("only the leader's step takes 'hips_out': he lets her out")
        return self

    def role(self, role: Role) -> RoleStep | None:
        return self.leader if role == "leader" else self.follower

    def torso(self, role: Role) -> TorsoCue:
        return self.lead if role == "leader" else self.feel


class Weights(Strict):
    """Weighted foot per role at a moment in time."""

    leader: Foot
    follower: Foot

    def get(self, role: Role) -> Foot:
        return self.leader if role == "leader" else self.follower


class Explain(Strict):
    """Teaching text for L0 (SPEC section 7). All of it starts unverified."""

    meaning: str = ""  # what the name means and why the figure is called that
    what: str = ""
    leader_does: str = ""
    follower_does: str = ""
    how_to_lead: str = ""
    how_to_follow: str = ""  # what she feels and how she answers (SPEC section 7)
    common_mistakes: str = ""
    how_to_remember_direction: str = ""

    def missing(self, follow: bool = True) -> list[str]:
        """Empty fields. ``follow=False`` leaves out how_to_follow, which the library expects
        only once some figure has one (see validate)."""
        return [
            name
            for name, value in self.model_dump().items()
            if not value.strip() and (follow or name != "how_to_follow")
        ]


class Tip(Strict):
    """One short sentence per role, said between repetitions (SPEC section 10, rule 14)."""

    leader: str = ""
    follower: str = ""

    def get(self, role: Role) -> str:
        return self.leader if role == "leader" else self.follower


class Calls(Strict):
    """What the voice says per familiarity level."""

    l1: list[str] = Field(default_factory=list)  # one call per step, foot + action (+ count)
    l2: str = ""  # name only
    tip: Tip = Tip()  # the torso, between repetitions


class Clip(Strict):
    video_id: str
    start: float = 0.0
    end: float | None = None
    role_focus: Literal["leader", "follower", "both"] = "both"
    title: str = ""


System = Literal["parallel", "cross", "parallel-solo"]
SYSTEM_LINES: dict[str, str] = {  # what the app shows under a figure's name (SPEC section 5)
    "parallel": "Parallel system",
    "parallel-solo": "Parallel system; she steps alone in the middle",
    "cross": "Cross system",
}


class Figure(Strict):
    id: str = ""  # filled from the mapping key
    name: str
    verified: bool = False
    start: Weights  # weighted foot per role before the first step
    end: Weights | None = None  # expected weighted foot after the last step (checked)
    # SPEC section 5: parallel (opposite weighted feet after every step), cross (the same
    # foot throughout) or parallel-solo (starts and ends parallel; one stands, pivots or
    # changes weight while the other steps, so for a while the feet are the same). Checked.
    system: System = "parallel"
    # SOLVER 16: solved alone (its clip in the app), the figure is preceded by this figure's
    # steps; in a drill it is ignored. Checked: the lead-in ends as this figure starts.
    lead_in: str | None = None
    # Kept out of the app (figures.json) until someone who knows the figure has settled it:
    # still loaded, checked and solvable. No sequence may use a hidden figure. Checked.
    hidden: bool = False
    steps: list[Step] = Field(min_length=1)
    explain: Explain = Explain()
    calls: Calls = Calls()
    clips: list[Clip] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    note: str = ""

    @property
    def counts(self) -> int:
        return sum(s.counts for s in self.steps)


class FigureRef(Strict):
    figure: str
    reps: int = Field(default=1, ge=1)
    note: str = ""


class InlineSteps(Strict):
    steps: list[Step] = Field(min_length=1)
    note: str = ""


class HoldItem(Strict):
    hold: int = Field(ge=1)  # counts of stillness
    note: str = ""


Item = Annotated[FigureRef | InlineSteps | HoldItem, Field(union_mode="left_to_right")]


class Sequence(Strict):
    id: str = ""
    name: str = ""
    start: Weights  # weighted foot per role at the start
    items: list[Item] = Field(min_length=1)
    notes: list[str] = Field(default_factory=list)  # the owner's source lines
    verified: bool = False


class Rule(Strict):
    """A teacher's start/end rule, enforced on every sequence.

    ``followed_by``: the figure must be followed directly by one of ``allowed``.
    ``preceded_by``: the figure must be preceded directly by one of ``allowed``.
    ``end_free``: after the figure, the given role's free foot must be ``foot``.
    """

    kind: Literal["followed_by", "preceded_by", "end_free"]
    figure: str
    allowed: list[str] = Field(default_factory=list)
    role: Role | None = None
    foot: Foot | None = None
    text: str = ""  # the rule in the owner's words

    @model_validator(mode="after")
    def _complete(self) -> Rule:
        if self.kind in ("followed_by", "preceded_by") and not self.allowed:
            raise ValueError(f"rule {self.kind} needs 'allowed'")
        if self.kind == "end_free" and (self.role is None or self.foot is None):
            raise ValueError("rule end_free needs 'role' and 'foot'")
        return self
