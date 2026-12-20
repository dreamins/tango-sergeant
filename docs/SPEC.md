# Tango Sergeant — build spec (revision 2)

This is the full task for the implementing agent. It replaces the original spec.
Sections marked **[changed]** differ from the original; the reason is given each time.

## 0. Ground rules for the implementer

1. **Production quality.** Typed, linted, tested Python package with a lockfile and CI. No notebooks, no
   one-off scripts outside `scripts/`.
2. **Nothing personal in the repo.** No person's name (owner, instructor, studio), no machine name, no
   absolute or home-directory paths, no email addresses, in code, docs, tests, examples, commit messages
   or commit metadata. Commits use the GitHub noreply address. A privacy check (section 13) enforces this
   locally and in CI.
3. **The owner's real sequences and figure inventory (sections 6 and 7) ARE committed.** They are the
   product's content and contain no names. Do not replace them with invented examples.
4. **Never committed:** downloaded audio, rendered voice clips, voice-cloning reference clips, the privacy
   denylist, per-user progress, the APK, its signing key. These live in `out/` and `local/`, both gitignored.
5. **GitHub:** private repository first. Ask the owner before the first push and before making it public.
   Before going public, run the privacy check over the whole history. **[changed 2026-12-07]** The
   owner has made it public, after that check over the whole history. Rules 2 and 4 now protect a
   public repository; what may be published as a page is in section 11, "The public preview".
6. **Footwork honesty.** All footwork, teaching text and call scripts start `verified: false` and are
   badged "unverified" everywhere they appear (text, floor view, 3D). Never present guessed footwork as certain.
7. **Local and free.** No metered APIs. Models are downloaded at first run, never committed.

## 1. Goal

A phone app (a real Android app, installed from an APK that carries the drills inside it; section 11
"The Android app") that drills the owner's Argentine tango sequences to real tango recordings. The
computer prepares the content and packs the APK; nothing is served and nothing keeps running. For a
chosen YouTube track the system:

1. downloads the audio and finds counts, 8-count phrases and sections;
2. fits a sequence onto the counts;
3. calls each step in a drill-sergeant voice, timed so each call **ends just before** its count;
4. shows what to do: a **3D animated couple** dancing the figure in time with the music, a feet view,
   and a real teaching video for the figure.

Constraints: personal use; downloaded audio stays on the owner's machine and the owner's phone. The
APK contains the recordings, so it is never distributed, uploaded or committed.
Screen stays awake during a run. **[changed]** Android only; iOS is out of scope.

## 2. Counting **[changed]**

The original said both "the walking pulse is the beat" and "S = 2 beats", which makes a slow step two
seconds long. The owner's notes ("12 34 56 78", QQS = 4 counts) fix the meaning:

- **Count** = one quick step, about 100–140 per minute. This is the grid unit everywhere.
- **Q = 1 count. S = 2 counts** = one walking pulse (50–70 per minute).
- **Phrase = 8 counts.** Musical phrases in tango usually span 16 counts; sequences prefer to start on a
  16-count boundary when one is detected and otherwise on any 8-count phrase start.

## 3. Repository layout

```
pyproject.toml, uv.lock, README.md, LICENSE, .github/workflows/ci.yml
src/tango_sergeant/
  cli.py        # `tango` entry point
  fetch.py      # yt-dlp search/download + metadata
  grid.py       # pure-numpy count grid, phrases, sections
  beats.py      # tracker + per-track overrides → beats.json
  audio.py      # loading, envelopes, check render
  choreo/       # schema, loader, validation, start/end rules
  compile.py    # drill + grid → timeline.json
  voice/        # TTS backends, prosody chain, clip cache
  anim/         # Blender-side motion solver and export (section 9)
  serve.py      # static server for app + out (preview on the computer)
  apk.py        # collect the content, build and install the APK (section 11)
choreo/
  figures.yaml  # 24 figures: footwork both roles, explain text, call scripts, reference clips
  drills.yaml   # the owner's sequences (section 6)
  personas.yaml # voices, prosody, line banks
  tracks.yaml   # approved tracks: video id, title, measured tempo
app/            # the app: static web files (no framework, no build step; three.js is the one runtime dependency)
mobile/         # the Android wrapper: Capacitor config, lockfile, the android/ Gradle project (section 11)
tests/, scripts/check_private.py, .githooks/pre-commit
docs/SPEC.md
out/            # gitignored: per-track audio and grids, voice clips, baked animation, the APK
local/          # gitignored: denylist, voice reference clips, exported progress, build tools, signing key
```

Python is pinned to 3.12 (the TTS dependency does not support 3.14). The development machine is Windows
with no dedicated GPU: everything must run on CPU. Tools assumed on PATH: `uv`, `ffmpeg`, `yt-dlp`, `git`,
and Blender (for section 9).

CLI:

```
tango search "<query>"                 # list candidates, download nothing
tango fetch <video_id>                 # audio → out/<id>/
tango beats <id> [--mode auto|keep|half|double] [--shift N]
tango check <id>                       # music + clicks, for verification by ear
tango build --track <id> --drill seq2 --role leader --reps 4
tango voice render [--persona X]       # render/cached clips for everything the drills need
tango anim bake [--figure X | --drill Y]   # Blender headless → glTF
tango anim preview <figure>            # Blender render → mp4 for review
tango footwork-sheet                   # printable checklist of every unverified item
tango serve                            # preview in a browser on the computer (development only)
tango apk setup                        # build tools into local/tools/, signing key into local/keys/
tango apk [--install]                  # pack the built content into out/apk/tango-sergeant.apk
```

## 4. Audio and count grid

- `tango search` lists `ytsearch5` candidates (id, duration, title, channel, embeddable). The owner
  approves each track; `tango fetch` takes an explicit video id only.
- Tracker: **beat_this** (`beat-this` on PyPI, PyTorch, CPU). **[changed]** No madmom fallback: its PyPI
  release does not support current Python and it needs compiling on Windows. The fallback for a wrong
  grid is manual correction, below.
- Octave normalisation: bring the tracker output into 90–180 counts/min by doubling (insert midpoints)
  or halving (keep the half containing the downbeats). `--mode` overrides; `keep` uses the tracker as is.
- First phrase: first downbeat at or after the music starts (energy envelope). `--shift N` moves it by
  N counts. Sections: phrase starts where per-phrase energy changes sharply; improve with a spectral
  novelty curve if the simple measure proves unreliable.
- Overrides are saved per track; raw tracker output is cached so corrections are instant.
- `beats.json`: `{tempo, beats:[t…], downbeats:[t…], phrases:[t…], sections:[t…]}` where `beats` holds
  one time per count and `tempo` is counts per minute.
- `tango check <id>` writes the music with a low click on every count and a high click on every phrase
  start (replace the high click with a spoken "one" once the voice stage exists).
- **[changed] Free spans.** Some recordings have passages that leave the steady count (rubato written
  into the arrangement). They are marked, not forced onto a grid: `beats.json` gains
  `free: [[start, resume), …]`, in seconds. A span is found where the fitted grid leaves the tracker's
  own beats for 3 or more counts, or is marked by hand (`tango beats <id> --free START-END`,
  `--clear-free`), and is widened to whole phrases; `resume` is a phrase start. `tango check` is silent
  inside a span, with a falling tone at its start and a rising tone at the resume. Any free span makes
  the track's verdict `check`; more than 30% free makes it `avoid`. Drill behaviour: section 10.
- Encoded music for the app must have no timing offset against `beats.json`. Use Opus (or measure and
  correct encoder delay); a test decodes the encoded file and cross-correlates it with the source (≤ 5 ms).

## 5. Choreography model

A step:

```yaml
- count: Q                      # Q = 1 count, S = 2 counts
  leader:   {foot: LF, action: side, dir: L, weight: transfer}
  follower: {foot: RF, action: side, dir: R, weight: transfer}
  # actions: fwd, back, side, close, cross, pivot, hold, brush, change
  cue: {short: "SIDE!", long: "Side left, take her with you"}
  figure: salida
```

For the feet view and the 3D couple each step also needs geometry. Add, per role:

```yaml
  place: {x: -0.35, y: 0.0}     # where the moving foot lands, metres, in the mover's own body frame
  turn: 0                       # degrees the mover's hips have rotated by the end of the step
  pivot: {foot: LF, degrees: 180}   # optional: pivot on the standing foot before stepping
  partner_side: inside | outside-right | outside-left
```

**[new, torso]** A step also says what the upper bodies do, because that is what leads and
follows it (section 7, "Torso cues"). Two optional blocks on the step, beside `cue`:

```yaml
  lead: {short: "Chest on her", long: "Your feet go outside; your chest keeps facing her"}   # leader
  feel: {short: "Face him, back", long: "He is beside you: keep your chest to him, step straight back"}   # follower
```

`short` is spoken (at most 3 words), `long` is one sentence for the screen and the Learn card.
Either may be empty. They carry `verified: false` with the step. A figure's `calls` gets
`tip: {leader: "...", follower: "..."}` (one short sentence per role, said between repetitions),
and `explain` gets `how_to_follow`. None of this changes footwork, counts or geometry.

Sensible defaults per action (stride length, side-step width, cross offset) come from a small table so
most steps need no explicit numbers. A validator checks that every figure is physically consistent:
the foot that moves is free, weight alternates unless `weight: none`, the two roles end the figure in a
valid relative position, and the declared exit foot matches.

A sequence is a list of figures/steps. Each sequence starts on a phrase boundary; if it ends mid-phrase,
pad with `hold`/`change` steps (cue "WAIT… WAIT…") until the next phrase.

`figures.yaml` holds, for each of the 24 figures in section 7: footwork for both roles, the geometry
above, an `explain` block, call scripts per level, and reference clips.
**Footwork accuracy matters more than anything else.** The owner's teacher uses a studio syllabus
(QQS counts, "TA basic", "TA close", "resolution") which may differ from standard YouTube Argentine tango.
For every figure: propose standard footwork, mark it `verified: false`, and include it in
`tango footwork-sheet` for the owner to confirm with the teacher.

### Parallel and cross system **[new, owner, 2026-12-07; built: P25, 54c2643]**

The owner: "there is parallel system and cross system. WE completely forgot. My classes are
parallel", and: "yet we just need to name them or incorporate this".

- **Parallel system:** the partners stand on opposite feet (he on his left, she on her right)
  and step together, as in a mirror. **Cross system:** they stand on the same foot (both on
  the right, or both on the left); it is entered when one of them changes weight or steps
  alone. The same figure can exist in either, with different feet for the leader.
- **The owner's classes are in parallel system, and so is this library.** Every figure and
  every drill starts and ends in parallel system. A figure learned in cross system is a
  different figure with its own id and name (for example a cruzada entered from cross system,
  where he collects his left foot, not his right); none is planned, because none was taught.
  Nothing here is to be "corrected" against a video danced in cross system.
- **`system` on a figure** (`choreo/figures.yaml`), one of:
  - `parallel` (the default): opposite feet after every step;
  - `cross`: same feet from its first step to its last (none today);
  - `parallel, she steps alone` written `parallel-solo`: starts and ends in parallel, and in
    between one of them stands, pivots or changes weight while the other steps, so the feet
    are for a while the same. Today: forward_ochos (his side step and change of weight under
    her four steps), molinete_left, molinete_right, cadencia_right_turn (he turns on the spot
    while she walks round him). These are not changes of system that anybody leads as such.
- **`tango choreo check`** works the system out from the feet after every step (weighted
  feet opposite or the same) and reports an error when: a figure's `system` does not match
  what its feet do; a figure does not start and end in parallel system unless it is `cross`;
  a drill puts a `cross` figure next to a parallel one without a figure between that changes
  the system. `tango footwork-sheet` prints the system under each figure's name.
- **In the app:** the figure's page (Glossary and L0) shows one line under the name:
  "Parallel system", or "Parallel system; she steps alone in the middle", or "Cross system".
  A drill's header shows "Parallel system" when all its figures are. Names and spoken calls do
  not change: "Cruzada" stays "Cruzada". The Glossary gets one entry, "Parallel and cross
  system", with the two definitions above and the sentence "These drills are in parallel
  system."
- **The system switch [owner decision, 2026-12-08; built].** The first screen has a "System"
  select and the Figures screen a Parallel / Cross toggle. The app always opens on Parallel.
  Choosing Cross shows "Cross system is not implemented yet. Every figure and drill here is
  in parallel system.", hides the figure list and keeps Start off: the switch says where
  cross system will be, and nothing can be played under it until cross-system figures exist
  (PLAN P26). It is not remembered between visits. (This replaces "No setting, no filter",
  which was the first wording of this section.)
- Not verified by a teacher: the definitions are standard usage; that the classes are
  parallel is the owner's own statement.

## 6. The owner's sequences (commit these as `choreo/drills.yaml`)

Abbreviations: LF/RF = left/right foot, o/p = outside partner, TA = tango (studio) close/basic, w/c = with
check, FLOD = facing line of dance, QQ diag = two quicks on the diagonal.

```yaml
warmup:
  - "2 walks, side step, in place, in place"   # repeat both directions
  - "Weight changes, start FLOD"

seq1_basics:            # counts written: S S S S S S | QQS
  - walks: [in, in, out, out, in, in]           # 6 × S
  - resolution                                  # QQS (TA basic)
  - "Bk, side, fwd cross (salida) → resolution"
  - "Bk, side, side, fwd ochos ×4 (4.5) → resolution (QQS)"

seq1b_floorcraft:       # LF lead: (1) baldosa box (2) repeating resolutions (3) walks
  - baldosa
  - resolution ×2
  - walks

seq2_cadencias:         # 12 34 56 78 | 12 34 56 78
  - "2 walks (S S) → 2 cadencias (QQS S? → written QQ S S, QQ S S)"   # VERIFY counts
  - "2 walks (S S) → 2 hesitations (QQS, QQS) → 1 resolution (QQS)"

seq3_salida_ochos:
  - "Side o/p (R), fwd close (salida) → fwd ochos → resolution"
  - "Rotate frame (L), lower knees → side brush ×4"
  - "Side, rotate frame (R) → travelling bk ochos ×4 → c/w RF → cruzada"

seq4_corner:
  - "Travelling bk ochos (corner)"
  - "Cadencia L turn"
  - "Cruzada → fwd ochos"
  - "Cadencia R turn"

seq5_molinete:
  - "Bk ochos → exit: RF goes to cross"
  - "Fwd ochos → molinete (R) → fwd ochos → TA close"
  - "…or: molinete (L) → TA close"

rules:   # teacher's start/end rules; enforce in the choreography validator
  fwd_ochos: "start going to the cross; end with TA close (LF free, left side)"
  bk_ochos:  "start QQ on the diagonal (LF); end with check, RF outside partner, to cross"
```

Where a line is ambiguous, keep the owner's wording in the cue's `long` text and flag the step
`verified: false`. The strings above are the source notes; the implementer expands each into explicit
steps in the model of section 5, keeping the original line as a comment.

## 7. Familiarity levels (per figure and per direction)

The app must not assume the owner remembers a figure. Each figure has its own level; cues, screen and
timing change with it.

| Level | Meaning | What the app does |
|---|---|---|
| **L0 "What is that?"** | No memory of the figure | Learn mode only, never thrown into a drill. Voice explains the figure in plain words (what it is, what she does, what I do, how I lead it, the common mistake). 3D couple and reference video at full speed, then half speed looped. Feet view steps one foot at a time, each step labelled ("her LF forward around you", "you pivot on RF"). Ends with 3 slow guided reps without music, then 3 with music at half speed. |
| **L0 → drill** | Just learned it | Isolated loop of that figure only, with music: figure ×8, resolution, repeat. Every step called. Not inside sequences until promoted to L1. |
| **L1 "Know it, forget details"** | Unsure of direction, starting foot or exit | Inside sequences. **[changed]** Every step called, each call early enough to act on (cue rules, section 10). The name is said with the first step's call, once the figure before has landed ("Salida: back"); where that does not fit, as "NEXT: SALIDA" inside the figure before; where neither fits, not at all. Never the bare name inside the figure before: it sounds like an order to do it now. Starts at half time (speed stages, below). Direction arrow and starting foot stay on screen for the whole figure. |
| **L2 "Know it"** | Intermediate | **[changed]** "NEXT: MOLINETE", starting 4 counts ahead. Nothing after. (Four counts ahead falls inside the figure before, so the bare name was heard as an order to do it now.) |
| **L3 "Own it"** | Automatic | The bare name, ending just before the figure, or nothing in Test mode. |

**[changed] L1 call vocabulary.** The drill must work with the phone in a pocket: the voice carries
everything, the screen is a bonus. A call says what to do, in the dancer's own terms, and is the same
word every time for the same thing.

- **Per role.** The app plays the calls of one role. The leader hears the figure's L1 script, or the
  step's short cue where the script does not fit. The follower's calls are generated from her own
  footwork; she never hears the leader's feet. Where the roles do different things the cue names
  the listener's own action (cruzada: leader "Right, close", follower "Left, cross").
- **[changed] One grammar.** Every step of every figure, for both roles, has exactly two forms:
  the long form "Foot, word" ("Left, in", "Right, back", "Left, close", "Right, change") and the
  short form, the word alone ("In"). The foot is the one that moves; for a change of weight, the
  one that takes the weight. The word is the step's short cue. No other shapes: no "Change,
  right", no "Close, she crosses", no "And back". The leader's script lines in `figures.yaml` are
  written this way; the validator should warn when a line is not "Left|Right, " + the step's short
  cue.
- **[changed] One spelling.** Call texts are spoken in sentence case ("In", "Left, in") for both
  roles, so the same word is the same clip whoever hears it; the screen shows the short word in
  capitals. Capitals in `cue.short` are for the screen and never reach the voice.
- **[changed] One word for one thing**, in every figure and for both roles:
  - "out": a forward or back step taken outside partner (walks, the salida's third step, the
    cruzada's first). In line is "in" for the leader's walks.
  - "close": a close that takes weight. "touch": a close without weight (the resolution's
    left-foot-free ending, hesitation).
    Never "close" for a weightless close: the dancer who takes weight has no foot for the next
    step. "hold" is kept for a count with no foot movement at all.
  - "rock": the leader's small forward step of a rock (cadencia, hesitation). **[changed]** The
    cadencia is that step, one change of weight and the same foot walking on, quick quick slow,
    then the same on the other foot (the owner, 2026-12-06: "only 2 cadenzias", "you keep
    going", "foot forward quick no weight change twice, then other foot"). In
    both, every transfer of weight after it is "change" (the owner, as a leader: "cadencia you don't
    step back, your foot stays forward"): a weight transfer onto a foot that does not move is a
    change, split feet or not, and is never called "back" or "forward". The owner chose the
    hesitation's three actions himself (forward, weight back, left foot drawn in with no
    weight, wait), so its return is "change" too.
  - "turn" (C2): a change of weight that turns the couple, the cadencia turn's steps after the
    rock. The foot comes round a few centimetres; it is still not a step.
  - "pivot" (C2): a turn on the spot with no step. The foot named is the one he turns on
    ("Left, pivot"), never the direction of the turn.
  - "hook" (C2): a foot placed behind the other before a turn on the spot: taking the weight
    in the cadencia turn to the right, without weight in the molinete.
  - "open" (C2): his step forward and out to the side after the molinete to the right, to
    give her room. (OUT stays a step outside partner.)
- **[changed] The follower's words** are generated by this rule, first match wins:
  1. no step, or action `hold`: "hold" (no foot, one form only);
  2. action `close` with `weight: none`: "touch";
  3. action `fwd` or `back` with `partner_side` outside: "out";
  4. otherwise the action word: forward, back, side, close, cross, change, brush, pivot.
  Long form "Foot, word" with her own foot for every word except "hold" and "pivot" (so "Right,
  out", "Left, change", "Right, touch"); short form the word. The rhythm preview and the screen
  use the same word.
- **Length.** The planner takes the first form that fits every occurrence of that step position in
  the drill, so the wording never changes from one repetition to the next. The voice is never
  sped up past its natural pace to make a call fit. **[changed]** A quick step (section 10,
  rule 3) is always called in the short form.
- **[changed] Names.** A figure's L2 name uses the words of its calls: the walks are "WALKS IN"
  and "WALKS OUT" (not "WALK INSIDE"), so the outline, the announcements and the calls agree.
- **Self-naming figures.** A figure whose steps all carry the same short word for the listening
  role (walks: IN, IN; OUT, OUT; a weight change) is not announced at L1: its calls are its name.
  The dancer hears "IN, IN, OUT, OUT, IN, IN", not a name followed by the same word.
- **Personas that cannot keep up.** A step whose call fits in no form stays silent rather than being
  hurried. A persona that would leave more than a third of the leader's steps silent at this tempo
  is left out of the timeline, with the reason in the build's `warnings`; the app offers only the
  personas listed. The build fails only when no persona fits. Every silent step is listed in
  `warnings` for both roles.

**[new, torso] Torso cues.** Foot names are not enough. A leader who hears only "Left, forward.
Right, side" learns a pattern of steps and never learns to lead it. A follower who hears her own
feet named learns to step on her own, ahead of the lead, which is the one thing a follower must
not do. In tango the follower responds to the leader's torso, not to step names; every step is
caused by what his chest does. So every step carries, next to its footwork, a torso cue per role:

- **`lead` (leader):** what his chest does that causes the step. One closed vocabulary, as for
  the foot words: "Chest forward" (an in-line forward step), "Chest back", "Chest left" /
  "Chest right" (a side step, the embrace moving as one block), "Chest on her" (any step outside
  partner: the feet change lane, the chest keeps facing her), "Axis left" / "Axis right" (a
  change of weight in place), "Upright, stop" (a close with weight), "Stay right" / "Stay left"
  (a touch: the axis stays where it is), "Half way" (a rock: the chest stops before it passes
  over the foot), "In front, stop" (the cruzada's close: the chest comes back square in front of
  her and stops). C2 adds "Chest turns left/right" for led pivots, and "Axis back, turning" /
  "Axis forward, turning" (the cadencia turn: the change of weight and the turn together),
  "Onto the hook" (his body settles onto the foot hooked behind, chest still facing her), "Give her room" (the step out after the molinete to the right) and "Whole body
  right" / "Whole body left" (a turn on the spot on both feet, chest and hips together). **[changed]** "Axis back" /
  "Axis forward" (a change of weight between split feet, the cadencia after its first step: the
  whole body goes over the back or the front foot and no foot moves).
- **`feel` (follower):** what she feels and how she answers, in that order, so the call teaches
  the cause with the step: "He comes, back", "He goes, forward", "With him, side", "Face him,
  back" (outside partner: her upper body stays toward him, her feet go straight back), "He
  shifts, shift", "He stops, close", "He stays, touch", "Half way, back" (a rock), "He goes,
  shift" / "He comes, shift" (**[changed]** the cadencia's changes of weight: no step), "Let it
  cross". C2 adds "He stays, wait" (he hooks a foot under a chest that does not move: she stays on her foot), "He turns, round" (a couple turn in which she steps round him: the cadencia half turn), "He turns, shift" (a change of weight that turns: the cadencia turn), "He turns, pivot" (a led pivot and the forward step out of it), "He turns, back" (a led pivot and the back step out of it) and "He stops, face"
  (the turn back to face him). A feel cue never names a figure and never orders a result she is supposed to be led
  into: not "cross now", not "do the cruzada". The cross is the test case: her left foot crosses
  in front because his chest has come back in front of her and stopped, and the foot cannot go
  straight back any more.
- **Pair or replace? Neither, in one run.** Measured with the five voices: "Left, out. Chest on
  her." takes 1.3 to 2.2 s and "Right, close. Chest in front, stop." 2.1 to 2.6 s. The room
  before a slow step is 1.49 s in half time and 0.56 s at normal speed (section 10, rule 1, at
  0.51 s per count). A paired call does not fit even in half time; a torso cue alone (2 to 3
  words, 0.7 to 1.2 s) fits in half time and never at normal speed. A foot word is the only
  thing that fits at normal speed. So the two are **layers**, and a half-time run speaks one of
  them:
  - *steps layer:* the foot grammar above, for both roles, as built. It comes first: nobody can
    attend to the chest while still searching for the foot.
  - *torso layer:* each step's `lead.short` (leader) or `feel.short` (follower) in place of the
    foot call. Where a step has none, or it fits in no voice, the step keeps its foot call
    (forms in order: torso cue, "Foot, word", word). Quick steps therefore keep their foot word.
    The tick and the panning (section 10, rules 8 and 9) still say when and which foot.
  A torso call is a step call in every other respect: same timing rules, same priorities, named
  form included ("Cruzada: chest on her"), one wording per step position for the whole drill.
- **Where the layers sit on the ladder.** L1 at half time, steps layer → L1 at half time, torso
  layer → L1 at normal speed (foot words; nothing else fits) → L2 → L3. A dancer does not reach
  normal speed without one Clean run danced from the chest (speed stages, below).
- **At normal speed and at L2** the torso is carried by the figure's **tip**, said between
  repetitions (section 10, rule 14): "Cruzada: wait for her weight." At L3 nothing.
- **The follower and names.** In a drill both dancers know the sequence, so "NEXT: CRUZADA" tells
  her nothing she can misuse that the outline has not already told her; the announcements stay
  the same for both roles. What changes for her is everything said *inside* the figure in the
  torso layer, the tips, and the explanations: they describe waiting for a cause.
- **Explanations.** `explain.how_to_follow` is the follower's counterpart of `how_to_lead`:
  what she feels on each step and how she answers. The follower's card shows and speaks it where
  the leader's has `how_to_lead` (order: `meaning`, `what`, own `*_does`, `how_to_lead` or
  `how_to_follow`, `common_mistakes`, `how_to_remember_direction`); WHAT? stays short and
  leaves both out. `follower_does` says only what her feet and body do.
- **The basic rule is taught once, first.** The walk's explanation carries it for both roles
  ("she responds to your chest, not to step names"); every other figure applies it.
- **Screen.** At L0 and L1 the drill screen shows the played role's torso `long` text under the
  giant foot word, in both layers. The Learn card's step list shows both lines per step.
- All torso texts are content, `verified: false`, and go to the teacher with the footwork sheet,
  which prints `lead` and `feel` under each step.

**[changed] Speed stages.** Speed belongs to the sequence, not to the figure, and it changes
separately from the amount of voice, so the dancer never loses the calls and doubles the speed in the
same run. The ladder for a figure is: L1 at half time → L1 at normal speed → L2 → L3.

- A sequence plays at half time while its stage is `slow`, at normal speed when it is `normal`.
- Start: `slow` if any figure in it is L0 or L1 when it is first played, otherwise `normal`.
- `slow` → `normal` after 2 Clean runs in a row at half time. **[changed]** Sloppy neither
  counts nor breaks the row, here as everywhere (section 7, rating): Clean, Sloppy, Clean
  moves up. Only a Lost run or a WHAT? press starts the count again.
- **[new, torso]** Within `slow`, the first of those two runs speaks the steps layer and the
  second the torso layer: after one Clean run at half time the next half-time run is a torso
  run; a Lost run or a WHAT? press in a torso run goes back to the steps layer; Sloppy keeps
  the layer. The outline says which it is ("Half time. By the chest."). A sequence with no torso
  cue for the played role has no torso run and needs its 2 Clean runs as before. Settings:
  half-time calls `auto` (this rule), `steps` or `chest`; a forced layer changes no stage.
- `normal` → `slow` after 2 Lost runs in a row at normal speed, after a WHAT? press, or when a
  figure in it drops to L0.
- Settings can force half or normal; a forced speed changes no stage.
- (This replaces "half time while any figure is L0 or L1": with that rule a figure could only reach
  L2 without ever having been danced at speed.)

Figure inventory (each gets `explain`, footwork for both roles, geometry, an L1 call script, an L2 name
call and a reference clip):

1. Walk inside (in) · 2. Walk outside partner (out) · 3. Weight change in place · 4. Side step
5. Baldosa box · 6. Resolution / TA basic (QQS) · 7. TA close (incl. "LF free, left side" ending)
8. Salida (bk–side–fwd) · 9. Side o/p R + fwd close · 10. Cruzada / cross
11. Forward ochos (incl. "start going to the cross" entry) · 12. Back ochos (incl. "QQ diagonal LF" entry)
13. Travelling back ochos (incl. the corner version) · 14. Exit: RF goes to cross · 15. Check, RF outside partner (to cross)
16. Cadencia in place · 17. Cadencia L turn · 18. Cadencia R turn · 19. Hesitation
20. Molinete R · 21. Molinete L · 22. Rotate frame L (lower knees) · 23. Rotate frame R · 24. Side brush

**[changed]** Items 6 and 7 are one figure: the owner, relaying the teacher's usage, answered "tango
close is resolution" (2026-12-05). The library keeps two ids because a figure has one fixed ending:
`resolution` (close with weight, L2 name "RESOLUTION") and `resolution_touch` (the "LF free" ending,
close without weight, L2 name "RESOLUTION, TOUCH"). Whether the teacher's close takes weight, and what
"left side" means, are still open questions for the teacher; the list above stays as the notes have it.

**[changed]** L1 scripts follow the one grammar above, one line per step: resolution = "Left,
forward" / "Right, side" / "Left, close"; hesitation = "Left, rock" / "Right, change" / "Left,
touch". (The earlier free-form examples, "Forward… side… close: quick, quick, slow", are
withdrawn: the rhythm is carried by the timing of the calls and the tick.) A step with no foot
movement (rotate frame: "lower", "hold") has the word alone. Write one for every figure; all
`verified: false`.

- The quiz, the levels, the isolated L0 loop, the WHAT? button and the Glossary work for all 24.
- Levels are stored per figure and per direction (molinete R and L are separate, as are cadencia L/R).
- First run: a quick quiz (show the name and the first sentence of `explain.what`, then "Remember it?
  No / Sort of / Yes / Asleep") sets levels. **[changed]** It asks only about figures used by the
  sequences that are built, asks once for figures that share an L2 name (the mirrored walks and
  weight changes) and applies the answer to each. "Asleep" gives L2 with one Clean run to go: nobody
  starts at L3 on their own word. Skipping the quiz leaves everything at L1.
- **[changed]** Rating after a run: Clean / Sloppy / Lost.
  - Clean counts for every figure in the drill. 3 Clean runs at a level → +1. A Clean run at half
    time counts towards the speed stage only: L1 → L2 needs Clean runs at normal speed.
  - Sloppy changes nothing (it neither counts nor resets).
  - Lost asks "Where?" with the drill's figures in dance order, plus "Not sure". The named figure
    drops one level and its Clean count is reset; the others keep theirs. "Not sure" changes no
    level but resets every Clean count in the drill. Either way the run counts as Lost for the speed
    stage. A WHAT? press during the run already names the figure: the run is Lost there and the
    question is not asked.
- An L0 figure is not drilled cold. Before a drill that contains one, the app offers its Learn card
  (spoken explanation, then the steps one at a time). Finishing the card makes the figure L1. If the
  dancer declines, the figure is called as L1 for that run and stays L0.
- **WHAT? button** (bottom of the screen, the largest key there, section 11 "The drill screen";
  also a headset double-press via the Media Session
  `nexttrack` action): lets the current phrase finish, pauses, drops that figure to L1 (L0 on a second
  press), speaks its short explanation (`what`, the listener's own `*_does`, and
  `how_to_remember_direction`), shows the 3D demo and clip, then **[changed]** restarts the current
  repetition from its count-in, at half time, with that figure at L1. (Restarting from the figure
  itself would start the couple mid-sequence on a foot and position nobody has told them.) The press
  refers to the figure being danced; within the first two counts of a figure it refers to the one
  before, because confusion is noticed late. In a rest or count-in it refers to the next figure.
  In the Android app the presses come from a native media session (section 11 "What the WebView
  does not give"), which calls the same handlers; in the browser preview the Media Session API stays.
- A drill mixes levels: more voice for weak figures, less for strong ones, within the same run.
- **[changed]** Explanations are spoken, not only shown: `explain` texts are rendered as voice clips
  (conversational prosody) by `tango voice render`, so WHAT?, Learn and the Glossary work eyes-free.
- `explain` block per figure: `meaning`, `what`, `leader_does`, `follower_does`, `how_to_lead`,
  `common_mistakes`, `how_to_remember_direction`. Teaching texts are `verified: false` like the footwork.
- **[changed] What the name means.** `explain.meaning` is one or two plain sentences: the
  translation of the name and why the figure is called that ("Salida: Spanish for exit or way out
  ..."). Where the origin is uncertain or the name is only this class's, the text says so. Mirrored
  figures carry the same text. Where it appears:
  - *Learn card (L0) and Glossary card:* the first line under the name, and the first thing the
    voice says after the name, before `what`. It is part of the card's Listen sequence, so it works
    eyes-free. Rendered with the other `explain` clips (conversational prosody).
  - *Quiz:* shown in small text under the name, with the first sentence of `what`. Not spoken.
  - *WHAT? during a drill:* not spoken and not shown. The short explanation stays short; the
    meaning does not help a dancer who is lost mid-sequence.
  - Never in calls, announcements or the outline.
  An empty `meaning` is skipped everywhere without a gap.
- Progress lives in the browser (localStorage or IndexedDB) with JSON export/import.

## 8. Voice

### Personas

A persona = voice + script style + prosody (rate, pitch, compression, pauses), with its own line bank for
every cue type (count-in, step call, announce, L0/L1 explanations, praise, correction, between-rep
lines). Chosen per session or rotated per sequence. At least 30 lines each for corrections, praise and
between-rep lines.

- **Sergei — Eastern European drill master (male).** Hard, direct, short sentences, no praise unless
  earned, dry contempt. "Again." "No. Weight on left. Again." "You walk like you carry groceries.
  Collect." "Good. Do not smile, it was not that good."
- **Ilona — Eastern European ballet mistress (female).** Cold, precise, about posture and lines. "Axis.
  Where is your axis?" "Feet together. Together means *together*." "Better. Now with music, not against it."
- **Marco — Argentine milonguero (male).** Warm, raspy, about feeling and musicality, a little Spanish.
  "Tranquilo. Walk to the music, not to the count." "Abrazo first, feet later."
- **Ana — soft coach (female).** Calm, encouraging, explains well. Default for L0 explanations.
- **Sarge — US drill sergeant (male).** Loud, comedic aggression. "MOVE YOUR FEET, PRIVATE!"

Rule: whatever the persona, **step calls stay 1–2 words and identical in meaning**. Personality goes
into announcements, corrections and between-rep lines.

Cue types (**[changed]** timing, placement and what gives way to what are now defined by the cue
rules in section 10, which win wherever the bullets below differ):
- **Count-in** on the 4 counts leading into the phrase: "FIVE, SIX, SEVEN, EIGHT". **[changed]** Each
  word starts on its count and must fit inside one count, so count words are rendered fast (rate 1.5
  by default, a per-persona prosody parameter; a persona whose count words still do not fit is left
  out, as in section 7). When the first step has a call at the figure's level, that call replaces
  "EIGHT"; at levels with no step call "EIGHT" is spoken.
- **Step call**, placed so the clip ends 0.1–0.2 s before its count (lead time tunable per persona).
- **Figure announce**: "NEXT: BACK OCHOS. FOUR OF THEM." **[changed]** Timing per level: L1 "NEXT:
  name" starts 8 counts before the figure's first step; L2 name starts 4 counts before; L3 name ends
  just before the first step, with the step-call lead. Consecutive repetitions of one figure are
  announced once, before the first. Step calls and count-in words have priority: an announcement that
  would overlap one is moved to the nearest earlier gap it fits in, and dropped if there is none (the
  name is still on screen).
- **Between-rep lines**, random without repeats in a session, all technique-relevant (about 40):
  "AGAIN. SLOWER IN YOUR HEAD, ON THE BEAT IN YOUR FEET.", "ARE YOU WALKING OR SHOPPING? COLLECT YOUR
  FEET!", "AXIS! STOP LEANING ON HER!".

Line banks are written by the implementing agent itself (no API), reviewed by the owner, and committed
in `choreo/personas.yaml`.

### TTS (local, CPU)

- Base voices: **Kokoro-82M** via `kokoro-onnx`. Fallback: Piper. (**[changed]** the original fallback,
  macOS `say`, does not exist on the development machine.)
- Accented personas: local voice cloning from a 10–20 s reference clip per persona, supplied by the owner
  and kept in `local/`. Evaluate **XTTS-v2** (non-commercial model licence: acceptable for personal use;
  weights are downloaded, never redistributed) and **Chatterbox** (reported MIT, with emotion control;
  confirm licence and project status before depending on it). F5-TTS only if its weight licence is
  confirmed. If cloning sounds bad, fall back to Kokoro plus script style.
- Prosody per cue type, parameters in `personas.yaml`: step calls shouted (fast, heavy compression,
  slight overdrive, +3 dB); explanations conversational; corrections persona-specific.
- **Trim leading and trailing silence from every clip** and store its exact duration. Call timing is
  computed from the trimmed length.
- Cache by hash(text + voice + prosody). Output: `out/voice/<persona>/<hash>.opus` plus `clips.json`
  mapping clip id → file and duration.

## 9. 3D animated couple **[new]**

The owner wants to see how the figure is done, at rendered-character quality, not dots or stick figures.

### Approach

Two rigged human characters are animated **procedurally from the same step data that drives the voice**
(section 5), authored and baked in Blender, exported as glTF, and played in the app with three.js, driven
by the audio clock. One source of truth means the picture, the call and the count can never disagree,
and correcting a figure's footwork after the teacher's review automatically corrects the animation.

Rejected alternatives: hand-keyframed animation (needs an animator for 24 figures × 2 roles and goes
stale when footwork is corrected); pre-rendered video only (fixed tempo and camera, cannot follow the
track's beat grid exactly); motion capture from the YouTube clips (two dancers in close embrace occlude
each other; results are noisy, and the clips show standard footwork, not the studio's).

### Characters and look

- Characters built with **MPFB2 (MakeHuman for Blender)**, whose output is CC0 and so can live in a
  public repo. Do not commit Mixamo or other assets that forbid redistribution. Verify the licence of
  every asset, including clothes and shoes, and record it in `app/assets/LICENSES.md`.
- Leader and follower clearly distinguishable by colour and silhouette; dance shoes modelled properly
  (follower's heel), since feet are the point. Plain practice clothes.
- Scene: wooden studio floor, soft image-based lighting, soft shadows, ACES tone mapping, anti-aliasing.
  Line of dance marked subtly on the floor.
- Budget for a mid-range Android phone at 60 fps (30 acceptable): about 50k triangles per character,
  2K textures, meshopt or Draco geometry compression, KTX2 textures.

### Motion solver (`src/tango_sergeant/anim/`, runs inside Blender headless)

Input: an expanded figure or drill (steps with counts, feet, places, pivots, partner side).
Output: baked animation for both characters, one unit of animation time per count.

- **Feet:** the moving foot leaves, passes the standing ankle (collect), and lands exactly on its count.
  Contact style follows the action (forward, back, side, cross, close, brush). Pivots rotate about the
  ball of the standing foot. Feet never slide while weighted.
- **Weight and hips:** the pelvis travels from over the old standing foot to over the new one, arriving
  on the count; knees stay slightly flexed; height dips and recovers per action (lowered for "lower knees").
- **Torso:** chests face each other; on pivots and ochos the chest leads and the hips follow
  (dissociation), with the amount as a per-figure parameter.
- **Embrace:** arms are IK-constrained to contact points on the partner (leader's right hand on her back,
  her left arm on his shoulder, joined hands on the open side) so the frame holds as bodies move. Heads
  look over the partner's shoulder.
- **Timing curves:** eased, not linear. A slow spends its two counts travelling and settling; a quick is
  direct.
- **Continuity:** drills are baked whole, so transitions between figures are solved, not blended. Each
  figure is also baked alone, looping, for Glossary and L0.
- Deterministic: same YAML in, same animation out. Unit tests run the solver's maths without Blender
  (foot placement, no sliding, weight alternation, arrival on the count); Blender is needed only to bake.

Export: `out/anim/<drill-or-figure>.glb` plus a small JSON listing each step's animation time, figure and
verified flag.

### Playback in the app

- three.js; animation time is set every frame from the audio clock: `time = count index + fraction
  through the current count`, using `beats.json`. The animation therefore follows real tempo changes in
  the recording. Visual time is delayed by the audio output latency so the eye and ear agree (matters
  with Bluetooth headphones).
- Camera presets, one tap to switch:
  - **Behind me**: from behind the chosen role, so my left is the character's left. Default.
  - **Couple**: three-quarter view of both dancers.
  - **Feet**: low close-up of the feet.
  - **Floor**: straight down, with footprints left on the floor for the current phrase. Weighted foot
    filled, free foot outlined, leader and follower in their colours. This replaces the original 2D SVG
    floor map; keep the same information in it.
- Role toggle: leader / follower / both. The non-selected partner becomes semi-transparent.
- **[changed 2026-12-13]** On the drill screen the cameras and the role are two small chips, not
  the bar of seven buttons (section 11, "The drill screen"). The cards keep the bar.
- Speed: half time in Learn mode; step-by-step scrubbing by tap.
- Unverified figures show the badge on the 3D view too.
- **[new, torso] Showing the lead.** The viewer must be able to see that the chest causes the
  step. Feet alone show a pattern; the lead is in the upper bodies. Four things, in order of
  value:
  1. **The lead moment in step-by-step.** Tapping through a figure stops twice per step: first
     at the lead moment (`lead_at` in `steps.json`, SOLVER 4.8: his upper body has begun to go,
     her foot has not reached), with the played role's torso text as the caption ("Chest back in
     front of her, and stop") and the partner's below it, smaller; then at the landing, with the
     footwork caption as now. This is the picture of "she responds to the chest".
  2. **Lead arrow.** On the floor under the leader's chest, in his colour: an arrow in the
     direction his body is about to travel, its length in proportion to the distance (a full
     stride 0.30 m, never under 0.10 m). It appears at the start of the step's lead window and is
     gone at the landing, so it is always ahead of the feet. A step that leads by stopping (a
     close, a touch, a hold, the cruzada's close) shows a short bar across his path instead of
     an arrow. A led chest turn (C2, `chest`) shows a curved arrow.
  3. **Chest bars.** A short bar on the floor under each dancer's chest, across the chest's
     facing, in the dancer's colour. Outside partner the viewer sees his feet in the outside lane
     and both bars still facing each other: "chest stays on her". In the cruzada the viewer sees
     his bar come back square in front of hers and stop before her foot crosses.
  4. **The bodies themselves** go a little before the feet (SOLVER 4.8, "intention"). It is
     small on a phone; items 1 to 3 are what make it readable.
  Items 2 and 3 are always on in the Floor view, and in the other views when "Show the lead" is
  on: on by default in Learn mode and for figures at L0 and L1, off above; a setting. They are
  drawn from the baked data (chest position and yaw per sample, lead window per step), never
  animated by hand, so they cannot disagree with the motion.

### Quality gate

Procedural motion will get feet, weight and frame right before it looks natural. Budget a polish loop:
`tango anim preview <figure>` renders a short mp4 from Blender (higher quality than the phone view); the
owner reviews each figure, and solver parameters are tuned until it reads as dancing. If phone
performance is inadequate, fall back to Blender-rendered video per figure at a set of tempos. A later,
optional spike may try pose estimation on reference clips to refine upper-body style; do not depend on it.

## 10. Runtime audio **[changed]**

The original pre-mixed the voice into `audio.mp3` with ffmpeg. That cannot support per-figure levels, the
WHAT? button, persona rotation or mid-session promotion, all of which change what the voice says.

- The app loads clean music, the clip bank and `timeline.json`, and schedules everything with the
  **Web Audio API**: music as one decoded buffer, each cue as a buffer source started at an exact
  context time, music ducked about 8 dB under each cue with gain automation (attack 20 ms, release 250 ms).
- The audio context clock is the single clock for audio, text, beat dots and 3D.
- `timeline.json` holds, per step: count index, time, figure, role footwork, on-screen text, and the cue
  variants for every level (clip id and required end time). The app picks the variant for the figure's
  current level. Announcements and between-rep lines are separate timeline events with a slot (latest
  end time, maximum duration).
- **[changed] Drill shape.** A drill is the sequence repeated. Each repetition starts on a phrase start
  with a count-in on the 4 counts before it. Between repetitions there is exactly one rest phrase: a
  between-rep line chosen to fit the first 4 counts (silence if none fits), then the next count-in. If
  the sequence ended with the other foot free, the dancer changes weight on the first slow of the rest
  phrase and the screen says so.
- **[changed] Free spans** (section 4). A repetition is placed only where the whole of it, count-in
  included, lies outside every free span, so nothing is ever interrupted and there is no restart rule.
  Inside a span there are no step calls and no count; the voice gives one persona line from the
  `free` category ("FREE. Walk to the music") and the screen shows a free state. Drilling resumes with
  the next repetition that fits, which is the first phrase after `resume` at the earliest because the
  count-in needs steady counts. Fewer repetitions than asked for is a warning; a sequence that fits
  nowhere on the track fails the build for that track.
- Half speed: place steps on every other count (music unchanged). Optional later: a pitch-preserving
  0.75× render with a scaled grid.
- **[changed] Cue rules.** These replace the timings in section 8 (calls ending 0.1–0.2 s before
  the count proved too late to act on).
  1. **Call ahead.** A step that comes at least 0.8 s after the one before it is called early: the
     call ends 0.5 s before the step, or 40 % of the time since the previous step if that is less,
     and never less than 0.35 s. **[changed]** It starts no sooner than 0.05 s after the
     previous landing of the played role (0.10 s for a named call, rule 4). The 0.10 s is not
     extended to plain calls: in half time "Right, back" after a rock has room for 0.05 s and a
     0.35 s lead, not for 0.10 s, and the dancer needs the lead more than 50 ms of quiet after
     the tick. A plain call cannot be mistaken for the step just landed; a name can.
  2. **No avoidable silence.** If no form of the call fits at that lead, the short form is tried
     with the lead cut to 0.35 s, then **[changed, to implement]** with the lead at 0.35 s and
     the call starting on the previous landing itself (the 0.05 s of rule 1 given up: the lead
     is worth more than the quiet after the tick, and a plain call cannot be taken for the
     step just landed), then on the count (rule 3). Only then is the step silent. The last
     resort is for plain calls only: a named call keeps its 0.10 s. (Measured, seq1b at normal
     speed: one voice's "Forward" is 0.615 s; after the baldosa's slow TOUCH the resolution's
     first step has 1.006 s, so 0.606 s at a 0.35 s lead after the 0.05 s, and 0.656 s
     without it. The step was silent for 9 ms.) A silent step's warning gives the need and
     the slot to the millisecond.
  3. **[changed] Quick steps.** A step less than 0.8 s after the one before it (a quick, or the
     slow that ends a run of quicks) is called in the gap between the two landings, so the words
     run one step ahead of the feet, in rhythm: "Rock" (ahead), "change", "change", then
     "Change" (ahead). Exactly:
     - the call ends 0.15 s before its step (QUICK_LEAD); **[changed]** when the step after
       it is a quick step too (less than 0.8 s later), it ends 0.22 s before its step
       (QUICK_LEAD_RUN), which leaves room for the next word;
     - **[changed]** it starts no earlier than 0.30 s before the previous step lands
       (QUICK_EARLIEST, was 0.15 s), and no sooner than 0.05 s after the previous call ends;
       if either would be broken it slides later, at most until it ends on its own landing
       (lead 0). 0.30 s is safe: the previous step was itself called at least 0.35 s before
       its landing, so the foot is already travelling and the new word can only mean the step
       after. (With 0.15 s, two words of 0.58 s could not follow steps 0.51 s apart: the
       follower's third cadencia step was never called, and the leader's "rock" started on the
       landing before it.)
     - **[changed]** a quick call is always the short form, even where the long form would
       fit. In a run of quicks the feet alternate and the pan carries the side (rule 9); the
       foot word would only delay the word that matters and take the room of the next call;
     - **[changed, to implement]** in a run of quick calls the relaxed rendering of a word is
       used only if the next quick call still fits before its own landing in some rendering;
       otherwise the fast rendering is used. The voice is hurried where the music forces it,
       and a word pushed onto its count is the music forcing it. (Measured, seq2 at normal
       speed, one persona whose "Change" is 0.71 s relaxed and 0.595 s fast: the relaxed one
       on step 2 of the cadencia ended 7.166, step 3's word could then not end before its
       landing at 7.770 and went on the count until 8.48, which left no room for step 4's
       call ahead (start 7.859): silent, 6 times. With the fast one on step 2 the three end
       at 7.053, 7.698 and 8.454 and nothing is silent.)
     - only if the short form does not fit does the word start on its count, as before: it
       then gives way to
       the next call, the step is listed in `warnings`, and it is not spoken at all when the
       next spoken call is the same word ("BACK" on a landing followed by "BACK" ahead made the
       dancer step back twice).
     A quick call ranks as a call ahead. What makes it usable is the start of the word, about
     half a second before the step, not its end. (This replaces "on the count" as the normal
     treatment of quicks: a word on the landing confirms but does not tell, and it lost every
     collision with the next call, which left the third step of each cadencia and hesitation
     uncalled.) **[changed 2026-12-06: seq2 alternates walks and cadencias, and a
     cadencia is quick, quick, slow]** Target, leader, seq2, normal speed: "In, In, Rock, change,
     In, In, In, Rock, change, In, In, In, Rock, change, touch, Rock, change, touch, Forward,
     side, close", no step silent; capitals for a call ahead and lower case for a quick call fall as
     the rules above decide. Target, follower, same build: each cadencia reads
     "back, Change, Back" (the first and last called ahead in whichever form fits, the second
     as a quick call), each hesitation "back, Change, Touch", the resolution
     "Back, Side, Close", no step silent. (The cadencia's words changed with the owner's
     correction of 2026-12-05; a "change" that follows a "change" must still be spoken: it is
     a new transfer, not a repeat of the call before it.) For both roles every quick call starts before the previous
     landing and ends at least 0.05 s before its own.
  4. **[changed] Announcements at L1.** A self-naming figure (section 7) has none. Consecutive
     repetitions of a figure are announced once, before the first. For any other figure the
     first of these that works is used:
     1. **Named call.** The name is said with the first step's call, as one clip rendered as
        one sentence: "Salida: right, back", or with the short form "Salida: back". It is a
        form of that step's call: it starts at least 0.10 s after the previous landing of the
        played role (for the first figure of a repetition: within the room the first step
        already has in the count-in) and ends at the normal lead of rule 1. Order of forms for
        that step: name + long, name + short, then the plain forms through rules 1 and 2. The
        named forms are tried at the normal lead only. A first step that is a quick step
        (rule 3) has no named form. Here the bare name is right: the figure before has landed,
        so the name can only mean the step being called.
     2. **"NEXT: NAME"** inside the figure before (after its first landing; inside the count-in
        for the first figure), where no named form fits. It may displace only a repeat call
        (rule 6) and must keep the gap of rule 11.
     3. Otherwise the figure is not announced. The bare name is never said inside the figure
        before.
     Target, leader, seq1, half time: "Left, in. Right, in. Left, out. Right, out. Left, in.
     Right, in. Resolution: forward. Right, side. Left, close. Salida: back. Left, side. Right,
     out. Cruzada: out. Right, close. Resolution: forward. Right, side. Left, close. Right,
     change." with silence around every landing (a persona quick enough gets "Resolution:
     left, forward").
     **L2:** "NEXT: NAME", starting 4 counts before the figure, never before the first landing
     of the figure before. **L3:** the bare name, ending just before the figure with the lead of
     rule 1.
  5. **Rhythm preview** ("RESOLUTION: forward, side, close.", the words being the role's short
     words): used in place of "NEXT: NAME" only when the build has a step of that figure that is
     said on the count or not at all (so never where every step is called, which rule 3 now
     makes the normal case), and only where it fits without displacing a call. It keeps the gap
     of rule 11.
  6. **Priorities** when clips collide, highest first: call ahead (a quick call and a named
     call are calls ahead) > rhythm preview > word on the count > announcement > a call that
     only repeats the one before it (IN after IN) > count-in word > persona line. **[changed,
     to implement]** A repeat is the same word as the call before it *in a self-naming figure*
     (section 7). The same word twice in any other figure is a call like any other: the
     cadencia's second and third "change" are new transfers of weight. The loser The loser
     slides later if it has a window, else is dropped. A call ahead is never dropped for a
     preview or an announcement unless it is a repeat.
  7. **Count-in words are filler.** They are spoken only where nothing else is, and never as a
     stray word: a count word is spoken only if the next one is spoken too; "EIGHT" alone is
     allowed when the first step has no call.
  8. **Step tick.** A short, quiet, low click on every step landing of the played role (and on the
     four count-in counts), under the voice and never ducking the music. It is what marks "now":
     the call says what, the tick says when. Essential in half time, where the music gives no hint
     which counts are steps. On by default at L0–L2, off at L3; a setting.
  9. **[changed] Left and right in the ears.** Every tick and every step call of the played
     role, in any form (long, short, quick, named, on the count), is panned towards the foot of
     that step: the foot that moves, for a change of weight the foot that takes it, for a touch
     the foot that touches. About 70 %, not hard left/right. A step with no foot ("hold",
     "WAIT") is centred, as are announcements, previews, count-in words and persona lines. A
     setting, on by default. Panning never decides which form is spoken: the long form still
     wins wherever it fits (quick calls apart, rule 3), because one earbud or a mono headset
     loses the side.
  10. **Outline.** Before the first count-in of a run the voice says the sequence once, by its L2
      names ("Walks in, out, in. Resolution. Salida. Cruzada. Resolution."), and the speed
      ("Half time."). Skipped when every figure is L3.
  11. **[changed] A breath after every announcement.** An announcement or preview (any level)
      ends at least 0.25 s before the next step call of the played role starts. If it cannot,
      it moves earlier within its window, else it is dropped. Between a call and an
      announcement after it the ordinary 0.05 s is enough ("NEXT" itself marks the break).
      Unbroken speech across a landing (call, "NEXT: …", call) could not be told apart into
      what to do now and what comes later.
  12. **[changed] The same in every repetition.** Whether a figure is announced, and in which
      form (named call, "NEXT: NAME", preview, none), is decided once per place in the sequence
      for the whole drill, like the wording of a call: a form is used only if it fits in every
      repetition. (A few milliseconds of tempo drift had "NEXT: CADENCIA" silent in the first
      repetition and spoken, over a walk's call, in the next two.)
  13. **[new, torso] Torso layer.** `timeline.json` carries, per step and role, a second list of
      call variants for the torso layer (section 7): the torso cue, then the foot forms. The app
      plays one list for the whole run. Rules 1 to 4, 6, 9 and 12 apply unchanged; a torso cue
      is never hurried and never said on the count: where it does not fit ahead, the foot form
      is used. The build lists in `warnings` every torso cue that fits in no voice in half time.
  14. **[new, torso] Tips.** In the rest phrase, the place of the between-rep line is taken
      every other rest by a figure's tip for the played role, rendered as one sentence with the
      name ("Cruzada: wait for her weight."), kind `line`. Figures are taken in turn, lowest
      level first, L1 and L2 only, skipping figures without a tip; a tip that does not fit the
      slot is skipped for the next. Tips are the only torso coaching at normal speed.
- **[changed] Rest.** One rest phrase between repetitions by default (in half time that is already
  16 counts of music); `tango build --rest N` gives more room to walk back and settle.
- **[changed] Pocket.** A run's audio is scheduled far enough ahead on the audio clock that it
  survives the screen dimming, and the app has a pocket lock (a blank screen that ignores touches
  until a long press). Headset: one press pauses or resumes at the start of the repetition, a
  double press is WHAT?. The voice confirms each in a word or two.
- Optional `tango export-mix` keeps the original ffmpeg sidechain mix for a fixed level set, for
  listening without the app.

## 11. App

Single page, dark, huge type, readable from 2 m with the phone on a chair (what that means in
sizes: "The drill screen" below). A real Android app with
every built track, clip and animation inside it ("The Android app" below): it works with no network
and no computer.

- **Top:** current command in giant letters, a count indicator (8 dots pulsing on the real counts), next
  step in smaller text.
- **Middle:** the 3D couple (section 9) with the camera presets.
- **[changed 2026-12-13]** The sizes and the order of these on the drill screen are in "The drill
  screen" below, which replaces the first layout.
- **Bottom:** reference video: YouTube iframe (IFrame API) cued to the figure's `start`/`end`, looping,
  muted, half speed in Learn mode; thumbnail-sized during Drill. Skip clips whose owners disable embedding.
- **WHAT?** button at the bottom, beside Pocket lock and Stop ("The drill screen").
- **Settings:** persona, role, level overrides per figure, speed, audio latency calibration.
- **Modes:**
  0. *Glossary*: every figure as a card (3D loop, clip, what the name means, explain text, level). "Drill this one" builds a
     mini-drill: that figure ×8 on a slow track.
  1. *Learn*: no music. Tap to step through; 3D and reference clip per step.
  2. *Drill*: music, voice and visuals.
  3. *Ghost*: music only, step name flashes on the count, no voice.
  4. *Test*: music only, nothing on screen until the end; then self-rate.
- **Feedback:** after each sequence: Clean / Sloppy / Lost, stored per sequence and track tempo. A
  sequence moves up to a faster track after 3 consecutive Clean runs and down after 2 Lost.
- **Phase 2:** record with the front camera (MediaRecorder) during a drill; play back beside the 3D
  couple on the same timeline, scrubbable by step. Optional later: MediaPipe Pose foot timing against
  the grid (ms early/late per step).

### The drill screen **[new: the owner's question, 2026-12-13]**

The owner sent a screenshot of a run on his phone (412 x 924 CSS px, upright) and asked whether
it is a good use of the screen. It is not, and a mock of the same state shows why (a static
page with today's style sheet, measured in Chrome at 412 x 924):

| On the screen | Share of the height | What is wrong |
|---|---|---|
| The count ("SIX") | 8% | fine |
| Nothing | 14% | rows kept for the footwork and chest lines, which a count-in does not have |
| "next: IN" | 3%, 21 px type | the one thing a dancer needs ahead of time; legible to 0.9 m, the spec says 2 m |
| The 3D couple | 38% | the camera and role buttons wrap to two rows over the feet |
| WHAT? | 13% | nobody presses it from 2 m; at arm's length it need not be a seventh of the screen |
| Pocket lock, Stop | below the fold | the screen scrolls during a run |

The eight dots do not repeat the number: during the steps the big word is the step, and the
dots are the only count. But they are lit for 0.15 s per count, so at a glance (and in a
screenshot) they are eight empty rings.

**Who looks, and from where.** Three ways of use, and the layout serves them in this order:

1. *On a chair, 2 m away, dancing.* A glance. Only the count, the step and the next step can be
   read; they are sized for it (table below). The couple is about 75 mm tall on the screen: the
   direction of travel, a cross or a pivot can be seen, a foot (under 4 mm) cannot.
2. *In the hand or propped at arm's length, between tries.* The couple is the thing looked at,
   so it gets all the height the words do not need. The footwork and chest lines are read here.
3. *In a pocket.* The pocket lock is on and nothing is seen. No layout question.

Legibility is reckoned from the capital height: comfortable at 1/200 of the distance, the limit
at 1/400. On Android 1 CSS px is 0.159 mm, and the capital of the system face is 0.71 of the
type size. These are a sign-maker's rule, not a measurement on the phone; the acceptance has
the owner read the screen from 2 m.

**Unit.** Every size is in **u**, 1% of the width of the words' column inside its 16 px side
margins: 3.8 px on a 412 px phone, 3.28 px on a 360 px one. The column is at most 640 px wide
(a tablet gets the same screen, larger, in the middle). Sizes come from the column, not from
the viewport, so the sideways layout below can use the same numbers.

**Upright, with the couple** (top to bottom; px at 412 x 924):

| Band | Height | In it |
|---|---|---|
| Top margin | 8 px, or the safe area if larger | |
| Dots | 5.5 u (21 px) | eight in one row, 3.5 u apart |
| Now | 42 u (160 px), fixed | the command, and under it the footwork line and the chest line; centred as a group |
| Next | 13.5 u (51 px) | the label "NEXT" at 3.4 u in grey, then the next step's cue at 12 u, weight 600, in the foreground colour |
| The couple | all that is left: 584 px, 63% | edge to edge, no side margins, no rounded corners |
| Keys | 64 px | Pocket lock, Stop, WHAT? in one row |
| Bottom margin | 12 px, or the safe area if larger | |

6 px between bands. The screen is exactly one screen high and never scrolls during a run.

The Now band has a fixed height so that the picture never changes size when a line appears.
What fills it:

| State | Command | Under it |
|---|---|---|
| A count ("SIX") | 30 u (114 px; capital 12.9 mm: comfortable to 2.6 m) | nothing; the number has the whole band |
| A step ("FORWARD") | 20 u (76 px; capital 8.6 mm: comfortable to 1.7 m, legible to 3.4 m), the same for every cue | the footwork line, 5.5 u, one line; then the chest line, 4.2 u italic grey, two lines at most |
| Any other word or announcement (REST, PAUSED, "NEXT: WALKS IN") | the largest of 30, 20, 15, 11 u at which it fits (below): REST 30, PAUSED 20 | nothing |

- **The command never breaks inside a word and never leaves the band.** Its size is the largest
  on the ladder 30, 20, 15, 11 u (a step: 20 u at most) at which the words, wrapped at spaces
  with `floor(100 / (0.66 x size))` letters to a line, need no more than the band's height (42 u;
  20 u for a step). "SEVEN" is 30, "FORWARD" 20, "NEXT: WALKS IN" 15 on two lines,
  "NEXT: TRAVELLING BACK OCHOS" 11 on three. The rule is a function of the text alone, so it
  is tested without a browser.
- The chest line's two rows are kept empty-or-full for the whole run when any figure in it is at
  L0 or L1, so the cue does not jump from step to step; in a run with no such figure they are
  not kept and the cue and the footwork line sit in the middle of the band.
- The next step at 12 u has a 5.2 mm capital: legible at 2 m, comfortable at 1 m. It is the
  smallest thing meant to be read from the chair. The footwork and chest lines are for the hand.
- **Dots.** The counts of the phrase already passed stay filled in the strong hairline colour;
  the current count's dot is filled in the foreground colour (the one of the phrase: red) from
  its beat until the next. Its turning bright is the flash "Screen timing" is set by. A free
  span keeps today's grey flash and fills nothing.

**On the picture**, in its top 40 px, nothing else over it:

- Left: the repetition line ("rep 1 / 2 · half time", 13 px), and under it "unverified
  footwork" in the colours of the picture's badge (which is then not shown a second time).
- Right: two chips, 32 px high with a 44 px touch area, 13 px type, each showing its present
  value. **Camera**: a tap goes to the next of Behind me, Couple, Feet, Floor. **Role**: a tap
  goes from the dancer's own role to Both to the partner and round. No bar, no menu, nothing
  over the feet. The camera chosen is remembered for the next run; the role chip starts each
  run at the role chosen on the first screen.
- The figure and sequence cards keep their bar of seven buttons: there the picture is the whole
  screen and choosing is what the reader is doing.

**Keys.** One row, 64 px high, 8 px apart, in the proportions 1 : 1 : 3: Pocket lock, Stop,
WHAT?. WHAT? is on the right, under the right thumb, 223 x 64 px (35 x 10 mm), still outlined
in red, its word at 7 u. Stop is not in a corner. While a WHAT? is waiting for the phrase to
end, its text ("Forward ochos: pausing after this phrase") is set at 14 px on up to three
lines. Why it may shrink from 13% to 7% of the screen: from the chair it is pressed on the
headset, and in a pocket the screen takes no touches; the key is for a phone within reach,
where 10 mm at the bottom edge is found without aiming.

**Upright, without the couple** ("Show the 3D couple during drills" off, or the picture cannot
start). The screen is a sign; the bands are spread evenly over the height:

| Band | Size |
|---|---|
| Dots | two rows of four, each dot 20 u (76 px), 4 u apart: a count that is seen from 2 m |
| Now | as above, 42 u |
| Next | "NEXT" at 4.5 u over the cue at 20 u, weight 700: as large as the step |
| Repetition line | 14 px, grey, "unverified footwork" at its right in red |
| Keys | the same row, 96 px high |

**On its side** (wider than tall and under 540 px high). Two columns: the words in the left
42%, the picture in the rest, full height, to the right edge. u is 0.42% of the screen's
width inside its margins, so on a 924 x 412 screen the words are the size they are upright.
The left column holds the dots, the Now band, Next and the keys from the top; the height left
over goes below the keys. Without the couple: the left column holds the dots in two rows, the
repetition line and the keys; the right column the Now band and Next at 20 u. (Without the
couple this is written but was not mocked.)

**Acceptance.** In Chrome at 412 x 924, in a run of seq1 at half time with a figure at L1:

1. The screen does not scroll; Pocket lock, Stop and WHAT? are wholly on it.
2. The picture is at least 60% of the height (584 px expected), and at least 55% at 360 x 740.
3. No gap between two neighbouring things on the screen is over 5% of the height (46 px),
   in a count-in, in a step and in an announcement. Without the couple: none over 10%.
4. Type sizes: a count 114 px, a cue 76 px, the next cue at least 45 px (76 px without the
   couple), within 1 px.
5. No command, cue or next cue in any built drill is wider than its box or broken inside a
   word, at 412 and at 360 px wide; no chest line is cut.
6. The picture's box has the same size and place in every state of the run: count-in, step,
   announcement, rest, a step with and without a chest line.
7. No key and no text lies over the lower 85% of the picture. One tap on the camera chip changes the
   camera; four taps return to the first; the next run starts with the camera last chosen.
8. WHAT? is at least 60 px high and 200 px wide and no more than 8% of the height.
9. At any moment of a counted phrase the number of filled dots is the count.
10. On its side at 924 x 412: nothing scrolls, the picture is the full height, the type sizes
    are within 2 px of the upright ones.
11. The owner, 2 m from the phone on a chair, reads the count, the step and the next step.
### The Android app **[changed: owner decision, 2026-12-05]**

**[changed 2026-12-07]** The APK no longer has the drills inside. It is the music-free app, and
the drills arrive as a drill pack downloaded into it ("Drill packs" below). Where this section
says the content is packed into the APK, read: the music-free content only. The wrapper, the
toolchain, the native module and the signing stand as written.

The owner wants an Android app, not a web page served from the computer. Decision: **an APK with
the drills inside.** The computer prepares content (tracks, count grids, voices, drills, 3D motion,
the model) and packs it into the APK. The phone needs no server, no network and no computer.
Adding music, drills or figures means building and installing a new APK. Serving over the tailnet
and "Add to home screen" are gone.

**Wrapper.** Capacitor: the files of `app/` and the content are bundled as local assets and shown
in the system WebView from a fixed local origin, so ES modules, `fetch`, Web Audio and
`localStorage` work as they do in the browser. `app/` stays plain web files with no build step.
What differs between the APK and a browser goes through one small module (`app/native.js`) that
uses the native side when present and the web API otherwise, so the app code does not branch
elsewhere. `mobile/` holds the Capacitor config, `package.json` with its lockfile and the
`android/` Gradle project, all committed; copied web assets and build outputs are gitignored.
If Capacitor cannot meet a requirement below, a hand-written WebView activity is an acceptable
substitute: the requirements stand, the wrapper is replaceable.

**Commands.**

- `tango apk setup` installs the toolchain portably into `local/tools/`, like `tango anim setup`:
  a JDK, Node, the Android SDK command-line tools, one platform and one build-tools version.
  Every downloaded archive is pinned by version and SHA-256; npm packages by the lockfile; the
  Gradle distribution by the wrapper's checksum. Nothing is installed system-wide and nothing
  goes on PATH. The Android SDK licence is shown and the owner accepts it once; the command does
  not accept it silently. It also creates the signing key (below). Exact versions are Opus's
  choice: the current stable Capacitor and what it requires.
- `tango apk` collects the content, builds, signs and writes `out/apk/tango-sergeant.apk`, then
  prints its size and what is in it (tracks, drills, personas, figures). `--install` runs
  `adb install -r` when a phone is attached by USB with debugging on. Without a cable the owner
  copies the file to the phone and opens it (Android asks once to allow installing from that
  source).
- `tango serve` stays, as the preview in a browser on the computer during development. It is not
  how the app reaches the phone.

**What goes in.** `app/`, `library.json`, `figures.json`, and for each chosen track its
`music.opus`, `beats.json` and built drills; every voice clip those drills and the figure cards
refer to; every `*.anim.json`; `couple.glb`. Laid out under the same relative paths `tango serve`
serves, so the app's fetches do not change. Default: every track in `choreo/tracks.yaml` that is
approved and has built drills, with every persona built for it. `--track`, `--drill` and
`--persona` (each repeatable) narrow it. Never packed: source WAVs, check renders, preview
videos, poses, TTS models, anything in `local/`. A file that `library.json` names and the pack
lacks fails the build; the app must never meet a missing file.

**Size.** Audio stays Opus (music and clips); the WebView decodes it like Chrome does. Already
compressed files (`.opus`, `.glb`) are stored uncompressed in the APK. Measured from today's
`out/`: about 2.2 MB per track, 25 MB of clips for the present personas and drills, 3.6 MB model,
under 4 MB of motion, 2.3 MB app: roughly 45 MB. With all 24 figures and seven tracks my guess is
100 to 150 MB. The command warns above 200 MB; there is no hard limit for a side-loaded APK.

**Identity, signing, updates.** One application id, fixed for good (`app.tangosergeant`; changing
it later makes a second app with empty progress). Signed with a local key that `tango apk setup`
generates once into `local/keys/` (gitignored, never committed). Not the Android debug key: that
one lives in the home directory and differs per machine. The version code is taken from the
build time so that every build installs over the previous one; the version name carries the date
and the commit. Settings shows the version and build date. Android backup is off
(`allowBackup="false"`); the backup of progress is the export.

**Not for distribution.** The APK contains commercial recordings downloaded for personal
practice. It goes on the owner's own phone (and the practice partner's, for "Two phones in
sync" below) and nowhere else: no Play Store, no other store, no upload, no
release attachment, no sharing of the file. `out/` is gitignored and CI does not build the APK.

**Progress.** Levels, ratings, speed stages, settings and the latency calibration live in the
app's own storage on the phone (`localStorage` of the WebView), as now. Installing a new APK over
the old one **must keep them**: this holds when the application id and the signing key are
unchanged, which is why both are fixed. They are lost on uninstall, on "Clear storage", and if
the key is lost (Android then refuses the update and the app must be uninstalled first). So:
`tango apk` reminds the owner to export when it sees the key is new; the owner keeps a copy of
`local/keys/`. Export and import stay. In the WebView a download link does nothing, so export
goes through the Android share sheet or "save to Downloads" as `tango-progress.json`; import
uses the system file picker. Progress for a figure or drill that the new APK no longer contains
is kept, not deleted.

**What the WebView does not give.** Each needs a plugin or a few lines of native code; Opus
picks. Required behaviour:

| Need | Required behaviour |
|---|---|
| Headset buttons | A native media session, active from the start of a run to its end. One press (play/pause) pauses, the next resumes at the start of the repetition; a double press (Android delivers it as "next") is WHAT?. Both call the handlers the app already has (section 10 "Pocket"). Works with wired and Bluetooth headsets, with the pocket lock on and with the screen off. |
| Screen awake | The screen does not time out while a run or a Learn card is active, pocket lock included (the pocket screen is black, not off). Released on stop, on the rating screen and on the home screen. A native keep-screen-on flag; the Wake Lock API is not relied on. |
| Audio with the screen off or the app in the background | The run plays on to its end: voice, music and ducking, on time. A foreground service of the media-playback kind with a notification (title of the drill, pause) while a run is active, so Android neither suspends the WebView nor kills the app. The service ends with the run. |
| Audio focus | Request focus when a run starts: other players stop. A phone call or any lasting loss pauses the run exactly as one headset press does; it never resumes by itself. A short "may duck" loss (a notification sound) changes nothing. Unplugging or disconnecting the headset pauses. Focus is given up when the run ends. |
| Back button | On Figures, a card, Settings or My levels: back to the previous screen. During a run: pause and ask "Stop the drill?" (Stop / Continue); never a silent exit. On the rating screen: nothing (a rating is asked for). In pocket lock: ignored. On the home screen: leaves the app without closing it. |
| Sound without a second tap | Web Audio starts from the tap that starts the run; nothing may ask for another gesture after a pause, a WHAT? or a return from the background. |
| Progress export | As under "Progress" above. |
| Reference videos | The YouTube clips are the only thing that needs the network (and the internet permission). With no network the card shows the 3D couple and no video, with no error. |

**The service worker.** Not needed in the APK: every file is local. `app/native.js` skips its
registration in the app, and `sw.js` and `manifest.webmanifest` are not packed. They stay in
`app/` for the browser preview only; no new work goes into them.

**Acceptance.** With the phone in flight mode and the computer off: install over the previous
build and the levels are still there; a full drill plays with the screen locked by the pocket
lock and again with the screen turned off; one press pauses and resumes, two presses give
WHAT?; a call arriving pauses the run; back never ends a run silently. The phone acceptance of
the earlier stages (section 14) is done in this app, not in Chrome.

### Two phones in sync **[new: owner's feature, 2026-12-05; revised 2026-12-13]**

**[revised 2026-12-13]** The owner asked again: "Can we build two phone synchronization ...
Ideas like nfc, time, bluetooth IDK how do we syncrhonize two phones to sub 100ms?", then: "May
be both can tap to the beat on their screen", and on which phones: "I think at this point
everyone has a decent android phone, we can say a disclaimer". This revision keeps the design
of 2026-12-05 (a QR code, a local Wi-Fi link, an NTP-style clock exchange, one timeline with
two voices) and changes four things: the target is argued from sources; the earphones' delay is
found by **tapping along**, with the two-earpiece slider kept as the fine tune; the content
check follows "Drill packs"; and every other way of syncing the owner named is answered
below. Nothing here is measured yet: the first build item is the measurement.

The leader and the follower each carry a phone and wear their own earphones. Both phones play
the same music on the same counts; each speaks its own dancer's calls. No server, no internet,
no computer, no account. Both phones run the Android app (the APK or the store build); a
browser cannot open the link, so the page does not offer pairing, and an iPhone partner is out
of scope for now.

**The target is what the two dancers hear.** Not when the phones schedule: the sound at the
leader's ears against the sound at the follower's.

- **Goal: within 20 ms. Accepted: within 30 ms. Over 50 ms the app says so.** 100 ms is a
  fifth of a count at 120 counts a minute and is plainly wrong: two people in an embrace would
  each be led onto a different beat.
- Why 20 to 30: musicians playing together over a delay start to have trouble at about 28 ms
  one way [S1], and two sounds stop being heard as one event at about 25 to 30 ms [S2]. A
  person's own taps to a steady beat scatter by a few tens of milliseconds [S3], so two dancers
  on one loudspeaker are already this far apart in their feet. Under 20 ms nothing is gained.
- The dancers do not hear each other's phone, so the two copies of the music cannot be heard
  against each other as an echo; what matters is the count they step on.

**The error budget, at the ears.** Design values; "spike" means item 1 measures it.

| Term | Left alone | After the design | How |
|---|---|---|---|
| Clock offset between the phones | 100 ms to 2 s on the wall clocks | 3 ms | NTP-style exchange on the local link, native timestamps (spike) |
| Each phone's link clock to its audio clock | unknown | 3 ms per phone | `getOutputTimestamp()` read over several seconds (spike: is it steady in the WebView) |
| Drift over a 4-minute run | up to 12 ms at 50 parts per million | 5 ms | re-measured every 10 s; a playback-rate trim if needed |
| Output delay, phone speaker or wire | 10 to 60 ms, differs per phone | with the term below | tap along |
| Output delay, Bluetooth earphones | 150 to 370 ms, differs per set [S5] | 10 ms tapped by one person on both phones; about 25 ms with each dancer on their own; 5 ms after the fine tune | tap along, then the fine tune by ear (spike) |
| A Bluetooth set's delay changing while it plays | not known | 10 ms | spike; the tap-along re-check when it is felt |
| Web Audio scheduling | 0 | 0 | every sound is started at a sample-exact time on the audio clock, as now |

Added as independent errors this is about 15 ms with the fine tune and about 30 ms with
tapping alone; added at their worst, 30 and 50. The earphones are the whole problem: every
other term is small once the link exists.

**What is known about each way of syncing** (the owner's list, and why one was chosen).

- **A shared "start at the next whole 10 seconds" on the system clock.** No. Android leaves
  its clock alone until a time source differs from it by a threshold shown as 2000 ms in the
  platform's own documentation, and before Android 12 preferred the carrier's time signal to
  NTP [S6]. Two phones can each be a second out, and no app can set the clock.
- **GPS time.** Accurate, but it needs a satellite fix, and a milonga is indoors. No.
- **NFC tap.** Phone-to-phone NFC (Android Beam) was deprecated in Android 10 and removed in
  14 [S7]. What is left is one phone emulating a card and the other reading it, native code on
  both sides, to carry an address and a key that a QR code carries with no code at all. It
  could only ever pair, not sync. No.
- **Bluetooth Low Energy.** Messages go out in connection intervals of 7.5 ms at best and
  usually tens of milliseconds, the radio is already carrying both sets of earphones, and one
  phone must act as a peripheral, which the Capacitor community plugin does not do (its README
  sends such users to other plugins) [S8]. Good enough for control, too coarse and too much
  code for the clock. No.
- **Through a server on the internet.** Would need internet at the milonga and a server this
  project does not have, and would send both phones' addresses to it. Round trips of 50 to
  200 ms with uneven jitter make the clock worse than on a local link. No.
- **WebRTC data channel.** Works in a browser, but needs signalling: with no server that is a
  QR code scanned in each direction, and local addresses hidden behind mDNS. Not for this
  build. It is the way in if a browser or an iPhone is ever to join.
- **An acoustic chirp** (one phone plays, the other listens). Two-way, with each phone hearing
  both chirps, it measures the two loudspeakers against each other to under a millisecond, and
  no clock exchange is needed. But the dancers wear earphones, and a microphone cannot hear an
  earpiece in an ear; recording in the WebView puts Android's audio into its call mode and
  moves a Bluetooth set off its music path [S9], changing the very delay being measured; and
  it needs the microphone permission. Not in the app. The microphone that is used is the
  computer's, for acceptance (`tango sync check`, below).
- **`AudioContext.outputLatency`.** Chrome and the WebView have it, as an estimate from the
  platform [S4]; Bluetooth sets are known to report much less delay than they have [S4]. Read
  and shown in the spike, never trusted for the earphones.
- **An NTP-style exchange on a local Wi-Fi link.** Chosen. Round trips of a few milliseconds,
  no internet, no server, and it carries the controls too.
- **Tapping along to the beat** (the owner's idea; how rhythm games set their audio offset).
  Chosen for the earphones: it measures the sound where it is heard, with any earphones, with
  no microphone and no permission, and can be repeated at any time. Its limits are below.

**Pairing: a QR code, then Wi-Fi.** "Dance together" on one phone (the host) shows a QR code;
the other (the joiner) scans it. No accounts, no names, no list of nearby phones. The code
carries the host's address and port and a one-time session key, and the link is a plain local
socket opened by the native side, every message authenticated with that key. Three ways to be
on one network, tried in this order:

1. **Both phones are already on the same Wi-Fi** (at home, at a studio). The code alone is
   enough.
2. **The host opens a local-only hotspot** for the session and the code carries its name and
   password. It has no internet behind it [S10]. The joiner's phone shows one system dialog to
   connect and keeps its own internet [S11]; this needs Android 10 or later on the joiner.
   Android asks the host for the "nearby devices" permission, or on Android 12 and earlier for
   "location" with Location switched on [S10]. The app reads no location and says so before
   the system asks.
3. **By hand, if the hotspot will not start:** the host turns on the phone's ordinary hotspot
   in Android's settings, the partner joins it as any Wi-Fi, and then scans the code. No
   permission and no code of ours; the pairing screen gives these three steps in words.

Under the code the same address and key are shown as text, to type when a camera will not
read. Scanning uses the phone's camera app through a link that opens the app, or a scanner in
the app; Opus picks what needs fewest permissions. **Ruled 2026-12-14: the link.** The code
holds a `tangosergeant://pair` link that the phone's camera app opens, and the app has no
scanner and no camera permission. The typed lines stay for a phone whose camera app does
not open links. Google's Nearby Connections stays the
transport of last resort if the spike shows that neither 2 nor 3 works on the owner's phones;
the rest of this section does not depend on the transport.

The pairing screen carries one line, always: "Works best on two recent Android phones. If you
feel out of step, tap along to re-sync."

**Same content.** The music is not in the app: each phone needs the same build from the same
drill pack ("Drill packs"). On connecting, the phones compare the app's content build id and,
per build, the pack's revision. The host's drill list shows what both phones have; a drill
only one has is greyed with "Your partner doesn't have this drill." A different app build
refuses pairing: "Update the app on both phones."

**Sending a drill to the partner** (the owner, 2026-12-13: "Yes, send it"). A drill the
joiner lacks, or has at another revision, shows **Send to partner (4.1 MB)** on the host.

- **What is sent:** that one build and nothing else: its drill file, the track's count grid,
  the track's audio and the voice clips the build uses, each named by its SHA-256, with the
  build's entry from the manifest. Files the joiner already has are not sent again. Never a
  whole pack, never the pack's address, never progress.
- **When:** between runs, on the host's tap, once per build; the host sees the pack notice
  and one **Send** button the first time in a session. Over the pair link, under the session
  key. Nothing is sent by itself, and nothing to a phone that is not paired.
- **How the joiner keeps it:** in the same store as a downloaded build, by the same rules:
  every hash checked, nothing half-received ever played, a transfer that stops resumes with
  the missing files. It is listed under Drill packs as "From your partner" with its size and
  a delete button, plays after the session with no link, and is not updated by itself: a
  newer revision arrives by being sent again. A phone cannot send on what it received.

**Roles.** The host keeps its role setting and the joiner gets the other; "Swap roles" on
either phone swaps both, between runs only. The host chooses drill, track and repetitions.

**What is shared and what is not.** A run's timeline (track, drill, speed, repetitions, rests,
free spans, the instant every count falls) is one thing, fixed before the run starts and the
same on both phones. Everything spoken is each phone's own: role, level per figure, layer
(steps or torso), persona, panning, tips, between-repetition lines. No audio and no progress
crosses the link, only control messages and clock measurements.

**Clock.** The shared clock is the host's (ruled 2026-12-14). On two phones the host is the
one that listens, so the listening phone's clock, as built, is the host's. If a later
transport lets the joiner listen, the shared clock stays the host's. The computer that
plays the other phone in `tango sync pair` is a test tool and may use either end.
The joiner measures the host's clock with an NTP-style exchange: 40 round trips at
pairing, timestamps taken natively at the socket on the monotonic clock, offset from the 8 with
the shortest round trip. Each phone relates that monotonic clock to its own audio clock
(`AudioContext.getOutputTimestamp()`, with `performance.now()` tied to the native clock by a
bracketed call), and all scheduling stays on the audio clock as now. Pairing fails with a plain
message if the shortest round trip is over 30 ms or the 8 best disagree by more than 5 ms.
The exchange repeats every 10 s during a run and gives the rate difference between the two
phones' audio clocks (tens of parts per million, my estimate: about 10 ms over a run if
ignored). If the spike finds more than 10 ms over four minutes, the joiner trims its playback
rate by at most 0.1 % (under 2 cents of pitch), music and calls together, never a jump inside
a repetition; if it finds less, nothing is corrected inside a run and every start, resume and
restart is anchored afresh.

**The earphones' delay: tap along.** Before the first paired run on an output (the phone's
speaker, a wire, each Bluetooth set is its own), each dancer taps along on their own phone:

- The phone plays a plain click, one every 600 ms, 20 of them, through the output the dancer
  will dance with. The dancer taps the screen on each click. Both dancers do it at the same
  time; it takes 12 seconds.
- The first four taps are dropped. Each of the rest is compared with the instant its click
  was scheduled, using the touch event's own time stamp, not the time the page handled it.
  The result is the median of those differences: that phone's delay from "scheduled" to
  "heard and tapped".
- The run is refused, with "Tap once more, on every click", when fewer than 12 taps land
  within 200 ms of a click or their spread (standard deviation) is over 60 ms.
- The phone then plays everything earlier by its own result, so both phones' sound arrives on
  the shared timeline. The result is kept on that phone per output and used until the output
  changes; it never leaves the phone except as one number to the partner for the readout.

What tapping can and cannot do:

- A person's taps scatter around their own mean by 20 to 30 ms at this speed [S3], so 16
  taps give that mean to about 6 ms (their median to about 8), and 8 taps to about 9.
- People tap early, by tens of milliseconds, and by a different amount each: trained
  musicians little, others more [S3] (from memory of the same literature: about 15 against
  about 50 ms). The earliness that both dancers share cancels, because only the difference
  between the phones matters. The part that differs between two people does not, and is my
  main doubt: I expect the pair to land within about 25 ms of each other, not within 10.
  (That a dancer's tapping earliness matches where they feel the beat in their feet, which
  would make this difference harmless, is a hope and not a known thing.)
- The touch screen adds 10 to 35 ms, 20 being typical of current Android phones [S12]. Two
  recent phones differ by less than the tapping does, so it is left in and no step measures
  it. This is what the disclaimer is for.
- So tapping takes a Bluetooth pair from 150 to 370 ms apart to about 25, which meets
  "accepted", in 12 seconds, with nothing to explain.

**The fine tune, by ear** (optional; offered as "Still out of step? Fine tune"). Both phones
play the same click on the shared clock; one dancer puts one earpiece of each phone in each
ear and moves a slider on the joiner until the two clicks become one. Two clicks fuse into
one below about 5 ms apart and are heard as two above about 10 [S13], so the slider ends
within a few milliseconds, and no one's tapping is in the result. It is stored on the joiner
on top of both tap results, for that pair of outputs. The slider starts from the tap results
and moves 60 ms either way.

**Tap along again, any time.** Between runs, and from the pause screen, "Tap along" asks both
dancers for 12 clicks. If the pair's new difference is within 30 ms of the stored one the
phones say "You are in step" and change nothing; if not, the new results replace the old and a
fine tune is dropped. This is the cure for a Bluetooth set whose delay has moved, and the
answer the disclaimer promises.

**Speed, levels and layers for two different people.**

- Speed is the pair's: half time if either dancer's speed stage for the drill is half time.
- Level, layer and persona are each dancer's own, on their own phone. They change what is
  spoken, not when the counts fall, so two levels can share a run.
- A dancer with an L0 figure in the drill gets its Learn card on their phone first; the other
  phone says and shows "Partner is learning" and waits.
- A run danced below a dancer's own speed stage changes that dancer's figure levels as usual
  and leaves their speed stage alone.

**Shared controls.** Start, pause, resume, WHAT? and stop on either phone (button or headset)
act on both. A message carries the action and the shared-clock instant it takes effect.

- Start: only when both phones have loaded and decoded their audio and reported ready, at an
  instant at least 3 s ahead.
- Pause: both stop together. Resume: both restart the repetition from its count-in, at an
  instant at least 2 s ahead.
- WHAT? belongs to the dancer who pressed. That phone drops the figure a level and speaks the
  explanation for its role; the other phone says "Partner asked. Wait." and changes no level.
  Then both restart the repetition at half time together.
- Stop on either phone ends the run on both.

**Ratings and progress.** One rating per dancer, on their own phone, changing only their own
levels and speed stage; "where?" is asked of each separately. Nothing is negotiated and no
progress is merged. The next run can start when both have rated ("Waiting for your partner").

**When something goes wrong in a run.**

- **The link drops.** Both phones keep playing: the run is already scheduled and the clocks
  drift only a few milliseconds over what is left. Each phone retries quietly and says "Link
  lost" in the next rest phrase, never inside a figure. While the link is down a pause or
  WHAT? acts on that phone alone, which then stays paused: resuming together needs the link;
  if it does not return the phone offers "Continue alone". When the link returns the clocks
  are measured again.
- **A phone goes to the background or its screen turns off.** Nothing changes: the run plays
  under the foreground service ("The Android app"), and the link and its clock exchange live
  on the native side, not in the page.
- **A call, or another loss of audio focus, on one phone** pauses that phone as now, and that
  pause is sent like any other: both stop.
- **The output changes** (an earpiece falls out, a set disconnects): that phone pauses, so
  both do. If the new output has no tap result, the phone asks for one before resuming.
- **Drift.** Each 10 s exchange gives the offset the phones expect at the ears. Over 20 ms:
  corrected by the rate trim, or at the next anchor if there is no trim. Over 50 ms at a
  rest: both phones say "Out of step. Pause and tap along." The phones cannot see a Bluetooth
  set's delay moving; that is found by the dancers, and by tapping along.
- An unpaired phone behaves exactly as the single-phone app.

**Privacy.** Nothing leaves the two phones, and nothing passes between them but control
messages, clock readings and a drill the host chose to send. No server, no account, no name: a session is a random key that
dies with it. The tap results and the fine tune stay on the phone that made them. The
microphone is not used. The hotspot is closed when the session ends. The one permission
Android attaches to the hotspot is named for location or nearby devices; the app says before
the system dialog that it reads no location, and way 3 above needs no permission at all. The
store build declares the same permissions and no others. Way 2's one system dialog on the
joiner is Android's request to join a named Wi-Fi from inside an app, and that request
needs `CHANGE_NETWORK_STATE` in the manifest: a normal permission, granted at install
with no dialog and no data behind it. It belongs to way 2 and is one of the SPEC's
permissions (ruled 2026-12-14). The camera is not: the app declares none.

**Not the target.** One shared loudspeaker, or two phones playing aloud in one room (the
remaining offset would be heard as an echo). Each dancer wears their own earphones.

**Measuring it.** Settings shows the link's round trip, offset and rate difference, and each
phone's tap result and spread. For acceptance, both phones play a click run, each at its own
pitch, and the computer records them through one microphone: the two loudspeakers side by
side, or one earpiece of each phone laid at the microphone. `tango sync check <recording>`
reports the offset between the two click trains: its mean, its spread and its drift over the
run.

**Acceptance.** In flight mode with Wi-Fi on, away from any network, on the owner's phone and
a second Android phone:

1. pairing by QR code in under a minute;
2. on the loudspeakers, the offset `tango sync check` reports stays within 5 ms of its own
   mean over a three-minute run, and its mean is the same within 5 ms in three runs;
3. with each dancer's own earphones and tapping alone, `tango sync check` at the earpieces
   reports within 30 ms; after the fine tune, within 10 ms;
4. two dancers step together on seq1, each hearing only their own calls;
5. pause and WHAT? from either headset act on both;
6. walking out of range and back stops neither phone, and both screens off changes nothing.

**Sources.** Read on 2026-12-13; what is marked "from memory" was not found again.

- [S1] Chafe and others (2010), as reported in Cheston (2024),
  https://cms.mus.cam.ac.uk/sites/default/files/cheston2024.pdf : trouble from 28 ms one way.
  Chafe's own pages say there is no sharp cliff: https://ccrma.stanford.edu/~cc/shtml/ensDelay.shtml
- [S2] Rofe and Reuben (2017), citing Haas, https://eprints.whiterose.ac.uk/126501/ :
  simultaneity up to 25 to 30 ms.
- [S3] Repp (2005), "Sensorimotor synchronization: a review of the tapping literature",
  https://doi.org/10.3758/BF03206433 ; Repp and Su (2013),
  https://link.springer.com/article/10.3758/s13423-012-0371-2 : taps come tens of
  milliseconds early; less so and less scattered in musicians. The figures 20 to 30 ms of
  scatter (about 4 % of the interval) and 15 against 50 ms of earliness are from memory of
  Repp (2005) and Aschersleben (2002).
- [S4] https://web.dev/articles/audio-output-latency ; the intent to ship,
  https://groups.google.com/a/chromium.org/g/blink-dev/c/dTQniJNVVMY : an estimate from the
  platform. That Bluetooth sets report less than they have: a developer's measurements,
  https://www.lesswrong.com/posts/ooXEzrX7Y9Go6D7st
- [S5] https://www.rtings.com/headphones/learn/research/latency (SBC 173 ms, aptX 166 ms, a
  wire 7 ms on one set; 241 and 266 ms on others); https://soundguys.com/android-bluetooth-latency-22732
  (four Android phones: SBC about 308 ms, AAC about 369 ms).
- [S6] https://source.android.com/docs/core/connect/time-source
- [S7] https://en.wikipedia.org/wiki/Android_Beam
- [S8] https://github.com/capacitor-community/bluetooth-le (README: "If you need the
  peripheral role, take a look at these plugins"). The 7.5 ms interval is from memory of the
  Bluetooth specification.
- [S9] https://chromium.googlesource.com/chromium/src/+/78d0de138346e6edfc8c33bdd22c45b3eec4f3d0
- [S10] https://developer.android.com/develop/connectivity/wifi/localonlyhotspot
- [S11] https://developer.android.com/develop/connectivity/wifi/wifi-bootstrap
- [S12] https://android-developers.googleblog.com/2021/03/an-update-on-androids-audio-latency.html
- [S13] Litovsky and others on the precedence effect, e.g.
  https://www.cmu.edu/dietrich/psychology/shinn/publications/pdfs/2001/2001jasa_litovsky.pdf :
  clicks fuse at 1 to 5 ms; the echo threshold for clicks is 2 to 10 ms.

### Pairing guides the user **[new: the owner, 2026-12-19]**

The owner, on a phone on mobile data with no Wi-Fi, tapped "Show a code" and got an empty
code screen with one status line. In their words: "this user friendly shit should 'just
work' it should guide".

**The rule.** Every pairing screen that is not a short wait says ONE thing in one or two
lines and has ONE primary button that does the next step. A status line alone is never
the whole screen. The app takes the step itself where it can (it does not show a code it
cannot make, it retries by itself when the user comes back from Android's settings), and
a wait that does not end turns into a screen with a button. This replaces what the user
sees in "Pairing: a QR code, then Wi-Fi" above; the networks, the code and the clock are
as written there.

**How it is built.** One DOM-free function, `pairGuide(situation)` in a module Node can
test, returns `{say, primary, secondary, wait}` for each state below; `pairui.js` draws
that and nothing else on the pairing screens. `primary` is a label and an action;
`secondary` is at most one quiet text link; `wait` is a progress line with its time
limit and the state it becomes. "Back" on every screen returns to the two first buttons
and closes the listener and the hotspot.

**The host** ("Show a code"):

| State | When | Says | Primary | Then |
|---|---|---|---|---|
| H1 code, shared Wi-Fi | the phone has a Wi-Fi address | "Your partner points their camera at this code." | "It doesn't connect" | H2 |
| H2 hotspot offer | no Wi-Fi address (straight from "Show a code", no code screen), or from H1 | "No Wi-Fi you both reach here. This phone can open its own, just for the two of you." and the one sentence about Android's permission | "Open hotspot" | H3 |
| H3 opening | after "Open hotspot" | wait: "Opening the hotspot…" (15 s) | none | H4, or H5, H6, H7 |
| H4 code, hotspot | the hotspot is up | "Your partner points their camera at this code. Their phone joins by itself." | "It doesn't connect" | H7 |
| H5 permission refused | Android refused the permission | "Android asks this permission for any hotspot. The app locates nothing." | "Allow" (asks again; if Android no longer asks, opens the app's settings page) | H3 on return |
| H6 location off | Android requires Location on | "Turn Location on for a moment. Android needs it to open a hotspot." | "Open Location settings" | H3 on return |
| H7 by hand | the hotspot cannot start on this phone, timed out, or H4 did not connect | "Open this phone's own hotspot, then come back." | "Open hotspot settings" | H1 by itself when an address appears |
| H8 cannot listen | the phone could not open its port | "Could not start. Close other copies of the app." | "Try again" | H1 or H2 |

- On H2 and H7 the app looks at `deviceNetwork()` every 2 seconds, and on every return to
  the app; when an address appears it shows the code without being asked.
- H7's code carries no network name (the app cannot read the phone's own hotspot name),
  so under the code it says: "Your partner joins this phone's hotspot in their Wi-Fi
  settings first." The three steps of today's `HOTSPOT_BY_HAND` stay as the secondary
  link "Show me how".
- The QR box and the typed lines exist only on H1, H4 and H7 with an address.

**The joiner** ("Join your partner"):

| State | When | Says | Primary | Then |
|---|---|---|---|---|
| J1 scan | first screen | "Point this phone's camera at your partner's code." | "Open the camera" | the code's link opens the app at J3 or J4 |
| J2 typed | secondary "Type it instead" | "Type the line under your partner's code." | "Join" | J3 or J4, or J7 |
| J3 joining the hotspot | the code names a network | wait: "Joining your partner's hotspot…" (20 s) | none | J4, or J5 |
| J4 reaching | on the network | wait: "Finding your partner…" (4 s an address) | none | connected, or J6, J8 |
| J5 hotspot not joined | Android did not join it | "Join the Wi-Fi NAME yourself. Password: PASSWORD." | "Open Wi-Fi settings" | J4 by itself on return |
| J6 no answer | no address answered | "Your partner's phone didn't answer: you are on different networks. Ask them to tap It doesn't connect, then scan again." | "Scan again" | J1 |
| J7 not a code | the text does not parse | "That is not a code from this app." | "Try again" | J1 or J2 |
| J8 apps differ | the link was refused for its version | "Your two apps are different versions. Update both, then pair again." | "Update the app" | the store page or the site |

**Both phones, once the link is up:**

| State | When | Says | Primary |
|---|---|---|---|
| C1 connected | the clock exchange is done | "Connected. You lead, your partner follows." (or the other way) | "Ready" (the lobby as it is) |
| C2 the partner lacks the drill | a drill is chosen that the other phone does not have, on the phone that has it | "Your partner doesn't have DRILL." | "Send it (SIZE)" |
| C3 receiving | on the other phone meanwhile | wait: "Getting DRILL from your partner…" with its progress | "Cancel" |
| C4 cannot be sent | the drill may not be sent, or the sending failed twice | "Pick a drill you both have." | "Show the drills we both have" |
| C5 link lost | no packet for the time "When something goes wrong in a run" sets | "Lost your partner." | "Reconnect" (dials the same code again; the host shows its code again) |

**Who leads, from the first screen** (the owner, 2026-12-19: it is unclear who leads and
who follows; today the roles show only in the lobby).

- The first pairing screen, above its two buttons, says this phone's role from its role
  setting: "You lead." or "You follow.", with the quiet link "Swap" beside it. "Swap"
  changes the role setting there and then, before any code is shown.
- The two buttons carry it: "Show a code" keeps this phone's role; under "Join your
  partner" one line says "You take the other role than your partner's phone."
- Every code screen (H1, H4, H7) says under the code: "You lead, your partner follows."
  (or the other way), with "Swap" beside it. Swapping there does not change the code.
- The joiner's waits (J3, J4) say nothing of roles, since the joiner's role is the
  host's to give; C1 says it on both phones in the same words, each from its own side,
  and "Swap roles" stays in the lobby as it is, working from either phone.
- One rule holds it together, as "Roles" above has it: the host keeps its setting, the
  joiner gets the other. If both phones are set to the same role, the joiner's screen
  at C1 says so once: "Your partner's phone leads, so this one follows for now."
- Acceptance, added: the role sentence is on the first pairing screen and on every code
  screen; "Swap" before the code changes what C1 says on both phones; `pairGuide`
  returns the role sentence for those states and the Node tests check both roles.

**What the wrapper must add** (`native.js` and the Android side): `openSettings(which)`
for `wifi`, `hotspot`, `location` and `app`, and `openCamera()`. Where a phone has no
page for the hotspot, `hotspot` opens the network settings and H7 says so in its "Show
me how". **Unverified:** that the hotspot's settings page can be opened directly on the
owner's and the partner's phones; item 1 of the acceptance finds out.

**In a browser** nothing changes: it pairs with the computer only, and its one screen
says so with "Join" as its button.

**Copy.** Sentences as in the tables, no technical words (no "address", "port", "SSID",
"LAN"); "hotspot" and "Wi-Fi" are the only network words. Errors from Android are not
shown raw: they pick a state.

**Acceptance.**

1. Node tests of `pairGuide`: every state above has a sentence and exactly one primary
   action (C3 and the waits have their limit and next state); no state returns only a
   status.
2. On the owner's phone on mobile data with Wi-Fi off: "Show a code" shows H2, never an
   empty code; "Open hotspot" then shows a code. Two taps from "Dance together" to a
   code, and the partner's phone connects from one scan.
3. With the permission refused once, and with Location off: H5 and H6 appear, their
   buttons open the right page, and coming back carries on without another tap.
4. Both phones on one Wi-Fi that isolates its clients: the joiner sees J6, the host's
   "It doesn't connect" leads to a hotspot code, and the second scan connects.
5. A drill only one phone has: C2 on that phone, C3 on the other, then the lobby.

### The public preview and the sequence card **[new: owner decision, 2026-12-07]**

The owner made the repository public and wants a page on GitHub Pages where he can look at the
sequences, give feedback on them, and show them to his teacher. Two things follow: a pack with
no music that may be published, and a way to see a whole sequence without a drill.

**What is published, and what never is.**

- Published: the files of `app/`, `figures.json`, every figure's and sequence's anim and steps
  files, `couple.glb`, the card voice clips (the explain texts spoken by the local TTS), and
  `app/assets/LICENSES.md`, which is linked from the page (the 3D assets are CC0 or CC BY, and
  CC BY needs the attribution to travel with them).
- Never published: tracks, any music, count grids of commercial recordings, drill timelines,
  drill builds, cloned voices or their reference clips, per-user progress, anything from
  `local/`. Commercial recordings are the reason: the owner has them for his own practice and
  has no right to distribute them.
- `tango pages` builds the pack from a list of what is allowed, not by leaving things out, and
  fails if the staged folder holds any audio file other than a card voice clip, any timeline or
  any track registry entry. That check has a test.
- The privacy check (section 13) runs over the staged folder before it is published.
- The pack's `library.json` carries `"preview": true`. The app reads that flag and nothing
  else to know it is the preview.
- The page makes no request to another site until the reader asks for one: no analytics, no
  fonts or scripts from a CDN, and a reference clip (a YouTube iframe) loads only when its
  thumbnail is tapped. The page carries `<meta name="robots" content="noindex">`: it is for the
  owner and his teacher, not for search.
- The cache is keyed by a build id written by `tango pages`, so a reader who comes back sees the
  new build, not yesterday's.
- **Nothing made from a recording is ever uploaded anywhere.** Since "Drill packs" (below) no
  APK contains any; the recordings travel only in the owner's private drill pack.
  **A store build for the teacher** (Play internal testing) is made from the same music-free
  pack as the page and from nothing else, passes the same check, and has a store listing with
  nothing personal in it. It is a separate build from the owner's own APK and says "preview" in
  its name.

**The preview's first screen.** Where the drill setup would be, when `preview` is true:

> **Preview: no music**
> Every figure and sequence, in 3D, step by step. Tap a sequence to watch it; tap any step to
> stop there.
> The drills, with music and a voice calling the steps, are in the full app and are not part
> of this preview.
> Most of the footwork here has not been checked by a teacher yet. Each figure says whether it
> has.

Under it two buttons, **Sequences** and **Figures**, and the link to the licences. Settings in
the preview show only role, "Show the lead" and the camera; persona, speed, level overrides
and latency calibration are hidden, because nothing uses them. Without the flag and with no
drills the existing text stays ("No drills found: run tango build"), because that is a build
that went wrong, not a preview.

**Where sequences live.** The Glossary gets two tabs, **Figures** and **Sequences**, in every
build, not only the preview. A sequence row shows its name, its length ("32 counts, 4 phrases"),
how many figures it has, and the "not checked by a teacher" badge unless the sequence and every
figure in it are verified.

**The sequence card.** It uses the sequence's own bake (`sequences.<id>.anim` and
`anim_steps` in `figures.json`), so the transitions between figures are the solved ones.

- **Viewer.** The same viewer as the figure card: the four cameras, the role toggle, the floor
  footprints, the lead marks under the "Show the lead" setting, half speed, and step-by-step
  with its two stops per step (the lead moment with the torso caption, then the landing). It
  plays on the figure card's clock, loops with the sequence's rest, and applies the loop
  transform so the couple keeps travelling.
- **Above the viewer, in large type:** the name of the figure being danced, and under it the
  current step as the chosen role's L1 line ("Left, rock") with its count (quick or slow).
  During the solver's own steps (the rest, a closing step) it says "rest" and names no figure.
- **Along the way.** Under the viewer a row of the sequence's figures in order, one chip per
  item, a repeated item shown once with "x2". The chip of the figure being danced is
  highlighted and the row scrolls to keep it in view. A chip whose figure is unverified has
  the badge's mark. Tapping a chip jumps to that figure's first step and pauses there.
  "Open figure" on the highlighted chip goes to its figure card, and back returns to the same
  step of the sequence.
- **The steps.** Below, the whole sequence as a list for the chosen role, one line per step as
  on the footwork sheet, grouped under figure names, the current line highlighted. Tapping a
  line jumps there and pauses.
- **From the notes.** A fold, closed by default: the owner's lines for this sequence, verbatim
  (`notes`), and under each item how it was read (the item's `note`), which is where the open
  questions for the teacher are written. This is the part the teacher is there to correct, so
  it is one tap away and never hidden behind a setting.
- **Sound.** None while the sequence plays: calls belong to a drill and need a timeline. The
  figure cards keep their Listen button.
- **"Drill this"** appears only when the build has a drill of the sequence; in the preview it
  is absent, not greyed.
- **Not checked by a teacher.** The badge sits on the card's title while any figure in the
  sequence is unverified, on each unverified chip, and in the 3D view as on the figure card.

**Feedback.** No link to a GitHub issue: the teacher would need an account, and what she writes
and her name would be public. Instead a **Copy a note** button on the sequence card and on the
figure card. It copies one line that says where the reader is, for example
"seq2, step 7 of 21: Cadencia (left foot), step 3, Left, in. Build 2026-12-07.", and the reader
pastes it into whatever she already uses to write to the owner and adds her remark. Nothing is
sent by the app. On a phone it uses the share sheet when there is one.

**Acceptance.** The owner opens the page on his phone with no computer running, picks seq2,
steps through it with the lead marks on, opens a figure from its chip and comes back to the
same step, and copies a note. The network log shows requests to the page's own origin only.
`tango pages` refuses a pack into which a track has been put.

### Drill packs: the music is downloaded into the app **[new: owner decision, 2026-12-07]**

The owner: "Lets keep our 'make your own music' thing. We might want to make these not packaged
but uploadable somehow, point it here is the package...", then: "Like downloadable in the app".
(The freely licensed tangos that were tried were not good enough to practise to.)

Decision: **one app for everyone, with no music in it.** The page, the APK and a store build
are the same music-free app (the pack of "The public preview" above). Everything made from a
recording reaches a device as a **drill pack** that the owner makes on his computer and the app
downloads and keeps. This replaces "an APK with the drills inside" in "The Android app": the
rest of that section (wrapper, toolchain, native module, signing) stands, and `tango apk` now
builds from the music-free pack only. With no recordings in it the APK itself may be handed to
someone; what is not for distribution is the drill pack.

**What a pack is.** The owner's builds and nothing the app already has:

- per build (one sequence on one track at its speeds): the drill file with its timeline, the
  track's count grid, the track's audio, and the drill voice clips it uses;
- a manifest: format version, a pack id made on the computer, a `"private": true` mark, and for
  each build its id, title, track, sequence, length, total size, and the list of its files with
  size and SHA-256.

Files are stored and addressed by their hash, so a track used by five builds and a voice clip
used by fifty are downloaded and kept once. Figures, sequences, animation, the model and the
card clips are not in a pack: they are the app. A pack records the content build id it was
made against, and the app refuses a build whose sequence is not in the app, or differs from
it, with "This drill was made for a different version of the app. Rebuild the pack."

**Where a pack comes from: both ways, one format.**

- **From the computer over the private network.** `tango serve --pack` offers the manifest and
  the files under `/pack/`. In the app: Settings, **Drill packs**, **Add from address**, and the
  owner types or pastes the address once (his own tailnet https address). The app remembers it
  on that device only. Without `--pack` the server offers no pack. The server sends the CORS
  headers the public page's origin needs. The address must be https, or localhost.
- **From a file.** `tango pack` writes `out/pack/<name>.tangopack` (a zip of the same manifest
  and files). **Add from file** opens the system file picker. This is the way when the two
  devices are not on the same network, and the fallback if a browser will not let a public page
  fetch from a private address (to be measured in the spike below).

**Granularity.** The manifest always describes the whole library; the owner chooses what to
download. After adding a source the app lists its builds with sizes, everything ticked;
**Download** takes the ticked ones. A file pack may be made for the whole library or for
chosen builds (`tango pack --drill seq2 --track <id>`); importing it takes all it holds.

**Storage.** One small storage interface in `app/native.js`, two back ends: the origin private
file system in a browser, the app's private data folder in the APK (not shared storage, and
excluded from device backup). The manifest and the list of builds on the device live beside
the files. Rules:

- A build is listed as ready only when every file of it is on the device and its hash has been
  checked. A download that stops half way resumes file by file; nothing half-downloaded is
  ever played.
- Before a download the app compares its size with the room the system reports and says so if
  it will not fit; it asks the browser for persistent storage once, and says plainly if the
  browser may clear the files when the device runs short.
- Audio is decoded from the stored file as it is today from the server; no build is held in
  memory when it is not playing.
- No size limit of the app's own. A build is a few megabytes; the screen shows the total used.

**The Drill packs screen** (Settings, and reached from the first screen):

- the source: the address or the file's name, when it was last checked, and **Check for
  updates** (address sources only);
- one row per build: title, track, size, and its state: on this device / not downloaded /
  update available / no longer in the pack;
- per row: download, update, delete; for the whole pack: **Download all**, **Delete all drills
  from this device**;
- the total used and the room left;
- the notice below, always.

**Updating.** A build's revision is the hash of its file list. On **Check for updates** the app
fetches the manifest: a build whose revision changed is marked "update available", and
updating downloads only the files it does not already have, then switches to the new revision
in one step. A build that has gone from the source is marked "no longer in the pack" and stays
playable until the owner deletes it. Files no build refers to are removed after an update or a
delete. Progress, ratings and levels are keyed by sequence and track, not by revision, so they
survive updates and deletes. Importing a file pack with the same pack id is an update of the
same pack; with a different id it replaces the list after asking.

**Offline.** Everything downloaded plays with no network and no computer; the app never needs
the source to play. If the source cannot be reached the screen says "Can't reach the computer.
The drills on this device still work." and shows what is on the device.

**The first screen** when no build is on the device is the preview's (above), with one more
line under the two buttons: "Have a drill pack? Add it in Settings." When builds are on the
device it is the drill setup as before, listing them.

**Private, and the app says so.** A pack holds commercial recordings. It is for the owner's own
devices and, one drill at a time, the phone of the partner he dances with (owner decision,
2026-12-13): never published, never sent to the teacher, never put on a public address.

- The Drill packs screen carries, always: "Drill packs contain music recordings. They are for
  your own devices and the partner you dance with. Don't share a pack or its address."
- Adding a source shows that text once more with a single **Add** button.
- The app downloads, and has one way to send: a single build to a paired phone, on the
  host's tap ("Two phones in sync", "Sending a drill to the partner"). It has no other way
  to send or share a pack or a build, and Copy a note never includes an address.
- `tango pages` and the store build refuse a staged folder that contains a manifest marked
  private or any file of one (the check of "The public preview"). `tango pack` writes only
  under `out/`. A pack address is never written into a committed file.
- Two phones in sync (below): each phone needs the same builds from the same pack; the
  same-content check compares the build's revision.

**Spike first.** On the owner's phone: the public page fetching the manifest and one track from
his tailnet address (CORS, and the browser's rules for a public page reaching a private
address); the same in the APK's WebView; a file pack opened from the picker in both; how much
room each reports, and whether the files survive a week. The result decides whether the address
route is offered on the public page or only in the APK and on the locally served app.

**Acceptance.** On the music-free app the owner adds his address, downloads two builds, turns
the computer off and drills both; rebuilds one on the computer, checks for updates and gets
only the changed files; deletes one and sees the room come back; imports a file pack on a
second device. A download interrupted half way resumes and never plays a partial build.
`tango pages` refuses a staged folder with a pack in it.

## 12. Tracks and reference clips

Tracks (resolve by search; the owner approves each; measure tempo and sort slow to fast):
- Carlos Di Sarli — "Bahía Blanca"; "A la gran muñeca"; "Organito de la tarde"
- Francisco Canaro — "Poema"
- Juan D'Arienzo — "El flete"; "Paciencia"; "La Cumparsita"
- No Pugliese for now (too much rubato to drill to).

Reference clips (resolve to video ids with `ytsearch5`, show candidates, the owner picks):
- Back ochos: "How to do Backward Ochos in Argentine Tango" — Miriam & Leonardo
- Front ochos: "How to Do the Forward Ocho" — Pablo & Anne (Tango Space); "How to Do the Front Ocho |
  Argentine Tango" — Howcast (Diego Blanco & Ana Padrón)
- Front + back, in place/travelling/circular: "Argentine Tango Vocabulary: Forward and back ochos" — Helen Wang
- Molinete: "Tango with Lori & Patrick #7 – Molinete, leader's technique"; "Basic Argentine Tango" —
  James & Joanna (molinete at 2:13)
- Basic 8 / baldosa: "Argentine Tango 8 Step Basic with Instructions" — Rusty Cline & Joanne Canalli
- Baldosa: "Tango 101S – La Baldosa" — Los Angeles Tango Academy
- Cruzada: "Cruzada from walk in Argentine Tango" — Game of Tango; "Perfecting your tango cross" — Tango Space
- Salida cruzada: Marcelo Solis (escuelatangoba) "How to dance Argentine Tango: salida cruzada"

Per figure store `{video_id, start, end, role_focus}`; the owner tunes start/end in an in-app editor
(set in/out buttons) that exports YAML to paste back into `figures.yaml`.

## 13. Quality bar

- `ruff` (lint and format) and `pytest` clean; CI on GitHub Actions runs both plus the privacy check.
  CI must not need PyTorch, Blender or network audio: heavy dependencies are optional extras, imported lazily.
- Tests that must exist:
  - grid: octave normalisation, phrase anchoring and shift, sections, on synthetic click tracks;
  - choreography: every drill in section 6 expands and validates; start/end rules enforced; padding to
    the phrase boundary;
  - compile: every cue ends before its count by the configured lead; a too-long clip leaves that
    persona out with a warning, and fails the build when no persona is left **[changed]**; no
    repetition or count-in overlaps a free span;
  - voice: cache keys stable; trimmed durations correct (TTS backend stubbed);
  - animation maths: feet land on their counts, no sliding, weight alternates.
- Privacy check (`scripts/check_private.py`, also the pre-commit hook): fails on home-directory paths,
  email addresses other than noreply/example, and any term in `local/denylist.txt`. The owner adds the
  instructor's and studio's names to that file.
- README covers install, the commands, the data layout and the personal-use note for downloaded audio.

## 14. Build order and acceptance

1. **Grid.** fetch, beats, check, corrections. *Accept:* `tango check` clicks land on the count and phrase
   starts sound right for the three Di Sarli tracks, confirmed by ear.
2. **Thin drill.** Figures for seq1 and seq2 (walks, resolution, salida, cadencia, hesitation), compile,
   one Kokoro voice, app with giant text, count dots and Web Audio cues on the phone. *Accept:* every step
   call ends before its count; text changes on the count (±50 ms against `beats.json`); screen stays awake.
3. **3D couple** for those figures: characters, solver, bake, playback with all four cameras, preview
   renders. *Accept:* feet land on the count (±50 ms); no foot sliding; the owner approves the look of
   each figure from the preview renders; 30 fps or better on the phone.
4. **Levels:** quiz, per-level cues, WHAT?, Learn, Glossary, footwork sheet.
5. **Remaining figures and sequences;** reference clips and the in/out editor. *Accept:* every sequence
   in section 6 builds without errors; unverified items are badged.
6. **Personas:** cloning evaluation, prosody, line banks.
7. **Ghost and Test modes, track progression,** then camera playback (phase 2).

## 15. Open items to verify, not assume

- Counts of the cadencia line in seq2 (marked VERIFY in the notes).
- All footwork, geometry, teaching texts and mnemonics (teacher review via the footwork sheet).
- Headset single and double press reaching the app through the native media session, with the
  sound coming from Web Audio; audio continuing with the screen off (section 11).
- Opus decoding and the 3D frame rate in the phone's WebView (the same engine as Chrome, but test it).
- Chatterbox and F5-TTS licences and status; cloned-voice quality on CPU.
- MPFB2 asset licences for every mesh, clothing item and texture used.
- Phone frame rate with two characters and shadows.

## 16. State of the working folder

An earlier session wrote a first-pass scaffold for stage 1 (`pyproject.toml`, `src/tango_sergeant/`
grid/beats/fetch/audio/cli, `tests/test_grid.py`, the privacy script, hook and CI file). Its 15 unit
tests (grid maths and check render, on synthetic data) pass and lint is clean. **Not yet exercised:**
the beat tracker (the analysis extra is not installed), any real download, the CLI end to end, the
privacy script and the hook. No git repository exists yet, and the README describes a data layout that
predates this revision (it treats sequences as private). Treat it as a draft to review, fix or replace.
