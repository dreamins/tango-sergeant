"""Expand a sequence into a flat list of counted steps."""

from __future__ import annotations

from dataclasses import dataclass

from ..grid import PHRASE_LEN
from .model import Cue, FigureRef, HoldItem, InlineSteps, Sequence, Step

WAIT = Step(count="Q", cue=Cue(short="WAIT", long="Wait for the phrase"), verified=True)


@dataclass(frozen=True)
class ExpandedStep:
    index: int  # position in the expanded sequence
    start: int  # count offset from the start of the sequence
    step: Step
    figure: str | None  # None for inline steps and holds
    rep: int = 0  # repetition of the figure, from 0
    step_in_figure: int = 0
    verified: bool = False
    padding: bool = False

    @property
    def counts(self) -> int:
        return self.step.counts

    @property
    def end(self) -> int:
        return self.start + self.counts


def expand_sequence(sequence: Sequence, figures: dict) -> list[ExpandedStep]:
    """Flatten a sequence; unknown figures raise ``KeyError`` (run ``validate`` first)."""
    out: list[ExpandedStep] = []
    at = 0

    def add(step: Step, **kw) -> None:
        nonlocal at
        out.append(ExpandedStep(index=len(out), start=at, step=step, **kw))
        at += step.counts

    for item in sequence.items:
        if isinstance(item, FigureRef):
            fig = figures[item.figure]
            for rep in range(item.reps):
                for i, step in enumerate(fig.steps):
                    add(
                        step,
                        figure=fig.id,
                        rep=rep,
                        step_in_figure=i,
                        verified=fig.verified or step.verified,
                    )
        elif isinstance(item, InlineSteps):
            for i, step in enumerate(item.steps):
                add(step, figure=None, step_in_figure=i, verified=step.verified)
        elif isinstance(item, HoldItem):
            for _ in range(item.hold):
                add(WAIT, figure=None, verified=True)
    return out


def pad_to_phrase(steps: list[ExpandedStep], phrase_len: int = PHRASE_LEN) -> list[ExpandedStep]:
    """Append WAIT counts until the sequence ends on a phrase boundary (SPEC section 5)."""
    total = steps[-1].end if steps else 0
    out = list(steps)
    while total % phrase_len:
        out.append(
            ExpandedStep(
                index=len(out), start=total, step=WAIT, figure=None, verified=True, padding=True
            )
        )
        total += 1
    return out
