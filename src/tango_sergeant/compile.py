"""Compile a drill: sequence + count grid + voice clips -> ``timeline.json`` (SPEC section 10).

Structure of a drill on the track:

    [count-in] rep 1 [rest phrase: between-rep line, count-in] rep 2 ...

Every repetition starts on a phrase start, is padded to a phrase boundary,
and lies entirely outside free spans (it is moved past a span rather than
interrupted). Count-ins never fall in a free span either.

Cues are compiled for every familiarity level (SPEC section 7) and for both
roles; the app picks per figure and per role at run time:

* L1: announced within the figure before it, so "NEXT" is always the very
  next figure. Figures with quicks get a rhythm preview ("RESOLUTION: forward,
  side, close."), with "NEXT: NAME" and the bare name as shorter fallbacks.
  Then a call on every step: the leader hears the figure's L1 script or the
  step's short cue; the follower hears her own footwork ("Right back").
* L2: the figure's name, said starting 4 counts before the figure.
* L3: the name, ending just before the figure starts.

Step timing has two modes. "ahead": a step that comes at least AHEAD_MIN after
the one before it is called early, ending ``lead_for`` seconds before the
count (DEFAULT_LEAD at most, MIN_LEAD at least). "chant": a step right after a
quick has no room to be called ahead, so its word starts on its count. Each
step position of a figure keeps one wording for the whole drill (the planner
picks the first variant that fits every occurrence). A persona is left out
when more than a third of the leader's steps would be silent; the reason goes
in ``warnings`` (half time gives more room).

Playback priorities (``mix.PRIORITY``) when clips collide: rhythm previews >
calls ahead > words on the count > other announcements > calls that only
repeat the previous one > count-in > lines. Announcements and lines may slide
later within their window; clips that cannot fit are dropped."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .choreo import ExpandedStep, Library, expand_sequence, pad_to_phrase
from .choreo.sheet import describe
from .grid import PHRASE_LEN, Grid
from .voice.personas import Persona

COUNT_IN = ["FIVE", "SIX", "SEVEN", "EIGHT"]
DEFAULT_LEAD = 0.5  # a call ends this long before its step: time to hear it and move
AHEAD_MIN = 0.8  # a step at least this long after the previous one is called ahead
MIN_LEAD = 0.35  # never closer than this: below it a call cannot be acted on
QUICK_LEAD = 0.15  # a quick step's call ends this long before it (SPEC 10, rule 3)
QUICK_LEAD_RUN = 0.22  # ... or this long when the step after it is quick too
QUICK_EARLIEST = 0.30  # ... and starts no earlier than this before the previous landing
NAMED_AFTER = 0.10  # a named call starts at least this long after the previous landing


def lead_for(interval: float, lead: float = DEFAULT_LEAD) -> float:
    """How early a call ends before its step: ``lead`` when there is room, less on short
    steps (40 % of the time since the previous step, but at least MIN_LEAD)."""
    return min(lead, max(MIN_LEAD, 0.4 * interval))


GAP = 0.05  # minimum silence between consecutive clips
COUNT_GAP = 0.02  # count-in words are single words: they may sit closer together
DEFAULT_LINES = {
    "between_reps": ["Again."],
    "free": ["Free. Walk to the music."],
}


class CompileError(Exception):
    pass


@dataclass
class ClipInfo:
    file: str
    duration: float


@dataclass
class Voices:
    """Clip lookup per persona: (kind, text) -> clip. Filled by a renderer."""

    personas: dict[str, Persona]
    clips: dict[str, dict[tuple[str, str], ClipInfo]] = field(default_factory=dict)

    def duration(self, persona: str, kind: str, text: str) -> float:
        return self.clips[persona][(kind, text)].duration

    def key_duration(self, persona: str, key: str) -> float:
        kind, text = key.split("|", 1)
        return self.duration(persona, kind, text)


# Each spoken call or count exists in a relaxed and a fast version; the app plays the first
# variant that fits its slot, so the voice is only hurried where the music forces it.
CALL_KINDS = ("call_relaxed", "call")
COUNT_KINDS = ("count_relaxed", "count")


ROLE_NAMES = ("leader", "follower")
ACTION_WORDS = {
    "fwd": "forward",
    "back": "back",
    "side": "side",
    "close": "close",
    "cross": "cross",
    "pivot": "pivot",
    "hold": "hold",
    "brush": "brush",
    "change": "change",
}


def spoken(text: str) -> str:
    """Sentence case for the voice ("IN" -> "In"); capitals are for the screen only."""
    return text[:1].upper() + text[1:].lower()


def role_texts(s: ExpandedStep, lib: Library, role: str) -> list[str]:
    """What the voice may say for this step to this role, preferred first: the long form
    ("Left, in") then the short form ("In"), both in sentence case (SPEC section 7). The
    leader's long form is the figure's L1 script line; the follower's calls are generated from
    her own footwork: she must never hear the leader's feet."""
    if s.padding:
        return ["Wait"]
    if role == "leader":
        texts = []
        if s.figure and lib.figures[s.figure].calls.l1:
            texts.append(lib.figures[s.figure].calls.l1[s.step_in_figure])
        short = spoken(s.step.cue.short)
        if short not in texts:
            texts.append(short)
        return texts
    return follower_texts(s.step)


def torso_cue(s: ExpandedStep, role: str) -> str:
    """The step's spoken torso cue for this role (SPEC section 7: the leader's `lead`, the
    follower's `feel`), sentence case; "" where it has none or the step is padding."""
    if s.padding:
        return ""
    return spoken(s.step.torso(role).short) if s.step.torso(role).short else ""


def torso_texts(s: ExpandedStep, lib: Library, role: str) -> list[str]:
    """The torso layer's forms for this step (SPEC 10, rule 13): the torso cue, then the foot
    forms, which take over where the cue does not fit ahead."""
    cue = torso_cue(s, role)
    feet = role_texts(s, lib, role)
    return ([cue] if cue and cue not in feet else []) + feet


def torso_named_texts(s: ExpandedStep, lib: Library, role: str) -> list[str]:
    """Named forms in the torso layer: "Cruzada: chest on her", then the foot named forms."""
    named = named_texts(s, lib, role)
    cue = torso_cue(s, role)
    if not named or not cue:
        return named
    name = spoken(figure_name(lib, s.figure))
    return [f"{name}: {cue[:1].lower()}{cue[1:]}", *named]


def follower_word(step) -> str:
    """The follower's word for a step (SPEC section 7, "The follower's words")."""
    rs = step.follower
    if rs is None or rs.action == "hold":
        return "hold"
    if rs.action == "close" and not rs.transfers:
        return "touch"  # "close" always takes weight
    if rs.partner_side.startswith("outside") and rs.action in ("fwd", "back"):
        return "out"
    return ACTION_WORDS[rs.action]


def follower_texts(step) -> list[str]:
    """The follower's calls: "Right, back" then "Back"; "hold" and "pivot" name no foot."""
    word = follower_word(step)
    rs = step.follower
    if word in ("hold", "pivot") or rs is None or rs.foot is None:
        return [spoken(word)]
    side = "Left" if rs.foot == "LF" else "Right"
    return [f"{side}, {word}", spoken(word)]


def step_cue(step, role: str) -> str:
    """The short word shown on screen for a figure step and role (capitals)."""
    return step.cue.short.upper() if role == "leader" else follower_word(step).upper()


def role_cue(s: ExpandedStep, lib: Library, role: str) -> str:
    """The short word shown on screen for this role."""
    return "WAIT" if s.padding else step_cue(s.step, role)


def self_naming(lib: Library, figure: str, role: str) -> bool:
    """True when every step of the figure has the same short word for this role (IN, IN; OUT,
    OUT; CHANGE): its calls already say what it is, so it is not announced at L1."""
    return len({step_cue(st, role) for st in lib.figures[figure].steps}) == 1


def named_texts(s: ExpandedStep, lib: Library, role: str) -> list[str]:
    """The named call forms of a figure's first step (SPEC 10, rule 4): "Salida: right, back",
    then "Salida: back". Empty for a self-naming figure."""
    if s.padding or not s.figure or self_naming(lib, s.figure, role):
        return []
    name = spoken(figure_name(lib, s.figure))
    return [f"{name}: {text[:1].lower()}{text[1:]}" for text in role_texts(s, lib, role)]


def figure_name(lib: Library, figure: str) -> str:
    fig = lib.figures[figure]
    return fig.calls.l2 or fig.name.upper()


def has_quick(lib: Library, figure: str) -> bool:
    return any(st.counts == 1 for st in lib.figures[figure].steps)


def preview_text(lib: Library, figure: str, role: str) -> str:
    """L1 announcement. Figures with quicks get the whole rhythm said ahead ("RESOLUTION:
    forward, side, close"), because a quick is too short to call in time; other figures get
    "NEXT: NAME"."""
    fig = lib.figures[figure]
    name = figure_name(lib, figure)
    if not has_quick(lib, figure):
        return f"NEXT: {name}"
    words = [step_cue(st, role).lower() for st in fig.steps]
    return f"{name}: {', '.join(words)}."


def l1_options(lib: Library, figure: str, role: str, preview: bool = True) -> list[str]:
    """L1 announcement options, preferred first: the rhythm preview (when ``preview`` and the
    figure has quicks), then "NEXT: NAME". None for a self-naming figure. Never the bare name:
    said inside the figure before, a bare name sounds like an order to do it now."""
    if self_naming(lib, figure, role):
        return []
    name = figure_name(lib, figure)
    options = [f"NEXT: {name}"]
    if preview and has_quick(lib, figure):
        options.insert(0, preview_text(lib, figure, role))
    return options


# Said by the app on the headset's pause and resume (SPEC section 10, pocket), and by two phones
# in sync (SPEC 11): the partner's WHAT?, a lost link and the pair out of step, in a rest
# (app/pairclock.js, app/pairsession.js).
APP_WORDS = (
    "Paused.",
    "From the top.",
    "Partner asked. Wait.",
    "Link lost.",
    "Out of step. Pause and tap along.",
)


def outline_text(lib: Library, steps: list[ExpandedStep], half: bool) -> str:
    """The sequence said once before the run (SPEC section 10, rule 10): its figures by their
    L2 names, repeats of one figure said once, then the speed."""
    names: list[str] = []
    last = None
    for s in steps:
        if s.figure and not s.padding and s.step_in_figure == 0 and s.figure != last:
            names.append(figure_name(lib, s.figure).capitalize())
            last = s.figure
    return ". ".join(names) + (". Half time." if half else ". Normal speed.")


TORSO_OUTLINE = " By the chest."  # added to the outline of a torso run (SPEC 7, speed stages)


def needed_texts(steps: list[ExpandedStep], lib: Library, persona: Persona) -> set[tuple[str, str]]:
    texts = {(kind, t) for t in COUNT_IN for kind in COUNT_KINDS}
    texts |= {("announce", outline_text(lib, steps, half)) for half in (False, True)}
    texts.add(("announce", outline_text(lib, steps, True) + TORSO_OUTLINE))
    texts |= {("announce", word) for word in APP_WORDS}
    for s in steps:
        for role in ROLE_NAMES:
            forms = role_texts(s, lib, role) + torso_texts(s, lib, role)
            if s.figure and s.step_in_figure == 0 and s.rep == 0:
                forms = forms + named_texts(s, lib, role) + torso_named_texts(s, lib, role)
            texts |= {(kind, text) for text in forms for kind in CALL_KINDS}
        if s.figure:
            name = figure_name(lib, s.figure)
            texts |= {("announce", name), ("announce", f"NEXT: {name}")}
            for role in ROLE_NAMES:
                texts |= {("announce", text) for text in l1_options(lib, s.figure, role)}
    for category in ("between_reps", "free"):
        for line in persona.lines.get(category) or DEFAULT_LINES[category]:
            texts.add(("line", line))
    return texts


def needed_groups(steps: list[ExpandedStep], lib: Library) -> list[tuple[str, list[str]]]:
    """Texts spoken as one sentence and cut into clips: the count-in and each figure's calls
    per role. Clips cut from one sentence keep one intonation."""
    groups: list[tuple[str, list[str]]] = [(kind, list(COUNT_IN)) for kind in COUNT_KINDS]
    seen: set[str] = set()
    for s in steps:
        if not s.figure or s.figure in seen or s.padding:
            continue
        seen.add(s.figure)
        figure_steps = [x for x in steps if x.figure == s.figure and x.rep == 0][
            : len(lib.figures[s.figure].steps)
        ]
        for role in ROLE_NAMES:
            per_step = [role_texts(x, lib, role) for x in figure_steps]
            cues = [torso_cue(x, role) for x in figure_steps]
            for kind in CALL_KINDS:
                groups.append((kind, [texts[0] for texts in per_step]))
                if any(len(texts) > 1 for texts in per_step):
                    groups.append((kind, [texts[-1] for texts in per_step]))
                if all(cues):  # the torso cues of a figure, said as one sentence
                    groups.append((kind, cues))
    return groups


def collect_clips(store, persona: Persona, steps: list[ExpandedStep], lib: Library):
    """Render (or reuse) every clip a drill needs; returns ({(kind, text): ClipInfo}, rendered)."""
    found: dict[tuple[str, str], ClipInfo] = {}
    fresh = 0
    for kind, texts in needed_groups(steps, lib):
        clips, new = store.get_group(texts, persona, kind)
        fresh += new
        for text, clip in zip(texts, clips, strict=True):
            found.setdefault((kind, text), ClipInfo(clip.file, clip.duration))
    for kind, text in sorted(needed_texts(steps, lib, persona)):
        if (kind, text) not in found:
            clip, new = store.get(text, persona, kind)
            fresh += new
            found[(kind, text)] = ClipInfo(clip.file, clip.duration)
    return found, fresh


def _placements(
    grid: Grid, length: int, reps: int, half: bool, rest_phrases: int = 1
) -> tuple[list[int], list[int]]:
    """Where each repetition starts.

    ``usable`` lists the count indices steps may land on (every other count in
    half time); a *position* is an index into ``usable``. Each repetition
    starts on a phrase start, needs the ``len(COUNT_IN)`` positions before it
    for the count-in, and is followed by one rest phrase (between-rep line and
    the next count-in). Nothing may fall in a free span. Returns (start
    positions, usable).
    """
    counts = np.array(grid.beats)
    step_every = 2 if half else 1
    # In half time keep the counts in step with the phrase starts (which may fall on odd counts).
    first_phrase = int(np.argmin(np.abs(counts - grid.phrases[0]))) if grid.phrases else 0
    usable = list(range(first_phrase % step_every, len(counts), step_every))
    pos_of = {c: k for k, c in enumerate(usable)}
    phrase_positions = [
        pos_of[i] for i in (int(np.argmin(np.abs(counts - p))) for p in grid.phrases) if i in pos_of
    ]

    def is_free(pos: int) -> bool:
        t = counts[usable[pos]]
        return any(a <= t < b for a, b in grid.free)

    starts: list[int] = []
    earliest = len(COUNT_IN)
    for _ in range(reps):
        for k in phrase_positions:
            if k < earliest or k + length > len(usable):
                continue
            if any(is_free(q) for q in range(k - len(COUNT_IN), k + length)):
                continue
            starts.append(k)
            earliest = k + length + PHRASE_LEN * rest_phrases
            break
        else:
            break
    return starts, usable


def _when(event: dict) -> float:
    for key in ("time", "at", "from"):
        if key in event:
            return event[key]
    return event["L3"]["end"]


def compile_drill(
    grid: Grid,
    lib: Library,
    sequence_id: str,
    voices: Voices,
    reps: int = 4,
    half: bool = False,
    lead: float = DEFAULT_LEAD,
    track: dict | None = None,
    rest_phrases: int = 1,
) -> dict:
    if sequence_id not in lib.sequences:
        raise CompileError(f"unknown sequence {sequence_id!r}")
    steps = pad_to_phrase(expand_sequence(lib.sequences[sequence_id], lib.figures))
    length = steps[-1].end
    starts, usable = _placements(grid, length, reps, half, rest_phrases)
    if not starts:
        raise CompileError(
            f"{sequence_id} ({length} counts) does not fit anywhere on this track "
            "outside free spans"
        )
    counts = np.array(grid.beats)

    def time(pos: int) -> float:
        return float(counts[usable[pos]])

    events: list[dict] = []
    warnings: list[str] = []
    for r, k in enumerate(starts):
        # Count-in words on the 4 counts before the repetition; each starts on its count. They
        # only fill room the first figure's announcement leaves (lower priority).
        for j, word in enumerate(COUNT_IN):
            pos = k - len(COUNT_IN) + j
            events.append(
                {
                    "type": "count",
                    "rep": r,
                    "text": word,
                    "at": round(time(pos), 4),
                    "slot": round(time(pos + 1) - time(pos) - COUNT_GAP, 4),
                    "variants": [f"{kind}|{word}" for kind in COUNT_KINDS],
                }
            )
        if r > 0:
            prev_end = starts[r - 1] + length
            events.append(
                {
                    "type": "line",
                    "rep": r,
                    "category": "between_reps",
                    "from": round(time(prev_end), 4),
                    "until": round(time(k - len(COUNT_IN)) - GAP, 4),
                }
            )
        times = [time(k + s.start) for s in steps]
        rep_end = time(min(k + length, len(usable) - 1))
        # A step too soon after the one before to be called ahead is said on its count.
        on_count = [i > 0 and times[i] - times[i - 1] < AHEAD_MIN for i in range(len(steps))]
        window_start = time(k - len(COUNT_IN))  # where the next announcement may begin
        for i, s in enumerate(steps):
            pos = k + s.start
            t = times[i]
            # The first step gets two counts of room before it (it follows the count-in).
            prev = times[i - 1] if i else time(k - 2)
            step_lead = lead_for(t - prev, lead)
            nxt = times[i + 1] if i + 1 < len(times) else rep_end
            chant = {
                "mode": "chant",
                "call_start": round(t, 4),
                "slot": round(nxt - t - COUNT_GAP, 4),
            }
            if not on_count[i]:
                # Room to call ahead: the call ends `step_lead` before the step, so there is
                # time to hear it and move. If no wording fits, the planner tries the shortest
                # lead, then the count itself, before leaving the step silent.
                timings = [
                    {
                        "mode": "ahead",
                        "call_end": round(t - step_lead, 4),
                        "slot": round(t - step_lead - prev - GAP, 4),
                    }
                ]
                if step_lead > MIN_LEAD:
                    timings.append(
                        {
                            "mode": "ahead",
                            "call_end": round(t - MIN_LEAD, 4),
                            "slot": round(t - MIN_LEAD - prev - GAP, 4),
                        }
                    )
                # Last resort before the count (rule 2): the short form at the shortest lead,
                # starting on the previous landing itself, without the gap after it.
                timings.append(
                    {
                        "mode": "ahead",
                        "call_end": round(t - MIN_LEAD, 4),
                        "slot": round(t - MIN_LEAD - prev, 4),
                        "only": {
                            role: [f"{kind}|{role_texts(s, lib, role)[-1]}" for kind in CALL_KINDS]
                            for role in ROLE_NAMES
                        },
                    }
                )
                timings.append(chant)
            else:
                # A quick step is called in the gap between the two landings, one step ahead of
                # the feet (rule 3), in its short form only: it ends QUICK_LEAD before its step
                # (QUICK_LEAD_RUN when another quick follows) and may slide later down to its
                # landing; the word on the count is the last resort.
                run = i + 1 < len(steps) and on_count[i + 1]
                quick = {
                    "mode": "quick",
                    "call_end": round(t - (QUICK_LEAD_RUN if run else QUICK_LEAD), 4),
                    "earliest": round(prev - QUICK_EARLIEST, 4),
                    "slot": round(t - (prev - QUICK_EARLIEST), 4),
                    "only": {
                        role: [f"{kind}|{role_texts(s, lib, role)[-1]}" for kind in CALL_KINDS]
                        for role in ROLE_NAMES
                    },
                }
                timings = [quick, chant]
            first = timings[0]
            timing = {k: v for k, v in first.items() if k != "slot"}
            slot = first["slot"]
            # The first step of an announced figure may carry its name (rule 4): at the normal
            # lead only, starting at least NAMED_AFTER after the previous landing.
            first_of_figure = s.figure and s.step_in_figure == 0 and s.rep == 0 and not on_count[i]
            named = {
                role: [
                    f"{kind}|{text}" for kind in CALL_KINDS for text in named_texts(s, lib, role)
                ]
                if first_of_figure
                else []
                for role in ROLE_NAMES
            }
            calls = {
                role: [f"{kind}|{text}" for kind in CALL_KINDS for text in role_texts(s, lib, role)]
                for role in ROLE_NAMES
            }
            # A torso cue that could not stand alone (padding, none) gives an empty list.
            torso_keys = {
                role: [f"{kind}|{torso_cue(s, role)}" for kind in CALL_KINDS]
                if torso_cue(s, role) and torso_cue(s, role) not in role_texts(s, lib, role)
                else []
                for role in ROLE_NAMES
            }
            torso_named = {
                role: (
                    [
                        f"{kind}|{text}"
                        for kind in CALL_KINDS
                        for text in torso_named_texts(s, lib, role)[:1]
                    ]
                    + named[role]
                    if torso_keys[role] and named[role]
                    else named[role]
                )
                for role in ROLE_NAMES
            }
            events.append(
                {
                    "type": "step",
                    "place": s.index,
                    "named": named,
                    "named_end": round(t - step_lead, 4),
                    "named_slot": round(t - step_lead - prev - NAMED_AFTER, 4),
                    "rep": r,
                    "index": s.index,
                    "count": int(usable[pos]),
                    "time": round(t, 4),
                    "counts": s.counts,
                    "figure": s.figure,
                    "key": f"{s.figure}/{s.step_in_figure}" if s.figure else "wait",
                    "padding": s.padding,
                    "verified": s.verified,
                    "leader": describe(s.step.leader),
                    "follower": describe(s.step.follower),
                    "text": s.step.cue.long or s.step.cue.short,
                    "cue": {role: role_cue(s, lib, role) for role in ROLE_NAMES},
                    **timing,
                    "lead": round(step_lead, 4),
                    "call_slot": round(slot, 4),
                    "timings": timings,
                    "calls": calls,
                    # The torso layer (rule 13): the torso cue, said ahead only, then the foot
                    # forms. `torso_cue` names the clips that may only be said ahead.
                    "torso_cue": torso_keys,
                    "torso": {role: torso_keys[role] + calls[role] for role in ROLE_NAMES},
                    "torso_named": torso_named,
                    "torso_text": {
                        role: "" if s.padding else s.step.torso(role).long for role in ROLE_NAMES
                    },
                    # Rule 6: the same word twice is a repeat only in a self-naming figure.
                    "self_naming": {
                        role: bool(s.figure) and self_naming(lib, s.figure, role)
                        for role in ROLE_NAMES
                    },
                }
            )
            # Announce each figure once per run of repetitions, inside the previous figure (or
            # the count-in, for the first): "NEXT" always means the very next figure.
            if s.figure and s.step_in_figure == 0 and s.rep == 0:
                name = figure_name(lib, s.figure)
                # The rhythm preview earns its place only where a step of the figure has to be
                # said on its count (no room to call it ahead): never in half time.
                n = len(lib.figures[s.figure].steps)
                preview = any(on_count[i : i + n])
                until = round(t - step_lead, 4)
                events.append(
                    {
                        "type": "announce",
                        "rep": r,
                        "place": s.index,
                        "steps": [
                            x.index for x in steps if x.figure == s.figure and x.index >= s.index
                        ][: len(lib.figures[s.figure].steps)],
                        "figure": s.figure,
                        # Said within the previous figure (from "after"), so "NEXT" is always
                        # the very next figure; the longest option that fits is used.
                        "L1": {
                            **{
                                role: l1_options(lib, s.figure, role, preview)
                                for role in ROLE_NAMES
                            },
                            "preview": preview and has_quick(lib, s.figure),
                            "at": round(
                                max(time(k - len(COUNT_IN)), time(max(0, pos - PHRASE_LEN))), 4
                            ),
                            "after": round(window_start, 4),
                            "until": until,
                        },
                        # L2 also says "NEXT": 4 counts ahead usually falls in the figure before.
                        "L2": {
                            "text": f"NEXT: {name}",
                            "at": round(max(window_start, time(max(0, pos - 4))), 4),
                            "until": until,
                        },
                        "L3": {"text": name, "end": until},
                    }
                )
            if s.figure and s.step_in_figure == 0:
                window_start = t  # every figure start, repetitions included
    for a, b in grid.free:
        events.append({"type": "free", "from": a, "until": b, "category": "free"})

    usable_personas = _check_fit(events, voices, warnings)
    if not usable_personas:
        raise CompileError("no persona can keep up at this tempo:\n" + "\n".join(warnings))
    if half:
        _warn_torso(events, voices, usable_personas, warnings)
    if len(starts) < reps:
        warnings.append(f"only {len(starts)} of {reps} repetitions fit on this track")

    events.sort(key=_when)
    timeline = {
        "version": 2,
        "track": track or {},
        "drill": {
            "sequence": sequence_id,
            "reps": len(starts),
            "counts_per_rep": length,
            "half_time": half,
            "lead": lead,
            "rest_phrases": rest_phrases,
        },
        "grid": {
            "beats": grid.beats,
            "phrases": grid.phrases,
            "free": grid.free,
            "tempo": grid.tempo,
        },
        "personas": usable_personas,
        "outline": outline_text(lib, steps, half),
        "outline_torso": outline_text(lib, steps, half) + TORSO_OUTLINE if half else "",
        "app_words": list(APP_WORDS),
        "clips": {
            p: {
                f"{kind}|{text}": {"file": c.file, "duration": c.duration}
                for (kind, text), c in voices.clips[p].items()
            }
            for p in usable_personas
        },
        "lines": {
            p: {
                category: list(voices.personas[p].lines.get(category) or DEFAULT_LINES[category])
                for category in DEFAULT_LINES
            }
            for p in usable_personas
        },
        "events": events,
        "warnings": warnings,
    }
    _warn_silent(timeline)
    return timeline


def _warn_torso(
    events: list[dict], voices: Voices, personas: list[str], warnings: list[str]
) -> None:
    """Rule 13: list every torso cue that fits ahead in no voice (it falls back to the foot)."""
    missed: dict[tuple[str, str], str] = {}
    for e in events:
        if e["type"] != "step":
            continue
        ahead = [x["slot"] for x in e["timings"] if x["mode"] == "ahead"]
        for role in ROLE_NAMES:
            keys = e["torso_cue"][role]
            if not keys or (role, e["key"]) in missed:
                continue
            room = max(ahead, default=0.0)
            if not any(voices.key_duration(p, k) <= room for p in personas for k in keys):
                need = min(voices.key_duration(p, k) for p in personas for k in keys)
                missed[(role, e["key"])] = (
                    f"torso cue {keys[0].split('|', 1)[1]!r} ({role}, {e['key']}) fits in no "
                    f"voice: needs {need:.2f} s, room {room:.2f} s; the foot form is said"
                )
    warnings.extend(missed.values())


def _warn_silent(timeline: dict) -> None:
    """Check every persona with the planner itself (SPEC section 10): a persona that leaves more
    than MAX_SILENT of the leader's steps silent at L1 is left out; every other silent step is
    listed in ``warnings``. A slot check alone misses steps crowded out by the calls around
    them, and overrates quick steps, whose calls take the short form only."""
    from .mix import plan  # mix imports this module

    warnings = timeline["warnings"]
    steps = [e for e in timeline["events"] if e["type"] == "step" and not e["padding"]]
    keep = []
    for pid in timeline["personas"]:
        silent = {}
        for role in ROLE_NAMES:
            called = {p.tag for p in plan(timeline, pid, "L1", role=role) if p.kind == "call"}
            silent[role] = [e for e in steps if f"step:{e['rep']}/{e['index']}" not in called]
        if steps and len(silent["leader"]) > MAX_SILENT * len(steps):
            warnings.append(
                f"persona {pid} left out: {len(silent['leader'])} of {len(steps)} leader steps "
                "would be silent at this tempo (try --half)"
            )
            continue
        keep.append(pid)
        for role in ROLE_NAMES:
            if silent[role]:
                where = ", ".join(sorted({f"{e['cue'][role]} ({e['key']})" for e in silent[role]}))
                warnings.append(
                    f"{pid}, {role}, L1: {len(silent[role])} steps silent at playback: {where}"
                )
    if not keep:
        raise CompileError("no persona can keep up at this tempo:\n" + "\n".join(warnings))
    timeline["personas"] = keep
    for part in ("clips", "lines"):
        timeline[part] = {p: v for p, v in timeline[part].items() if p in keep}


MAX_SILENT = 1 / 3  # a persona that would leave more of the steps uncalled is left out


def _check_fit(events: list[dict], voices: Voices, warnings: list[str]) -> list[str]:
    """Personas that can call most steps, for both roles, at a natural pace.

    A step whose call fits no variant stays silent (its footwork is still on screen): the
    voice is never hurried past natural pace. A persona that would leave more than a third of
    either role's steps silent is left out.
    """
    ok: list[str] = []
    steps = [e for e in events if e["type"] == "step" and not e["padding"]]
    for pid in voices.personas:
        silent = {
            role: [
                e
                for e in steps
                if not any(
                    voices.key_duration(pid, v) <= max(x["slot"] for x in e["timings"])
                    for v in e["calls"][role]
                )
            ]
            for role in ROLE_NAMES
        }
        # Only the leader decides: the follower is guided mainly by the previews and names.
        if steps and len(silent["leader"]) > MAX_SILENT * len(steps):
            warnings.append(
                f"persona {pid} left out: {len(silent['leader'])} of {len(steps)} leader step "
                "calls do not fit at this tempo (try --half)"
            )
            continue
        for role in ROLE_NAMES:
            if silent[role]:
                e = silent[role][0]
                shortest = min(voices.key_duration(pid, v) for v in e["calls"][role])
                warnings.append(
                    f"{pid}: {len(silent[role])} of {len(steps)} {role} steps stay silent, e.g. "
                    f"{e['cue'][role]!r} at {e['time']:.2f} s needs {shortest:.3f} s, "
                    f"slot is {max(x['slot'] for x in e['timings']):.3f} s"
                )
        ok.append(pid)
    return ok


def write_timeline(timeline: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(timeline, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
