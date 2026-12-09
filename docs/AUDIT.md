# Realism audit: our couple against real dancers

2026-12-07. The owner's question: do the figures look like mannequins, or like people dancing?
This audit compares body mechanics, not choreography: knees, collection, free-leg travel, ankles
and heels, hips and dissociation, embrace and posture, step length, and when the weight arrives.

Every fix is tagged with who makes it:

- **motion value (Fable)**: a number in `choreo/motion.yaml` or a place in `choreo/figures.yaml`.
- **solver rule (Opus)**: specified in `docs/SOLVER.md` section 12; the rule ids below (A1 ...) are
  the ones used there.
- **rig/pose (Opus)**: the bake, the rig or a mesh.

## What was compared, and how far to trust it

Five lesson videos, called A to E here (the map from label to source is kept out of the
repository; the downloads stay in `out/ref/` and are never published):

| label | shows | used for |
|---|---|---|
| A | one dancer walking, close-ups of hips and feet | walk: hips, feet |
| B | a couple, back ochos, full figure and a feet close-up | walk into the ocho, back ochos |
| C | one follower, forward ocho, feet close-up | forward ochos: feet and knees |
| D | a couple, molinete to both sides | molinete, the leader's turn |
| E | a couple, rock step, full figure and feet close-up | cadencia, hesitation |

Ours: contact sheets of `walk_in` (fresh render) and thirteen stills rendered from the current
solver (`walk_in` side, feet and embrace; `back_ochos` side and feet; `forward_ochos` side and
feet; `molinete_left` side and feet; `cadencia_in_place` at counts 0 and 1; `cruzada`;
`side_step_left`; `resolution`). The other clips in `out/anim/` were older than the solver when
the audit was made and were not sheeted.

Limits, stated plainly:

- The comparison is of sampled frames (4 a second from the lessons, single counts from ours),
  not of motion watched at speed. Timing findings (ranks 3 and 7) rest on frame order and on the
  solver's own numbers, and need the owner's eye in the app.
- Figures without a still of their own are judged by family (see the table at the end).
- The lesson dancers are five couples' worth of one style each. Where they disagree with what
  the class teaches, the class wins: nothing here changes footwork.
- Numbers quoted for our couple come from `tango anim check` on 2026-12-07.

## Findings, ranked by how much realism each buys

### 1. Both legs look straight at the widest point of a step (revised: mostly the picture)

**First reading, from the 480 px sheet.** At a landing the two legs of each dancer looked like a
pair of compasses, and this was ranked first.

**Corrected the same day, from close stills** (`walk_in`, feet view, counts 1 and 3) and from the
solver's numbers. The leg under the body is bent: hip to ankle is 0.975 of the leg for him and
0.971 for her at the median, a knee bend of 26 to 28 degrees, and in the close view her knees are
plainly bent. The reaching leg is long at the landing, which is what real dancers do too (B, E).
What made the sheet read as straight legs:

- his trouser legs are wide tubes that hide the knee from every angle;
- the wide view is too small to show a 26 degree bend;
- her legs slope as a whole (finding 8, "her legs slope forward"), which reads as stiffness.

**Fix.**
- **solver rule (Opus), A1: built (c1897fb).** The weighted leg is capped at
  `hips.reach_support` 0.975. It caps the leader near landings, where he had reached 0.994, and
  costs nothing: every hip drop is unchanged to the millimetre, because the deepest point of a
  step is set by the reaching leg. (The 2 cm quoted here before was measured with both legs
  capped and does not apply.)
- **motion value (Fable):** none. `hips.stand` and `reach_support` stay; a deeper bend would be
  a crouch.
- **rig/pose (Opus):** a narrower trouser leg is now the whole of what is left of this finding.

### 2. The steps are too long for her, and she drops into each one

**Ours.** Her pelvis lowers 6.7 cm in every slow step of `walk_in` (his: 0). Across the figures
her drop is 4.8 to 8.9 cm. It reads as falling into the step and being lifted out of it, on every
count. It is the largest single thing that moves like a doll.

**Real dancers (A, B).** The head and hips travel level. The step is as long as the follower's
reach with a bent standing knee allows, and no longer; in B the couple's walking step is clearly
shorter than a pace.

**Fix. motion value (Fable).** Measured on `walk_in` with nothing else changed:

| `steps.stride` S / Q | her hip drop in `walk_in` | seq1 leader / follower |
|---|---|---|
| 0.55 / 0.40 (now) | 6.7 cm | 2.1 / 6.6 cm |
| 0.48 / 0.36 | 3.5 cm | 0.1 / 4.8 cm |
| 0.42 / 0.32 | 1.3 cm | 0.0 / 4.8 cm |

The 4.8 cm that remains comes from the side steps (`steps.side` 0.45), which need the same
treatment. Proposal: stride 0.45 / 0.34 and side 0.38, then re-place the follower's steps that
carry explicit places (the ochos, the cadencia turns, the molinetes). Corrections in the C1
content stayed at 0 to 1 mm in both trials. Not applied yet: it changes every clip, so it should
go in when a full re-bake is wanted, and the owner should see one walk before the rest follows.

### 3. The foot and the weight arrive together

**Ours.** The moving foot lands exactly on the count and the pelvis is half way across at that
instant, for both dancers, on every step (`weight.before` 0.40, `weight.after` 0.40). Leg and body
move as one piece.

**Real dancers (B, C, E).** The follower's leg goes first. In B her free leg is fully extended
behind her, toe on the floor, while her body is still over the standing foot; the weight follows.
In C the free foot is placed, then the hips come over it. The leader does the opposite of
reaching: his body and foot arrive together. This difference between the roles is much of what
makes a couple look led rather than synchronised.

**Fix. solver rule (Opus), A2:** on her back and side steps the foot arrives early and touches
without weight; the transfer keeps its timing. SOLVER 4.8 chose not to delay her weight, and A2
keeps that choice: it moves her foot earlier, not her weight later. Depends on finding 2 (an
early reach with today's stride would lower her further).

### 4. The heads meet nose to nose, and her arm is hung round his neck

**Ours** (`walk_in`, embrace view). The two faces point straight at each other a few centimetres
apart; his nose is in her fringe. Her left arm goes over his shoulder with the elbow at shoulder
height and the forearm round the back of his neck. His right hand is in the right place.

**Real dancers (B, D, E).** The heads pass each other: each dancer is a little to the other's
right, her head is beside his right cheek, and both look past the partner. Her left arm lies
along his upper arm and shoulder with the elbow below her own shoulder, the hand on his shoulder
blade or shoulder; in D (a more open embrace) it rests on his upper arm.

**Checked by Opus the same day.** The head yaw does reach the bake (+20 degrees for him, −25
for her, on the neck), and the bake's gaze notes put each dancer's eyes 66 to 78 degrees away
from the partner's: they are not looking at each other. "Nose to nose" was the embrace camera
looking along the line of the two heads, which are 8 to 10 cm apart. What is left is that
distance, and her arm.

**Tried the same day, and left as it is.** The picture of her arm comes from `embrace.her_left`
(hand `right` 0.08 and `below` 0.05 of his right shoulder, elbow `elbow_up` 0.07 and
`elbow_front` 0.07); the solver's `follower_left` and `elbow_pole` only measure the frame. Six
settings on `walk_in`, embrace views:

| `elbow_up` / `below` / other | her forearm into him | what the bake then did |
|---|---|---|
| 0.07 / 0.05 (now) | 3.6 cm | hand up 14 cm, elbow forward 2 cm |
| 0.03 / 0.08 | 5.4 cm | hand up 14 cm, elbow forward 9 cm |
| 0.03 / 0.07, `elbow_front` 0.12 | 4.6 cm | hand up 14 cm, elbow forward 6 cm |
| 0.00 / 0.08, `right` 0.04 | 4.0 cm | hand up 14 cm, elbow forward 12 cm |
| −0.06 / 0.10 | 9.8 cm | nothing (the forearm passes through his shoulder) |
| −0.12 / 0.14, `elbow_front` 0.10 | 8.5 cm | nothing (through his chest; hand at mid back) |

The high arm is not a wrong number: with the chests together and her shoulder 12 cm below his,
the only way past his right shoulder that these four values can describe is over it, and the
bake already lifts her hand 14 cm to get there. Every lower setting puts the forearm into him.
A real follower's arm goes round the outside of his shoulder and lies on his upper arm, elbow
out to the side; that route needs the elbow moved sideways and the arm allowed to rest on him,
which is **rig/pose (Opus)**, not a value. The current values stay.

**Done the same day.** Opus added `elbow_out`, `rest` and `lift_max` to `embrace.her_left`, and
the values are now `right` 0.14, `below` 0.02, `elbow_up` 0.0, `elbow_out` 0.06, `rest` 0.03,
`lift_max` 0.06. Her arm lies level round the outside of his shoulder with the hand on the
back of it; the bake no longer lifts the hand. Her forearm into him, worst over the clip:
walk_in 3.6 to 0.8 cm, molinete_left 3.1 to 0.6, travelling_back_ochos 4.4 to 4.7,
forward_ochos 5.1 to 8.0 (at count -0.6, before the first step). The ochos were over the
bake's 2 cm warning before and still are: when she pivots away the arm has to give, which is
plan item P21, not a value. Two other settings were worse: with the hand further out and
higher (`right` 0.20 to 0.22, `below` 0 to -0.03, `elbow_out` 0.14 to 0.16) her arm came off
him and hung at his waist.

**Fix.** Nothing further here; the ochos wait for P21.

### 5. A pivoting dancer is a post

**Ours.** In `forward_ochos` and both molinetes the pivoting dancer stands on two collected,
parallel feet with the legs straight and turns as a column. In `molinete_left` the leader is
bolt upright on straight legs while she walks round him close and upright.

**Real dancers (C, D).** The standing knee is soft through a pivot and the free foot trails:
knee bent, heel up, toe on or just off the floor beside the standing ankle (C). The hips turn
well past the chest, about 90° in C. In D the leader turns on the ball of one foot with the
other foot trailing lightly, and the follower's steps round him are long, with the knee bending
at each one.

**Fix.**
- **solver rule (Opus), A3:** the free foot of a pivot trails on its toe with the knee released.
  This replaces the "carried foot tucks" proposal that SOLVER marks "not to build now".
- **motion value (Fable):** none until A3 is in; the 45° hip pivot of the ochos is limited by
  test 5 and stays.

### 6. Her standing foot is flat on a stiletto

**Ours.** Her shoes are ankle boots on a needle heel of about 10 cm, and her standing foot
rests on heel and ball equally. In `back_ochos` (feet view) both her feet are flat.

**Real dancers (B, C, E).** A follower's weight is on the ball; the heel of the standing foot
touches lightly or is just off the floor, and clearly lifts in every pivot. The shoes are open
sandals on a heel of 7 to 8 cm.

**Fix.**
- **rig/pose (Opus):** a dance shoe with a lower, thicker heel (appearance, belongs with P7/P20).
- **solver rule (Opus), A4:** her standing heel floats a little while she carries weight; small,
  after A1 to A3.

### 7. The pelvis is a level, square box

**Ours.** Apart from the contra-body twist of 6° the pelvis does not move: no tilt, and it sits
square over the feet.

**Real dancers (A).** The close-up shows the hip of the free leg lower than the hip of the
standing leg, changing sides with each step, and the pelvis moving sideways over each standing
foot.

**Fix. solver rule (Opus), A5:** a small pelvis roll toward the free leg. Low priority: it is
hidden by the dress and the trousers from most angles.

### 8. Smaller things

- **His feet stand apart.** Collected, his shoes are 12.5 cm centre to centre; real leaders
  collect with the feet touching. This was set for the shoe meshes (R1) and is left alone.
  **No change.**
- **The rock of the cadencia** is drawn with two straight legs (count 1). In E the front knee
  bends into the rock and the back heel peels. Covered by A1 and the existing heel rise.
- **His trousers** hide the knee, so any bend he has is lost. **rig/pose (Opus):** a narrower
  trouser leg would show the work of A1; cosmetic.
- **Her legs slope forward when she stands** (`cadencia_in_place`, count 0): hips ahead of her
  ankles, legs straight, like a plank leaning on him. Real followers stand with the knees soft
  and the hips back under the ribs. Expected to go with A1; if it stays, **rig/pose (Opus)**
  should check where the bake puts her pelvis over her ankles in heels.

## Order of work

| rank | finding | who | item |
|---|---|---|---|
| 1 | strides too long, she drops | Fable | stride 0.45 / 0.34, side 0.38; re-place C2 followers |
| 2 | weighted leg straight | Opus | solver A1: built, no cost; what remains is his trouser leg |
| 3 | heads and her left arm | done | head yaw works; her arm now goes round the outside of his shoulder; the ochos wait for P21 |
| 4 | foot and weight together | Opus | solver A2 |
| 5 | pivoting dancer is a post | Opus | solver A3 |
| 6 | flat stiletto | Opus | shoe mesh; solver A4 |
| 7 | pelvis square | Opus | solver A5 |

Rank 1 is first because it is the one thing measured in centimetres on every count, and because
A2 lowers her hips and only fits once the stride is shorter.

## Per figure

"Still" means the figure was rendered and looked at for this audit; the others are judged from
the family they belong to.

| figure | basis | reads as mannequin | real dancers | fix |
|---|---|---|---|---|
| walk_in, walk_in_right | sheet and stills; A, B | compass legs at each landing; she drops 6.7 cm a step; faces nose to nose | carrying knee bent, hips level, heads pass | stride (Fable); A1, A2; head and arm (rank 3) |
| walk_out | family: walk | as walk_in, plus both chests turned in | as above | as walk_in |
| weight_change_left, _right | family: standing | two posts shifting sideways | knees soften into the change, hip settles over the new foot | A1, A5 |
| side_step_left, _right | still (count 0) | wide straight-legged A at the landing (her drop 4.8 cm) | shorter step, knee of the receiving leg bent | `steps.side` (Fable); A1 |
| resolution, resolution_touch | still | as walk and side step | as above | as above |
| salida, baldosa | family: walk and side | as walk and side step (baldosa: his drop 3.4 cm, hers 5.0) | as above | as above |
| cruzada | still (count 4) | she stands in the cross on flat feet, legs straight; he leans as one line | crossed knees bent and closed together, weight on the balls | A1, A4 |
| cadencia_in_place, _right | stills (counts 0, 1); E | rock on two straight legs; she slopes forward like a plank | front knee bends into the rock, back heel peels | A1; stride does not apply (explicit places) |
| hesitation | family: cadencia; E | as cadencia | as cadencia | A1 |
| forward_ochos | stills; C | she turns as a column on two flat-collected feet; he is a statue | soft standing knee, trailing free foot, hips turn far past the chest | A3, A1; his feet wait on the owner's video |
| back_ochos | stills; B | both her feet flat, legs straight through the pivot | she reaches back from the hip with the standing knee bent; free foot trails in the pivot | A2, A3, A4 |
| travelling_back_ochos | family: back ochos | as back_ochos, with the longest strides in the set (drops 4.7 / 6.7 cm) | as back_ochos | stride (Fable), A1 to A3 |
| cadencia_left_turn, _left_half_turn, _right_turn | family: cadencia | as cadencia, turning as a block | knees soft, the turn comes through the standing leg | A1 |
| molinete_left, molinete_right | stills; D | he is a post on straight legs; she circles close and upright | he turns on one ball with the other foot trailing; her steps are long with a bending knee | A3, A1; her arm (rank 3) |

## Second round: the lessons of the channel the owner's teacher recommended (2026-12-08; first part)

The owner asked for every figure and drill to be set against that channel's lessons, staying
in parallel system. This is the part that could be done: of 36 lessons picked from the
channel's list by title, the spoken text of five could be fetched (`tango ref captions`);
28 were refused by the host (too many requests, or a sign-in check) and three have no
captions. Labels F to J; the map is in `local/audit-sources.md`. **I read captions only, and
watched nothing**: what a caption does not say (sizes, timing, where a hand is) is not
reviewed. The lessons are a web source the teacher pointed to, not the teacher's check of
our footwork, and nothing here changes `verified: false`.

| label | lesson | bears on |
|---|---|---|
| F | the simple salida and the crossed salida | salida, cruzada |
| G | the basic steps, counted one to eight | salida, cruzada, resolution, seq1 |
| H | a common mistake in the ochos (the embrace) | forward_ochos, back ochos, SOLVER 13 |
| I | five tips for balance in pivots | every pivot; SOLVER 4.2 |
| J | three compact turns for a crowded floor | molinetes (little) |

### What agrees

- **The eight counts of G are our salida, cruzada and resolution, in this order, in parallel
  system:** 1 he steps back on his right and she forward; 2 the side step; 3 his first step
  outside her; 4 his next; 5 she crosses, he closes and changes weight, then she takes her
  weight on the crossed foot; 6, 7, 8 the resolution. F says the same for the salida. So
  seq1's "Bk, side, fwd cross (salida) -> resolution" is that basic, and the owner's decision
  to show the cruzada with the salida in front (below) matches how G and F teach it: neither
  teaches the cross without the walk into it.
- **At count 4 his right leg stays behind** "to give her the space to cross", and he closes
  only at 5 (G). Ours: his right foot stands behind through the cruzada's first step and
  closes on its second.
- **How the cross is led** (G): his chest turns toward her when he steps outside, and at 5 it
  comes back square, which is what brings her foot across. Our cues say this ("Chest stays on
  her", "Chest back square in front of her, and stop. Wait for her weight"); the solver turns
  his chest on outside steps.
- **Her hips stay on the line of dance** in the salida and are parallel to his at the cross
  (F). Ours: she does not turn in either figure.
- **Pivots** (I): the weight arrives on the foot first, then the chest turns, then the hips,
  then the foot; the knee is soft, not locked and not bent lower; the shoulders stay level.
  This is our order (`calls.tip` of forward_ochos: "Arrive. Then turn. Then step."; SOLVER 4.2
  and 4.8) and finding 1 above.

### What differs, or is worth a look

| # | finding | source | whose |
|---|---|---|---|
| S1 | The side step of the salida: his is "slightly bigger" (F), "a little longer" (G), hers smaller, and he then goes "with my knee to find the space to land outside of her foot". Ours: 47 cm against 22, all of his way outside taken on that one step, so that he stands beside her from count 2. Probably what the owner means by "completely broken" (not confirmed). The lane's width cannot shrink (HANDOFF, "The salida against lesson video F"); the way out is to take part of the lane on the side step and the rest on the forward step, his foot going diagonally round hers. | F, G | solver rule (to be specified by Fable when the owner confirms), then content |
| S2 | In a pivot "you want to keep the weight of the free leg on the floor ... keep the contact with the floor" (I). To check in the bake: whether the free foot of a pivoting dancer keeps its toe on the floor all the way round, or is carried in the air. **Measured, closed (2026-12-08):** `tango anim check` now prints `pivot_free_toe_max`; with the characters' sizes the free toe is 0.7 to 0.8 cm up in her forward, back and travelling ochos and the half turn, and 0.0 cm in his molinete. On the floor, as the lesson says. A number from the solver; not looked at in a render. | I | done; nothing to change |
| S3 | In the ochos "this point of connection of my hand with her back is always there and her hand on my back is always connected", she opens her back into his hand, and the mistake shown is his hand in the air as she pivots toward the open side (H). Our give (SOLVER 13) lets his hand travel toward her arm and hers toward his upper arm. The owner's own words are the rule here ("from shoulder blade to almost elbow and back if needed"), and 13.7 keeps both hands on the body the whole time; but H is a reason to prefer a smaller trip if the owner finds three trips a figure too much. | H | none now; the owner's eye |
| S4 | Words. G and F call the salida's side step the apertura, and count the whole thing one to eight. The explain text of salida and cruzada could give both; small. The cruzada's note has the count since the rename (1a0ca6f); the explain texts are not changed yet. | F, G | content |

### Left out on purpose

- The second half of F (the crossed salida) and two of J's three turns use a change of weight
  by the leader alone: cross system. Not added, not flagged as needed: nothing in the
  parallel lessons depends on them.
- J's turns are variations for close embrace, not the plain molinete; nothing in them checks
  our molinete's feet.

### Not reviewed yet

No lesson text could be had for: the walks (in line and outside), the side step, the change
of weight, the baldosa, forward and back ochos as figures (only their embrace, H), the
molinete as a figure, the half turns, the cadencias and the hesitation (no lesson found by
title for those two), and the embrace lessons. So of the drills only seq1's salida, cruzada
and resolution are reviewed; warmup, seq1b and seq2 are not. The list of lessons waiting is
in `local/audit-sources.md`.

## Second round, continued: the other 28 lessons (2026-12-08)

The captions of 28 more lessons came in (labels K to AL; four lessons have none and stay
unread). **How this part was done, and how far to trust it:** three helper agents each read a
group of caption files against `figures.yaml` and reported differences with quotes; I
checked against the caption text myself only the quotes behind D1, D3 and E1 below. Captions
only, nothing watched; the captions drop and mishear words. Cross-system material is
flagged and left out, as the owner said. Nothing here changes `verified: false`, and no
footwork was changed.

| labels | lessons | bears on |
|---|---|---|
| K to Q | seven on walking | walk_in, walk_out; warmup, seq1b, seq2 |
| R, S | two on the side step | side steps, baldosa |
| T | the baldosa | baldosa, seq1b |
| U | the change of weight | weight changes, warmup |
| V to Y | four on ochos | forward_ochos, back ochos |
| Z to AC | four on pivots | every pivot |
| AD | the follower's giro | molinetes |
| AE, AF | two on the half turn | cadencia turns (see D5) |
| AG | a cross with two ways out | cruzada |
| AH to AK | four on the embrace | the couple's embrace |
| AL | parallel and cross system | SPEC section 5 |

### What agrees

- **The walks** (K, M, N): he starts on his right and she on her left; the chest goes before
  the foot; she reaches back with the free leg before her weight goes. Ours.
- **The baldosa** (T) is the owner's own account step for step: back, the side step with his
  longer "because I want to walk outside of her", his right foot outside "for one two
  steps", the side step, finish together; all in close embrace.
- **Going outside on the side step** is taught in T, R, AF and AE as in F and G: the lane is
  taken there, as ours is. So S1 (above) is about how much longer his side step is, not
  about where the lane is taken.
- **Pivots** (W, Y, Z to AC): weight fully on the foot, then torso, hips, pivot, then the
  step; the free leg stays on the floor. Ours, and S2.
- **The embrace** (AH, AJ): his hand finds her back; the closed side gives and the open side
  (the joined hands) stays still; the chests press evenly. Ours since SOLVER 13.
- **The systems** (AL) are defined as SPEC section 5 has them: cross system is entered by his
  "secret" change of weight; in parallel the torsos stay in front of each other even when
  he walks outside.

### What differs

| # | finding | source | whose |
|---|---|---|---|
| D1 | **Baldosa, the first step is small.** "a small forward step ... a small step back", then the side step "longer" (T); R and S say the same of the back step. Ours: 45 cm back, longer than his 40 cm side step, and our own explain text says to keep it small. The box has to close (his left foot returns where it started), so a shorter back step means shorter outside steps (21 and 24 cm now). **Done 2026-12-08:** back 0.34, outside 0.16 and 0.18; passes alone and in seq1b with the characters' sizes and the default. A size, not footwork. | T, R, S | content, done; needs the re-bake |
| D2 | **Forward ochos, his feet.** The one lesson that says what he does has him hold on his left foot with the right leg behind for two small ochos out of the walk (V); none has him step to the side. Ours is the owner's "more common" version from his class and stays. | V | none: the owner's class is the rule |
| D3 | **Forward ochos, the way in.** Ours starts from her cross (the notes' rule "start going to the cross"). X enters from the side step and a pivot, V from the walk. The notes' own seq1 line reads "Bk, side, side, fwd ochos", which is nearer X than the rule; this is the figure's open question 1. | X, V | the owner or the teacher |
| D4 | **The giro's steps for her.** AD: "back, side, forward, back, side, forward ... always the same pattern", and "pivot and then back". Ours: side, forward, side, back, with an even 45 degrees on every step. The caption very probably dropped a "side" (the usual pattern is forward, side, back, side, which is ours in another order); what it does add is that she pivots before the back step, where ours turns evenly. | AD | solver or content, low: only if the owner finds her molinete steps wrong |
| D5 | **"Half turn" means two things.** AE and AF teach the medio giro: the side step, one step outside, she goes back, side, forward round him. Our cadencia_left_half_turn is the rock turn of the notes' "Cadencia L turn". Different figures; ours is not wrong by this. The medio giro is not in the notes and is not added. | AE, AF | none |
| D6 | **The cruzada in AG** has him take one step outside and wait while she takes two; it calls itself "probably very different from what you have learned in class". A variation; ours follows G and the owner. | AG | none |
| E1 | **The joined hands are half way between the two of them:** "equal distance between his shoulder and my shoulder ... in between the two of us" (AK). Ours: `embrace.joined` is 0.25 m forward of him. **Looked at 2026-12-08 (Opus, top view):** the hands already sit about half way; 0.18 barely changes the picture. No change. | AK | closed |
| E2 | **"Always the elbow is in front of your body. So if you don't see your elbow anymore, something is wrong"** (AH), and on the open side the elbow "down and relaxed" (AI). Ours: `embrace.elbow_pole` points 10 cm BACK from each shoulder. **Looked at 2026-12-08 (Opus, top view):** the elbows are level with the shoulders, not behind the body. No change. | AH, AI | closed |
| E3 | Things the lessons teach that the solver does not model: how the foot lands (she toes first and never on the heel; he heel first), her landing a fraction after him, the straight unlocked free leg. Realism items, small; the first is finding 6's neighbour. | K, M, N, P | solver, not scheduled |

### Cross system, flagged and left out

The back ochos and the walking ochos of V; the second versions in AE and AF; the entry in U;
the side-step figures of R and S once he "does not change his weight". V's walking ochos
have her cross behind without pivoting, which is not our travelling back ochos and is not
taken over.

### What is still not reviewed

No lesson was found for the cadencia in place, the hesitation or the resolution's own steps
(the lessons say only "we resolve", "we finish together"), so seq2 is reviewed for its walks
only and seq1b for the baldosa only. The warm-up's side step and changes of weight agree as
far as U and R go. Four lessons have no captions.
