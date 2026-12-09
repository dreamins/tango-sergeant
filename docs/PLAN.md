# Work plan: packages and which model does each

Two models work on this project. **Fable** does design, dance-content reasoning and review. **Opus**
does implementation. `docs/SPEC.md` is the product spec; `docs/SOLVER.md` is the motion solver design.

## Model check (do this before any work)

1. Identify the package the request belongs to in the table below.
2. Compare its owner with the model you are running as (stated in your system prompt).
3. **If they differ, do no work on it.** Reply with one line: which package it is, which model owns it,
   and "switch with `/model <name>`, or tell me to proceed anyway". Proceed only if the owner says so.
4. If the request spans packages with different owners, do your own part and name the rest for handoff.
5. If the request fits no package, ask which one it belongs to before starting.

## Escalation (Opus → Fable)

Stop and ask the owner to switch to Fable when any of these happens:

- the spec or solver design is ambiguous, contradictory or wrong, and resolving it means a design decision;
- a solver test from `docs/SOLVER.md` section 8 still fails after two honest attempts at a fix;
- a figure cannot be made to look right by changing `choreo/motion.yaml` alone;
- footwork or geometry in `choreo/figures.yaml` looks wrong or fails validation (do not "fix" dance
  content yourself: report the figure, step and error).

Leave a short handoff note in `docs/HANDOFF.md`: what was tried, the failing case, the question.

## Handoff back (Fable → Opus)

Fable changes documents and YAML content only, commits them, and lists in `docs/HANDOFF.md` what Opus
should implement or re-run next. Fable does not write pipeline or app code.

## Packages

Status values: todo, draft (exists, unreviewed), done.

| ID | Package | Owner | Depends on | Output | Done when |
|---|---|---|---|---|---|
| D1 | Product spec | Fable | – | `docs/SPEC.md` | done |
| D2 | Solver design | Fable | D1 | `docs/SOLVER.md` | done |
| P0 | Repo foundation: review the draft scaffold, fix the README to match the spec, lockfile, CI, hook, first code commit; create the private GitHub repo (ask before pushing) | Opus | D1 | green CI | lint, tests and privacy check pass in CI |
| P1 | Count grid: analysis extra, real tracks, `check`, corrections, Opus-encoded music with offset test | Opus | P0 | `out/<id>/beats.json`, `check.wav` | owner confirms the three Di Sarli tracks by ear |
| P2 | Choreography schema, loader, validator (weight alternation, start/end rules, phrase padding), `footwork-sheet` | Opus | P0 | `src/…/choreo/` | schema tests pass on hand-written fixtures |
| C1 | Figure content, first set: walk in/out, weight change, side step, resolution, TA close, salida, cadencia in place, hesitation. Footwork for both roles, geometry, explain texts, call scripts per level. Expansion of `warmup`, `seq1`, `seq1b`, `seq2` | Fable | P2 (schema) | `choreo/figures.yaml`, `choreo/drills.yaml` | validator passes; everything `verified: false` |
| P3 | Compile: drill + grid → `timeline.json` with per-level cue variants and timing slots | Opus | P2, C1 | `compile.py` | every cue ends before its count; too-long clip fails the build |
| P4 | Voice: Kokoro backend, prosody chain, silence trimming, cache, `clips.json` | Opus | P0 | `voice/` | clips render on CPU; durations exact |
| P5 | App shell and runtime audio: PWA, Web Audio scheduling and ducking, giant text, count dots, wake lock, `serve` | Opus | P3, P4 | `app/` | SPEC stage 2 acceptance on the phone |
| P6 | Solver maths per `docs/SOLVER.md` sections 2–7, with all section 8 tests | Opus | P2, C1, D2 | `anim/solve.py` etc. | section 8 tests pass for the C1 figures |
| P7 | Characters, rig setup, bake, glTF export, preview render; asset licence file. Owner requirement: proper Blender preview renders (not viewport captures) with attractive, well-made characters dressed for tango: the follower pretty, with long hair, in a tango dress or skirt and heels; the leader in trousers, shirt or vest and leather-soled dance shoes | Opus | P6 | `anim/blender/`, `out/anim/*.glb` | preview mp4 renders for every C1 figure |
| P8 | 3D playback in the app: three.js scene, audio-clock sync, four cameras, role toggle, footprints | Opus | P5, P7 | `app/` | feet land on the count ±50 ms; 30 fps or better on the phone |
| R1 | Motion review: study preview renders and solver metrics, tune `choreo/motion.yaml`, revise `docs/SOLVER.md` where the design falls short | Fable | P7 | tuned parameters, design revisions | owner approves the look of each C1 figure |
| C2 | Figure content, remaining set: baldosa, side o/p + fwd close, cruzada, forward/back/travelling ochos, exits and checks, cadencia turns, molinete R/L, rotate frame, side brush. Expansion of `seq3`, `seq4`, `seq5` | Fable | C1, R1 | YAML content | validator and solver tests pass for all 24 figures |
| P9 | Levels: quiz, promotion/demotion, WHAT? button and headset press, Learn mode, Glossary, progress export | Opus | P5 | `app/` | SPEC section 7 behaviours work for all figures present |
| P10 | Reference clips: candidate search, embeddable filter, in-app in/out editor | Opus | P5 | `figures.yaml` clip entries | owner has picked a clip per figure |
| C3 | Persona line banks (30+ per category per persona, between-rep lines) | Opus | P4 | `choreo/personas.yaml` | owner has reviewed the lines |
| P11 | Voice cloning evaluation (XTTS-v2, Chatterbox), licences, per-persona prosody | Opus | P4, C3 | cloned voices or documented fallback | owner picks voices by ear |
| R2 | Motion review for the C2 figures (ochos, molinete, turns are the hard ones) | Fable | C2, P7 | tuned parameters | owner approves each figure |
| P12 | Ghost and Test modes, feedback, track progression | Opus | P9 | `app/` | SPEC section 11 behaviours work |
| P13 | Phase 2: camera recording and side-by-side playback | Opus | P12 | `app/` | recording plays back in sync with the 3D timeline |
| P15 | Milonga mode (later, not scheduled; the owner's idea): a crowded floor with other couples travelling the line of dance, tables around it with people talking and drinking wine; floor craft and collisions between couples matter. Needs a spec section first | Fable (spec), then Opus | P8, R2 | SPEC section, then `app/` | owner approves the spec |
| P14 | Name meanings: `explain.meaning` in the schema and loader, rendered with the explain clips, carried in the library; shown and spoken on the Learn and Glossary cards, shown in the quiz (SPEC section 7); printed on the footwork sheet. The texts are content (Fable, with C1 and C2) | Opus | P9, C1 | `src/…/choreo/`, `app/` | every figure's card shows and speaks its meaning; an empty one leaves no gap |
| P16 | Torso cues (SPEC section 7 "Torso cues", section 9 "Showing the lead", section 10 rules 13 and 14; SOLVER 4.8): `lead` and `feel` on a step, `calls.tip`, `explain.how_to_follow` in the schema, validator and footwork sheet; torso layer and tips in compile and the app; the steps/torso layer in the speed stage; lead window, intention and test 14 in the solver; lead arrow, chest bars and the two-stop step-by-step in the viewer | Opus | P9, P8, C1 | `src/…`, `app/` | a half-time torso run of seq1 plays for both roles with no step silent; the cruzada's close shows the bar before her foot crosses |
| C4 | Torso content: `lead`, `feel`, `tip` and `how_to_follow` for the 14 C1 figures, from the table in docs/HANDOFF.md, then for C2 as it is written | Fable | P16 (schema) | `choreo/figures.yaml` | validator passes; everything `verified: false`; the owner has heard a torso run |
| P17 | The Android app (SPEC section 11 "The Android app"; owner decision: an APK with the drills inside, no server): `tango apk setup` (JDK, Node, Android SDK tools into `local/tools/`, pinned checksums; local signing key into `local/keys/`), `tango apk [--install]` (collect app/ and the built content, Capacitor and Gradle, signed APK in `out/apk/`), `mobile/` wrapper project, `app/native.js` for what the WebView lacks (media session for the headset, screen awake, foreground playback, audio focus, back button, progress export), service worker not used in the APK; README and docs/SETUP.md rewritten for the APK (list in docs/HANDOFF.md) | Opus | P5, P8, P9 | `src/…/apk.py`, `mobile/`, `app/native.js`, `out/apk/*.apk` | the SPEC section 11 acceptance passes on the owner's phone in flight mode with the computer off; progress survives an install over the old build |
| P18 | Two phones in sync (SPEC section 11 "Two phones in sync"; the owner's feature): pairing by QR code over Wi-Fi with a local-only hotspot when there is no shared network, same-content check, NTP-style clock exchange with rate correction, the pair calibration for earphone latency, roles, the pair's speed with each dancer's own level and layer, shared pause / resume / WHAT? / stop, a rating per dancer, behaviour on a lost link, `tango sync check`. Starts with a spike on two real phones: link round trip and jitter, the hotspot join, clock offset stability | Opus | P17, P9 (P16 for the torso layer) | `mobile/`, `app/`, `src/…/sync.py` | the SPEC acceptance for two phones passes: within 10 ms on `tango sync check`, two dancers step together on seq1 |

| P19 | Chest calls in the ochos (later, not scheduled; the owner, 2026-12-06: "the chest rotations in ochos need to be announced at at least some level"). The leader's chest turn that leads each of her pivots is written on every ocho step as `lead` ("Chest turns right" / "Chest turns left") and is spoken only in the torso layer (P16). To decide in SPEC section 7 first: at which level and in which layer the chest direction is called in forward_ochos, back_ochos and travelling_back_ochos when the torso layer is off (a word in the L1 line, or the torso cue forced on for these steps), and how it fits the count; then build | Fable (spec), then Opus | P16, C2 | SPEC section 7 and 10, then `compile.py`, `app/` | a leader's run of the ochos speaks the chest direction before each of her pivots, at the level the owner chose |

| P20 | Her hair as a setting (later, not scheduled; the owner's wish, 2026-12-06): hair colour, blonde or brunette, as a runtime tint of the hair material in the app; loose or tidied hair as two hair meshes in couple.glb, with the app showing one; a setting in the app for both. The owner on the loose option: "may be not make it THAT long?", so loose means shoulder length or a bob, not long hair (several bobs and shoulder-length cuts are already installed: wavy bob, curled-under bob, inverted bob and more). Loose hair is checked before it ships against his right hand on her back and with the bake's head-and-hair-into-the-partner check | Opus | P7, P8 | `anim/blender/`, `app/` | the owner switches colour and style in the app; loose hair passes the bake's checks |

| P21 | The embrace gives in the ochos (later, not scheduled; the owner, 2026-12-06: "the embrace during ochos isn't static the hand kind moves from shoulder blade to almost elbow and back if needed"). Today the bake slides his right hand along her back toward her left side only when the hand is out of reach, up to `embrace.hand_slide` (0.15 m); it is not a led part of the ocho. To write in SOLVER "Embrace" first: how far the hand slides, with the far point near her left upper arm or elbow; when: out as her hips turn away in the pivot, back as they return; whether her left arm on his shoulder gives with it. Expected to help a known look problem too: his right forearm goes up to 5.4 cm into her in forward_ochos, because the hand stays on the shoulder blade while she turns | Fable (spec), then Opus | R2, P7 | `docs/SOLVER.md`, then `anim/blender/`, `choreo/motion.yaml` | the owner sees the hand travel and return in each ocho; the forearm stays out of her |

| P22 | The public preview and the sequence card (SPEC section 11, "The public preview and the sequence card"; owner decision, 2026-12-07): `tango pages` (the music-free pack built from an allow-list into `out/pages`, the check that refuses any track, music or timeline, the privacy check over the staged folder, a build id, publication to a `gh-pages` branch as one replaced commit); the `preview` flag in `library.json` and the preview's first screen; the Figures and Sequences tabs in the Glossary; the sequence card (viewer on the sequence's own bake, figure name and current step above it, the chips along the way, the step list, "From the notes", the unverified badges); the Copy a note button on both cards; no third-party request before a tap. A Play internal-testing build for the teacher, if the owner wants one, is made from the same pack | Opus (spec: Fable, written) | P8, P9, P16, C1 | `src/…/pages.py`, `app/` | the SPEC acceptance: the owner steps through seq2 on the page on his phone, opens a figure from its chip and returns, copies a note; requests go to the page's origin only; `tango pages` refuses a pack with a track in it |

| P23 | Drill packs (SPEC section 11, "Drill packs: the music is downloaded into the app"; owner decision, 2026-12-07): starts with the spike on the owner's phone (public page and APK WebView fetching from the tailnet address, the file picker, storage room and persistence). Then: the pack manifest and content-addressed files; `tango serve --pack` with CORS; `tango pack` writing a `.tangopack` file; the storage interface in `app/native.js` (origin private file system, the APK's private data folder); the Drill packs screen (add from address or file, per-build download, update, delete, room used, the privacy notice); verified and resumable downloads; updates by revision; the first-screen line; the refusal of private packs in `tango pages` and the store build; `tango apk` reduced to the music-free pack (P17's bundling of drills is dropped) | Opus (spec: Fable, written) | P17, P22, P5 | `src/…/pack.py`, `serve`, `app/`, `mobile/` | the SPEC acceptance: two builds downloaded, the computer off, both drilled; an update fetches only changed files; a delete frees the room; a file pack imports on a second device; an interrupted download never plays; `tango pages` refuses a pack |
| P24 | The embrace opens in a large pivot (from the realism audit and P21; not scheduled). With the arms giving (SOLVER 13 to 13.4) her left forearm is still 2 to 5 cm into him in forward_ochos while she is turned 120 degrees at a pelvis distance of 0.35 m: there is no place on him her arm can reach and clear. Dancers open the embrace for such a pivot and close it after. To write in SOLVER first: when the couple distance and the lean's `open` (4.5) give way, by how much, and how it returns; what it does to tests 5 and 5b; whether the forward ochos need it at all once the owner has said what the leader's feet do there. **Closed as tried, 2026-12-07 (SOLVER 14.1):** `open` is built and measured at 0.05 to 0.10; her arm's held depth goes from 4.2 to about 3.1 cm, never under 2, and his gets worse, so no content uses it and the acceptance is not met. Was specified in SOLVER section 14 (the `open` field, content-led; measure 0.05 to 0.10 before any content changes; his new feet did not cure it: her arm 2.40 counts over 2 cm) | Fable (spec), then Opus | P21 | `docs/SOLVER.md`, then `anim/`, `choreo/motion.yaml` | forward_ochos: neither forearm more than 2 cm into the partner for more than 0.25 counts; the walks unchanged |
| P25 | Parallel and cross system (SPEC section 5, "Parallel and cross system"; owner, 2026-12-07: "My classes are parallel", "we just need to name them or incorporate this"). The `system` field on figures (`parallel`, `cross`, `parallel-solo`), the check that works it out from the feet, the line on the figure page and the drill header, the Glossary entry, the footwork sheet. Fable sets the field on the four `parallel-solo` figures once it exists | Opus (code), Fable (content) | C2 | `choreo/`, `app/`, `choreo/figures.yaml` | `tango choreo check` fails on a figure whose feet do not match its `system`; the owner sees "Parallel system" on the cruzada's page |
| P26 | Both systems in the app (future; owner, 2026-12-07: "E.g. app should have parallel and cross. We can queue this for future"). Parallel stays the default, because it is what his classes teach. Needs first: cross-system figures as their own figures with their own ids (SPEC section 5), written from a source the owner or his teacher stands behind, not from a video summary; then SPEC text for how the app offers the two (a setting, a filter in the Glossary, drills per system). Nothing is to be built before that text | Fable (spec and content), then Opus | P25 | `docs/SPEC.md`, `choreo/`, `app/` | to be written with the spec |

## Order

`P0 → P1 → P2 → C1 → P3, P4 → P5 → P6 → P7 → P8 → R1 → C2 → P9, P10 → C3, P11 → R2 → P12 → P13`

P17 goes next (owner decision, 2026-12-05): the phone acceptance of P5, P8 and P9 is done in the APK, not in Chrome. P18 follows P17's acceptance on one phone and needs a second phone for its spike. P14 is small and can go in at any time after P9. P16 and C4 follow R1's solver items (the lean first); the schema part of P16 can go in at once, and C4 follows it. P4 can run alongside P2 and C1. P6 can start as soon as C1 is in. The owner's teacher review of the
footwork sheet can happen at any time after C1 and again after C2; corrections go back through Fable.

## Rules for every package

- Follow SPEC section 0: production quality, nothing personal committed, private repo, ask before pushing.
- One commit per coherent change; the pre-commit privacy check must pass (never bypass it).
- Update this file's status when a package is finished, and say in the final message what was verified
  and what was not.
- Acceptance that needs the owner's ears or eyes is not done until the owner says so.

## Status

| ID | Status |
|---|---|
| D1 | done |
| D2 | done |
| P0 | done: private GitHub repo, CI green (lint, 26 tests, privacy checks on files and commit metadata) |
| P1 | done: three Di Sarli tracks approved by ear; grid fit, verdicts, free spans, track registry, Opus encode with offset test |
| P2 | done: schema, loader, validator (weight physics, chaining, rules), expansion and phrase padding, `tango choreo check/show`, `tango footwork-sheet`; format in docs/CHOREO.md; owner notes in choreo/notes.yaml |
| P4 | done: Kokoro backend (int8 model, pinned checksums, downloaded on first use), shout/clean prosody chain, silence trimming, content-addressed Opus clip cache with clips.json, `tango voice say/render/sample/voices`; five personas with starter voices |
| P3 | done (built against the test fixture; real drills need C1 content): `tango build` renders clips per persona and writes out/<id>/drills/<seq>.json with count-ins, per-level calls and announcements, rest phrases, free spans respected, half time; personas that cannot keep up are left out with a warning; `tango preview` mixes a build to MP3 (music ducked under the voice, per persona and level) as the reference for P5 playback |
| P5 | built, awaiting acceptance on the phone: PWA in app/ (no build step), Web Audio scheduling on one context clock with 8 dB ducking, giant command, footwork for the chosen role, next step, 8 count dots, rest/free/count-in states, wake lock, screen-timing calibration, service worker (offline after first play), `tango serve` with out/library.json; app/plan.js is checked against the Python reference in tests |
| C3 | written, awaiting owner review: 30+ lines per persona for between-rep, correction and praise, plus free-span lines, in choreo/personas.yaml; lines are chosen by category and slide later within their slot |
| C1 | draft, awaiting review, commit and the teacher: 14 figures (the nine of the first set with their mirrored forms, plus cruzada and baldosa brought forward for seq1 and seq1b), `warmup`, `seq1`, `seq1b`, `seq2`; validator passes with 0 errors; everything `verified: false`; the ocho line of seq1 waits for C2; open questions listed in docs/HANDOFF.md |
| P9 | built, awaiting acceptance on the phone: first-run quiz (one question per figure name in the built drills), levels per figure ("My levels"), speed stages per sequence (half time until 2 Clean runs in a row; back after 2 Lost, WHAT? or an L0 figure), Learn card before a drill with an L0 figure, WHAT? button and headset next-track (pauses at the phrase end, drops the figure, speaks the short explanation, restarts the repetition from its count-in), Clean / Sloppy / Lost with "where?", Figures screen with cards and Listen, progress export/import; logic in app/session.js and app/progress.js with Node tests. Not yet: single-figure L0 loop builds, 3D demo and reference clip in WHAT? (P8, P10) |
| P6 | done: solver in `src/tango_sergeant/anim/` per SOLVER.md with the 2026-12-05 decisions; `tango anim solve` writes poses.json, steps.json and a floor-plan SVG, `tango anim check` runs every section 8 test and prints the tuning metrics; all 13 tests pass on every C1 figure (alone, with exits) and drill. Worst hip drop 0.039 m leader / 0.071 follower; pelvis 1.9 m/s, balls 3.6 m/s; follower corrections 0.000; loops 0.000. Body measurements are defaults until P7 measures the rig |
| P7 | built, awaiting the owner's look review: `tango anim setup` (portable Blender 4.2, MPFB2, CC0/CC-BY packs, pinned checksums), `tango anim characters` (both dancers, rig measured into rig_metrics.json), `tango anim render` (solve with the measured bodies, bake, EEVEE preview mp4 at 0.5 s per count; `--glb` for the app), `tango anim licences`. Previews rendered for all 14 C1 figures and seq1; the figure card plays the preview until P8. Open: embrace arms and hands (HANDOFF, for R1) |
| P8 | built, awaiting the phone test: `tango anim model` (couple.glb, 72k triangles, WebP, 3.6 MB), `<name>.anim.json` from every bake, three.js player on the figure card (looping, half time in Learn) and the drill screen (beat-grid sync, loop transform per repetition), four cameras, role toggle, floor footprints, unverified badge. Open: tap-to-step, phone fps (HANDOFF) |
| C2 | in progress: `forward_ochos` written and seq1 expanded in full (the solver needs `chest`, SOLVER "Forward ochos"); back and travelling ochos, molinete R/L, cadencia turns, the right turn with the hook, rotate frame, side brush and seq3 to seq5 wait for the owner's answers (questions in docs/HANDOFF.md) |
| all others | todo |
| P14 | built, awaiting acceptance on the phone: `explain.meaning` in the schema, exported and rendered as a voice clip first in the card order; Learn and Glossary cards show it under the name and Listen speaks it first; the quiz shows it under the name; WHAT? leaves it out; the footwork sheet prints it under the figure heading. Texts for all 14 figures in `choreo/figures.yaml` |
| P17 | in progress: pack, toolchain, wrapper, native plugin and docs done; first build waits for the owner's SDK licence acceptance, then the phone spike and acceptance |
| P18 | todo: designed in SPEC section 11; waits for P17 |
| P16 | todo: designed in SPEC and SOLVER, to-do list and the cue table in docs/HANDOFF.md |
| C4 | entered for the 14 C1 figures, awaiting the torso layer (P16) and the owner's ear: `lead` and `feel` (short and long) on every step, `calls.tip` for both roles, `how_to_follow` on every figure with the follower's side moved out of `follower_does`; validator 0 errors, no new warnings; everything `verified: false`. C2's figures follow as they are written |
| P19 | todo, not scheduled: needs its SPEC text first (Fable) |
| P20 | todo, not scheduled (Opus) |
| P21 | built through SOLVER 13.5 (f943ed1). Ruling of 2026-12-07 (SOLVER 13.6): `embrace.give_on` goes to true although his arm's time over 2 cm is worse in three figures (3 to 6 mm at a line his arm rests on; held depth unchanged; her arm better everywhere). The owner judges in the app. What is left is P24 |
| P22 | spec written (SPEC section 11); `tango pages` and the empty-library state in progress (Opus); the sequence card to build |
| P23 | in progress, ahead of P22 at the owner's request (Opus): the address route is built for the spike (`tango serve --pack`, `tango pack`, the manifest with per-build files and SHA-256, CORS for allowed pages, the origin-private-file-system store with verified and resumable downloads, the Drill packs section, drills playing with the computer off); to do: file packs, per-build delete and update, the APK storage back end, the content-build check, and the spike on the owner's phone. Changes P17: the APK is music-free and drills are downloaded, not bundled |
| P24 | todo, not scheduled: needs its SOLVER text first (Fable) |
| P25 | done, 2026-12-08 (code 54c2643, content 78d60ab). Accepted on the live site: the cruzada's page shows "Parallel system", molinete_left "Parallel system; she steps alone in the middle" |
| P26 | future, not scheduled. The switch itself is in the app since 2026-12-08 (owner decision; SPEC section 5): Cross says it is not implemented yet. What P26 still means: the cross-system figures and what the switch then shows |
