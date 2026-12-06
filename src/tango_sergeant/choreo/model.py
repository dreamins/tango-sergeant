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

    @model_validator(mode="after")
    def _consistent(self) -> RoleStep:
        if self.action != "hold" and self.foot is None:
            raise ValueError(f"action {self.action!r} needs a foot")
        if self.action in WEIGHTLESS and self.weight == "transfer":
            raise ValueError(f"action {self.action!r} cannot transfer weight")
        if self.action == "pivot" and self.pivot is None:
            raise ValueError("action 'pivot' needs pivot: {degrees: ...}")
        if self.action == "hold" and (self.turn or self.pivot is not None):
            raise ValueError("a hold cannot turn or pivot")
        if self.action == "brush" and self.place is not None:
            raise ValueError("a brush has no place: it goes to the collected position")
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


class Step(Strict):
    count: Literal["Q", "S"]
    leader: RoleStep | None = None  # None = stays still (hold)
    follower: RoleStep | None = None
    cue: Cue
    verified: bool = False
    note: str = ""  # the owner's original wording, when this step came from notes

    @property
    def counts(self) -> int:
        return COUNTS[self.count]

    def role(self, role: Role) -> RoleStep | None:
        return self.leader if role == "leader" else self.follower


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
    common_mistakes: str = ""
    how_to_remember_direction: str = ""

    def missing(self) -> list[str]:
        return [name for name, value in self.model_dump().items() if not value.strip()]


class Calls(Strict):
    """What the voice says per familiarity level."""

    l1: list[str] = Field(default_factory=list)  # one call per step, foot + action (+ count)
    l2: str = ""  # name only


class Clip(Strict):
    video_id: str
    start: float = 0.0
    end: float | None = None
    role_focus: Literal["leader", "follower", "both"] = "both"
    title: str = ""


class Figure(Strict):
    id: str = ""  # filled from the mapping key
    name: str
    verified: bool = False
    start: Weights  # weighted foot per role before the first step
    end: Weights | None = None  # expected weighted foot after the last step (checked)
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
