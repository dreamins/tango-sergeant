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