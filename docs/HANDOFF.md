# Handoff notes

## For Fable: add free spans to the spec (owner decision, 2026-12-04)

Some recordings contain passages that flow off a steady count (expressive rubato written into the
arrangement). The owner chose to mark them as **free spans** instead of forcing a grid onto them or
rejecting the track.

Implemented in the pipeline (P1):

- `beats.json` gains `free: [[start, resume), ...]`. Spans come from passages where the fitted grid
  leaves the tracker's own beats for 3+ counts, plus passages marked by hand
  (`tango beats <id> --free START-END`, cleared with `--clear-free`), widened to whole phrases.
  `resume` is the phrase start where drilling continues.
- The check file is silent inside free spans; a falling tone marks the start, a rising tone the resume.
- Verdict: free spans make a track `check`; more than 30% free makes it `avoid`.

Agreed behaviour for the drill, to be specified for P3 (compile) and P5 (app):

- No step calls inside a free span. The voice gives a persona line such as "FREE. Walk to the music"
  or "Hold the embrace".
- A sequence interrupted by a free span resumes at the resume point with a count-in on the 4 counts
  before it. Whether it restarts the interrupted figure or the whole sequence is not decided yet.
- Sequences should prefer to start where they can finish before the next free span.

Please add a section to `docs/SPEC.md` (section 4 for the grid, section 10/11 for drill behaviour) and
decide the restart rule.

## For Fable: C1 is unblocked (2026-12-05)

P2 is done. Write `choreo/figures.yaml` and `choreo/drills.yaml` for the C1 figures against
`docs/CHOREO.md`; the owner's notes are in `choreo/notes.yaml`. Run `uv run tango choreo check
--warnings` until there are no errors, and `uv run tango footwork-sheet` for the teacher review.
P3 (compile) and P6 (solver) wait on this content.
## For Fable: decisions taken in P3 that touch the spec (2026-12-05)

Taken by Opus while the owner was away; confirm or revise in the spec.

- **Free spans:** a repetition is only placed where it fits entirely before the next free span (and
  its count-in is outside spans too). Nothing is ever interrupted, which sidesteps the restart rule.
- **Personas that cannot keep up:** instead of failing the build (SPEC section 7), a persona whose
  calls or count words do not fit at a tempo is left out of that timeline, with the reason in
  `warnings`. The build fails only if no persona fits.
- **Drill shape:** count-in on the 4 counts before each repetition; one rest phrase between
  repetitions (between-rep line, then the next count-in).
- **First call of a repetition** may replace the count-in's "EIGHT" (calls have priority).
- **Announcement timing:** L1 at the phrase start before the figure; L2 starting 4 counts before;
  L3 ending just before the figure.
- **Count words** are spoken faster (speed 1.5) than in the first draft so they fit one count at
  110-120 counts/min.

## From Fable: C1 content and spec decisions (uncommitted, for Opus to review and commit)

### C1 is written

`choreo/figures.yaml` (14 figures) and `choreo/drills.yaml` (4 sequences, 1 rule).
`tango choreo check --warnings`: 0 errors, 14 warnings (all "no reference clip", expected until P10).
Everything is `verified: false`. No validator rule conflicted with a real figure.

| sequence | counts | padded | ends on the starting foot |
|---|---|---|---|
| `warmup` | 24 | 24 | yes |
| `seq1` | 32 | 32 | yes (a final change of weight fills the last two counts) |
| `seq1b` | 22 | 24 | yes |
| `seq2` | 32 | 32 | no: ends on a resolution, leader's weight on the left |

Figures: `walk_in`, `walk_in_right`, `walk_out`, `weight_change_left`, `weight_change_right`,
`side_step_left`, `side_step_right`, `resolution`, `ta_close`, `salida`, `cruzada`, `baldosa`,
`cadencia_in_place`, `hesitation`. `cruzada` and `baldosa` are C2 figures brought forward because seq1
and seq1b need them. The mirrored figures (`*_right`, `*_left`) exist because a figure has one fixed
starting foot and the warm-up repeats to the other side.

Not expanded: the last line of seq1 ("Bk, side, side, fwd ochos ×4 (4.5) → resolution") waits for
forward ochos in C2, with the two ocho rules (kept as comments at the end of `drills.yaml`).

### What Opus should do next

1. Review and commit the two YAML files and the document changes. Nothing under `src/`, `app/`,
   `tests/` or `scripts/` was touched, nor `choreo/personas.yaml`.
2. `uv run pytest -q` passes (112) and `uv run ruff check .` is clean with this content in place.
3. Footwork sheet: the figure-level `note` (the full list of questions for the teacher) is not printed,
   only step notes are. Please print `Figure.note` under the figure heading, and the sequences with
   their item notes, since several open questions are about the sequences.
4. P3 against the real content: `tango build` for the four sequences. L1 calls are one word wherever
   the gap before the step is one count; longer phrases appear only on a slow after a slow.
5. Changes to implement from `docs/SPEC.md` (all marked **[changed]**):
   - announcements: consecutive repetitions of a figure are announced once (the compiler announces
     every repetition today); step calls and count-in words have priority, an overlapping
     announcement moves to an earlier gap or is dropped;
   - the between-rep line must fit the first 4 counts of the rest phrase, else silence;
   - when a sequence ends with the other foot free (seq2), a change of weight on the first slow of
     the rest phrase, shown on screen.
6. Changes to implement from `docs/SOLVER.md` (P6), all marked "added with C1":
   - 4.3 Replace: a step whose target is where the foot already stands keeps the foot planted. The
     cadencia and the hesitation depend on it;
   - 5 Lane changes: when `partner_side` changes, the leader's landing shifts sideways and the
     follower walks straight. `walk_out`, `salida` and `cruzada` depend on it;
   - 6: the weight change in the rest phrase, as above.
7. `baldosa` carries explicit `place` values so the box closes (SOLVER 8.9 golden case). Check it
   when P6 exists.

### Spec decisions (P3 items above)

| item | decision |
|---|---|
| Free spans in the spec | Added: SPEC section 4 (grid, check file, verdict) and section 10 (drill). |
| Restart rule | Not needed. Accepted as built: a repetition, count-in included, is placed only outside free spans, so nothing is interrupted. Resume is the next repetition that fits. |
| Personas that cannot keep up | Accepted: left out with a warning; the build fails only if none fits. The app offers only the personas in the timeline. SPEC sections 7 and 13 changed. |
| Drill shape | Accepted: count-in on the 4 counts before each repetition, exactly one rest phrase. Added: the line must fit the first 4 counts; weight change in the rest phrase when needed. |
| First call replaces "EIGHT" | Accepted, and only when the first step has a call at that figure's level. |
| Announcement timing | Accepted (L1 8 counts before, L2 4 counts before, L3 ending just before). Revised: one announcement for consecutive repetitions; calls have priority over announcements. |
| Faster count words | Accepted: rate 1.5 by default, a per-persona prosody parameter. |

### Open questions for the teacher (all also in the YAML notes)

1. Warm-up: the count (all slows assumed; or walk, walk, side on slows and the two changes on quicks);
   whether "repeat both directions" means the mirror starting with the right foot; whether "Weight
   changes, start FLOD" is a separate exercise and how many changes.
2. Walks: "in" = in line, "out" = outside partner on her right side, both "out" steps outside; how
   the couple returns in line.
3. Resolution / TA basic: does the close take weight (assumed yes, right foot free afterwards)?
4. TA close: a different figure, or the resolution's steps with no weight on the close (assumed)?
   What does "left side" mean in "LF free, left side"?
5. Salida: right foot back, third step outside partner, one slow per step (all assumed).
6. "fwd cross": one more forward step, then leader closes while she crosses, on slows (assumed).
7. Baldosa with "LF lead": starts with the left foot forward (assumed), with the left foot to the
   side, or with the right foot back? Its count. Does the box stay on the spot?
8. seq1b: are the box, the repeating resolutions and the walks danced in a row (assumed) or three
   separate choices? Do repeating resolutions close without weight (assumed) or change weight between?
9. Cadencia: quick quick slow slow as four rocks forward and back (assumed); or quick quick slow and
   a pause; or the slows are a close and a change in place. This is the count marked VERIFY.
10. Hesitation: rock forward, back, draw the foot in and hold without weight (assumed); or a close
    with weight, which would start the second hesitation on the right foot.
11. Sign convention of `outside-right` (SOLVER section 5): the leader's right foot passes her right
    side.

## For Fable: cue redesign after a beginner usability review (2026-12-05)

An Opus reviewer acting as a beginner with one or two classes read the seq1 and seq2 transcripts
at the owner's pace. What failed: the follower heard the leader's calls; calls ended about 0.14 s
before the step (too late to act on); quicks were dropped unevenly, so the chant fell out of phase;
"NEXT" sometimes named a figure two ahead in half time; the same step was worded differently from
one repetition to the next; "CROSS" told the leader to do the follower's step. What worked: the
half-time pacing, L2 at normal speed, short lines between repetitions.

Implemented (needs ratifying in SPEC sections 7 and 10):

- **Per-role calls.** The follower's calls are generated from her footwork ("Right back", "side");
  the app plays one role (`settings.role`). Cruzada's leader cue is now CLOSE (she crosses).
- **Two step-timing modes.** "ahead": the call ends 0.5 s before the step, scaled down on short
  steps to 40 % of the gap, never under 0.35 s. "chant": a step right after a quick is said on its
  count, as a confirmation.
- **Rhythm preview** for figures with quicks ("RESOLUTION: forward, side, close.") said within the
  figure before, with "NEXT: NAME" and the bare name as fallbacks. "NEXT" always names the very
  next figure.
- **One wording per step position** for the whole drill.
- **Priorities:** preview > call ahead > chant > announcement > repeated call (IN after IN) >
  count-in > line. Count-in words are filler: a call or an announcement takes their place.
- `tango build --rest N`: N rest phrases between repetitions (default 1).
- `tango transcript --role follower` reviews what the follower hears.

Proposed next (eyes-free drilling, not built yet; owner feedback: hard to look at the phone):

- **Auto half time:** the app picks the half-time build while any figure in the drill is L0 or L1.
- Stereo panning of left/right-foot calls, a soft tick on the count when no word plays, a big
  full-screen cue, haptics on step counts.
- A Chatterbox worker voice (P11) for real shouting, and accent cloning from an owner-supplied
  reference clip.
