# Choreography file format

Reference for `choreo/figures.yaml` and `choreo/drills.yaml`. The schema lives in
`src/tango_sergeant/choreo/model.py`; `tango choreo check` validates both files.
`choreo/notes.yaml` holds the owner's original lesson notes, verbatim.

## Counts

`Q` = 1 count, `S` = 2 counts. A count is one quick step. Sequences are padded with `WAIT`
counts to the next 8-count phrase.

## figures.yaml

```yaml
figures:
  resolution:                      # id, used by drills.yaml and rules
    name: Resolution (TA basic, TA close)
    verified: false                # flips to true only after the teacher confirms it
    aliases: [TA basic, TA close]
    start: {leader: RF, follower: LF}   # weighted foot of each role before step 1
    end:   {leader: LF, follower: RF}   # optional; checked against the steps
    steps:
      - count: Q
        leader:   {foot: LF, action: fwd}
        follower: {foot: RF, action: back}
        cue: {short: "FORWARD", long: "Forward on the left"}   # short: 1-2 words
        lead: {short: "Chest forward", long: "Your chest goes toward her first"}   # leader
        feel: {short: "He comes, back", long: "His chest comes: reach back"}         # follower
        note: "QQS (TA basic)"     # the owner's wording this step came from
        verified: false
    explain:                       # teaching text for L0; all fields expected
      what: ...
      leader_does: ...
      follower_does: ...
      how_to_lead: ...
      how_to_follow: ...           # expected on every figure once any figure has it
      common_mistakes: ...
      how_to_remember_direction: ...
    calls:
      l1: ["Forward...", "side...", "close: quick, quick, slow"]   # exactly one per step
      l2: "RESOLUTION"
      tip: {leader: "Stop upright. That closes her.", follower: "Close when he stops."}
    clips:
      - {video_id: XXXXXXXXXXX, start: 12.0, end: 31.5, role_focus: leader}
```

`lead` and `feel` are the torso cues (SPEC sections 5 and 7): what the leader's chest does that
causes the step, and what the follower feels and answers. `short` is spoken in the torso layer
(at most 3 words, an error otherwise), `long` is shown. Give both roles or neither (a warning).
`calls.tip` is one sentence per role, said between repetitions (at most 8 words, a warning).

A figure may also carry `lead_in: <figure>` (its own clip is shown after that figure's steps;
ignored in a drill; SOLVER 16) and `hidden: true` (loaded, checked and solvable, but left out
of `figures.json`, so the app does not show it; a sequence that uses it is an error). Hidden
is for a figure nobody can vouch for yet.

Per-role step fields:

| field | values | notes |
|---|---|---|
| `foot` | `LF`, `RF` | the moving foot; for `pivot`, the foot pivoted on; omit for `hold` |
| `action` | `fwd back side close cross pivot hold brush change` | |
| `weight` | `transfer`, `none` | default: `transfer`, except `hold`, `pivot`, `brush` |
| `dir` | `L R fwd back diag-L diag-R` | optional |
| `cross` | `front`, `behind` | only with `action: cross` |
| `pivot` | `{degrees: 180}`, `{degrees: -45, feet: both}` | positive = counter-clockwise; required with `action: pivot`; `feet: both` (with `action: pivot` only): neither foot travels, each turns on its own ball, the body stays put (SOLVER 5) |
| `turn` | degrees | hip rotation during the step, positive = left |
| `partner_side` | `inside outside-right outside-left` | default `inside` |
| `place` | `{x: , y: }` | landing point in metres, mover's frame; omit for the default |
| `lower` | metres | extra knee bend, held until changed |
| `chest` | degrees | leader only: his chest turned from his hips, positive = left, held until changed; `0` gives it back to aiming at her; allowed on a `hold` |
| `collect` | `true` | on `fwd`, `back`, `side` only: the stepping foot comes in beside the standing foot first and then goes out, even when it already stands where it is to land (step to the side, collect, step to the side; SOLVER 19.1) |
| `direct` | `true` | on `fwd`, `back`, `side` only, not with `collect`: the foot goes from where it stands to its landing in one line, not through the point beside the standing foot (the back foot of a rock stepping out to the side, where the partner's foot is beside the standing one; SOLVER 20.7) |

A role set to null (or omitted) stays still for that step.

Conventions in the real library: left/right in figure ids are the leader's (`side_step_left`,
`walk_in_right`); mirrored figures are separate ids with their own level. A figure has one fixed
ending, so one figure of the teacher's with two endings is two ids (`resolution` closes with weight,
`resolution_touch` without; the studio's "TA close" is the resolution). A rock step is a short `fwd`
with a `place`, followed by a `change` onto the other foot whose `place` has the same length and the
opposite sign, so the foot stays where it stands and only the weight moves. Write `change`, not
`back`: the footwork sheet, the app's card and the follower's calls are made from the action, and
a foot that stays must not be shown or called as a step. Open questions for the teacher go in `note:` (the step's note is what the
footwork sheet prints).

## drills.yaml

```yaml
sequences:
  seq2_cadencias:
    name: Cadencias
    start: {leader: RF, follower: LF}
    notes:                          # the owner's lines this sequence expands
      - "2 walks (S S) → 2 cadencias (QQS S? → written QQ S S, QQ S S)"
    items:
      - figure: walk_inside         # a figure from the library
        reps: 2
      - hold: 2                     # counts of stillness
      - steps: [ ... ]              # one-off steps, same format as figure steps
rules:                              # the teacher's start/end rules
  - kind: followed_by               # followed_by | preceded_by | end_free
    figure: forward_ochos
    allowed: [resolution_touch]     # TA close = the resolution; here its left-foot-free ending
    text: "end with TA close (LF free, left side)"
  - kind: end_free
    figure: resolution_touch
    role: leader
    foot: LF
```

## What the validator checks

Errors (content unusable): a foot moves while it carries the weight; a pivot on the free foot; a
figure's declared `end` differs from where its steps leave the weight; consecutive figures in a
sequence do not chain (weighted feet differ); unknown figure ids; a broken rule; L1 call count
differs from step count; schema violations (with file, figure and field named).

Warnings (content incomplete): missing explain fields, L1 or L2 calls, or reference clips.

Not checked yet (SOLVER.md section 5): whether the two roles' footwork describes the same movement
geometrically. The motion solver reports that once it exists.
