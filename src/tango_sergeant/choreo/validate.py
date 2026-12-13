"""Check that figures and sequences describe physically possible, consistent dancing.

Errors make content unusable (a foot moves while it carries weight, figures
do not chain, a teacher's rule is broken). Warnings point at incomplete
content (missing teaching text, call scripts or clips).
"""

from __future__ import annotations

from dataclasses import dataclass

from .load import Library
from .model import (
    ROLES,
    TIP_WORDS,
    Figure,
    FigureRef,
    Foot,
    HoldItem,
    InlineSteps,
    Role,
    Sequence,
    Step,
    other,
)


@dataclass(frozen=True)
class Problem:
    level: str  # "error" | "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"{self.level}: {self.where}: {self.message}"


def apply_step(step: Step, weights: dict[Role, Foot], where: str) -> list[Problem]:
    """Advance the weighted foot of each role through one step, reporting impossibilities."""
    problems: list[Problem] = []
    for role in ROLES:
        rs = step.role(role)
        if rs is None or rs.action == "hold":
            continue
        weighted = weights[role]
        if rs.action == "pivot":
            if rs.foot != weighted:
                problems.append(
                    Problem(
                        "error", where, f"{role} pivots on {rs.foot}, but weight is on {weighted}"
                    )
                )
            continue
        if rs.foot == weighted:
            problems.append(
                Problem(
                    "error",
                    where,
                    f"{role} moves {rs.foot} ({rs.action}) while standing on it; "
                    f"free foot is {other(weighted)}",
                )
            )
            continue
        if rs.transfers:
            weights[role] = rs.foot  # type: ignore[assignment]
    return problems


def check_torso(fig: Figure) -> list[Problem]:
    """Torso cues and tips (SPEC section 5): both roles or neither on a step; tips short."""
    problems = []
    where = f"figure {fig.id}"
    for i, step in enumerate(fig.steps, start=1):
        if bool(step.lead) != bool(step.feel):
            has = "lead" if step.lead else "feel"
            problems.append(
                Problem(
                    "warning",
                    f"{where} step {i}",
                    f"torso cue {has!r} without the other role's "
                    f"({'feel' if has == 'lead' else 'lead'})",
                )
            )
    for role in ("leader", "follower"):
        tip = fig.calls.tip.get(role)
        if len(tip.split()) > TIP_WORDS:
            problems.append(
                Problem("warning", where, f"{role} tip over {TIP_WORDS} words: {tip!r}")
            )
    return problems


def check_open(fig: Figure) -> list[Problem]:
    """SOLVER 14: the embrace closes (`open: 0`) on a step where she takes weight, since she
    only comes back in on a weighted step."""
    problems = []
    for i, step in enumerate(fig.steps, start=1):
        if step.leader is None or step.leader.open != 0.0:
            continue
        if step.follower is None or not step.follower.transfers:
            problems.append(
                Problem(
                    "warning",
                    f"figure {fig.id} step {i}",
                    "open: 0 on a step where the follower takes no weight: she stays out at the "
                    "open distance until her next step with weight",
                )
            )
    return problems


def check_figure(fig: Figure, follow: bool = True) -> list[Problem]:
    where = f"figure {fig.id}"
    weights: dict[Role, Foot] = {"leader": fig.start.leader, "follower": fig.start.follower}
    problems: list[Problem] = []
    for i, step in enumerate(fig.steps, start=1):
        problems += apply_step(step, weights, f"{where} step {i}")
    if fig.end is not None:
        for role in ROLES:
            if weights[role] != fig.end.get(role):
                problems.append(
                    Problem(
                        "error",
                        where,
                        f"{role} ends with weight on {weights[role]}, "
                        f"but the figure declares {fig.end.get(role)}",
                    )
                )
    if fig.calls.l1 and len(fig.calls.l1) != len(fig.steps):
        problems.append(
            Problem(
                "error",
                where,
                f"{len(fig.calls.l1)} L1 calls for {len(fig.steps)} steps (need one per step)",
            )
        )
    elif fig.calls.l1:
        # SPEC section 7: one grammar for both roles, "Foot, word" with the step's short cue
        for i, (line, step) in enumerate(zip(fig.calls.l1, fig.steps, strict=True), start=1):
            word = step.cue.short.lower()
            foot = step.leader.foot if step.leader else None
            expected = f"{'Left' if foot == 'LF' else 'Right'}, {word}" if foot else word
            if line != expected:
                problems.append(
                    Problem(
                        "warning",
                        f"{where} step {i}",
                        f"L1 call {line!r} does not follow the call grammar: expected {expected!r}",
                    )
                )
    if not fig.calls.l1:
        problems.append(Problem("warning", where, "no L1 call script"))
    if not fig.calls.l2:
        problems.append(Problem("warning", where, "no L2 name call"))
    problems += check_torso(fig)
    problems += check_open(fig)
    problems += check_system(fig)
    missing = fig.explain.missing(follow)
    if missing:
        problems.append(Problem("warning", where, f"explain text missing: {', '.join(missing)}"))
    if not fig.clips:
        problems.append(Problem("warning", where, "no reference clip"))
    return problems


def feet_system(fig: Figure) -> str | None:
    """The system the figure's feet dance (SPEC section 5), worked out from the weighted feet
    before the first step and after every step: None when it neither stays in one system nor
    starts and ends in parallel."""
    weights: dict[Role, Foot] = {"leader": fig.start.leader, "follower": fig.start.follower}
    same = [weights["leader"] == weights["follower"]]
    for step in fig.steps:
        apply_step(step, weights, "")
        same.append(weights["leader"] == weights["follower"])
    if not any(same):
        return "parallel"
    if all(same):
        return "cross"
    if not same[0] and not same[-1]:
        return "parallel-solo"
    return None


def check_system(fig: Figure) -> list[Problem]:
    where = f"figure {fig.id}"
    found = feet_system(fig)
    if found is None:
        return [
            Problem(
                "error",
                where,
                "does not start and end in parallel system (opposite weighted feet), "
                "and is not cross system throughout",
            )
        ]
    if found != fig.system:
        return [Problem("error", where, f"system is {fig.system!r}, but its feet dance {found!r}")]
    return []


def end_weights(fig: Figure) -> dict[Role, Foot]:
    weights: dict[Role, Foot] = {"leader": fig.start.leader, "follower": fig.start.follower}
    for step in fig.steps:
        apply_step(step, weights, "")
    return weights


def end_lane(fig: Figure) -> str:
    """Where he is beside her after the figure: the partner_side of his last step that moves."""
    lane = "inside"
    for step in fig.steps:
        if step.leader is not None and step.leader.action not in ("hold", "pivot"):
            lane = step.leader.partner_side
    return lane


def start_lane(fig: Figure) -> str:
    """Where the figure expects him beside her: the partner_side of his first step that moves."""
    for step in fig.steps:
        if step.leader is not None and step.leader.action not in ("hold", "pivot"):
            return step.leader.partner_side
    return "inside"


def check_lead_in(fig: Figure, lib: Library) -> list[Problem]:
    """SOLVER 16: the figure a clip begins with ends on the feet and in the lane this one
    starts in."""
    if fig.lead_in is None:
        return []
    where = f"figure {fig.id} lead_in"
    lead = lib.figures.get(fig.lead_in)
    if lead is None or lead.id == fig.id:
        return [Problem("error", where, f"no other figure {fig.lead_in!r}")]
    problems = []
    ends = end_weights(lead)
    for role in ROLES:
        if ends[role] != fig.start.get(role):
            problems.append(
                Problem(
                    "error",
                    where,
                    f"{lead.id} leaves the {role}'s weight on {ends[role]}, but {fig.id} "
                    f"starts on {fig.start.get(role)}",
                )
            )
    if end_lane(lead) != start_lane(fig):
        problems.append(
            Problem(
                "error",
                where,
                f"{lead.id} ends {end_lane(lead)} partner, but {fig.id} starts {start_lane(fig)}",
            )
        )
    return problems


def blocks(sequence: Sequence) -> list[str | None]:
    """Figure id per item (a repeated figure counts once); None for inline steps and holds."""
    return [item.figure if isinstance(item, FigureRef) else None for item in sequence.items]


def check_sequence(seq: Sequence, lib: Library) -> list[Problem]:
    where = f"sequence {seq.id}"
    problems: list[Problem] = []
    weights: dict[Role, Foot] = {"leader": seq.start.leader, "follower": seq.start.follower}
    for n, item in enumerate(seq.items, start=1):
        at = f"{where} item {n}"
        if isinstance(item, FigureRef):
            fig = lib.figures.get(item.figure)
            if fig is None:
                problems.append(Problem("error", at, f"unknown figure {item.figure!r}"))
                return problems  # chaining after an unknown figure is meaningless
            for rep in range(item.reps):
                for role in ROLES:
                    if weights[role] != fig.start.get(role):
                        rep_note = f" (repetition {rep + 1})" if item.reps > 1 else ""
                        problems.append(
                            Problem(
                                "error",
                                at,
                                f"{fig.id}{rep_note} starts with {role} weight on "
                                f"{fig.start.get(role)}, but the previous step leaves it on "
                                f"{weights[role]}",
                            )
                        )
                weights = end_weights(fig)
        elif isinstance(item, InlineSteps):
            for i, step in enumerate(item.steps, start=1):
                problems += apply_step(step, weights, f"{at} step {i}")
        elif isinstance(item, HoldItem):
            pass
    return problems + check_systems(seq, lib) + check_rules(seq, lib)


def check_systems(seq: Sequence, lib: Library) -> list[Problem]:
    """A cross-system figure never sits next to a parallel one (SPEC section 5): no figure in
    the library changes the system between them."""
    problems: list[Problem] = []
    order = [f for f in blocks(seq) if f in lib.figures]
    for f in dict.fromkeys(order):
        if lib.figures[f].hidden:
            problems.append(
                Problem(
                    "error",
                    f"sequence {seq.id}",
                    f"{f} is hidden: a figure kept out of the app cannot be in a sequence",
                )
            )
    for a, b in zip(order, order[1:], strict=False):
        cross = [lib.figures[f].system == "cross" for f in (a, b)]
        if cross[0] != cross[1]:
            problems.append(
                Problem(
                    "error",
                    f"sequence {seq.id}",
                    f"{a} ({lib.figures[a].system}) next to {b} ({lib.figures[b].system}): "
                    "no figure between them changes the system",
                )
            )
    return problems


def check_rules(seq: Sequence, lib: Library) -> list[Problem]:
    problems: list[Problem] = []
    order = blocks(seq)
    for rule in lib.rules:
        if rule.figure not in lib.figures:
            continue  # reported once by validate()
        for i, fid in enumerate(order):
            if fid != rule.figure:
                continue
            where = f"sequence {seq.id} item {i + 1}"
            text = f" ({rule.text})" if rule.text else ""
            if rule.kind == "followed_by":
                nxt = order[i + 1] if i + 1 < len(order) else None
                if nxt not in rule.allowed:
                    problems.append(
                        Problem(
                            "error",
                            where,
                            f"{fid} must be followed by {' or '.join(rule.allowed)}{text}",
                        )
                    )
            elif rule.kind == "preceded_by":
                prev = order[i - 1] if i > 0 else None
                if prev not in rule.allowed:
                    problems.append(
                        Problem(
                            "error",
                            where,
                            f"{fid} must be preceded by {' or '.join(rule.allowed)}{text}",
                        )
                    )
            elif rule.kind == "end_free":
                weighted = end_weights(lib.figures[fid])[rule.role]  # type: ignore[index]
                if other(weighted) != rule.foot:
                    problems.append(
                        Problem(
                            "error",
                            where,
                            f"{fid} must end with {rule.role} {rule.foot} free, "
                            f"but leaves {other(weighted)} free{text}",
                        )
                    )
    return problems


def validate(lib: Library) -> list[Problem]:
    problems: list[Problem] = []
    # how_to_follow is new: expected everywhere once any figure has it.
    follow = any(fig.explain.how_to_follow.strip() for fig in lib.figures.values())
    for fig in lib.figures.values():
        problems += check_figure(fig, follow) + check_lead_in(fig, lib)
    for rule in lib.rules:
        unknown = [f for f in [rule.figure, *rule.allowed] if f not in lib.figures]
        if unknown:
            problems.append(
                Problem(
                    "error", f"rule on {rule.figure}", f"unknown figure(s): {', '.join(unknown)}"
                )
            )
    for seq in lib.sequences.values():
        problems += check_sequence(seq, lib)
    return problems
