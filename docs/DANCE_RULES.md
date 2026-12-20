# Dance rules: what the owner has said

The owner's rules for how the couple dances, in one place. **Read this before changing
`choreo/figures.yaml`, `choreo/drills.yaml`, `choreo/motion.yaml` or the solver.** A change
that breaks a rule here is wrong even when every test passes.

Each rule: the owner's words, verbatim, with the date; **Reading**, one line, and it is a
reading, not the owner's word; **Held by**, the check or test that fails when the rule is
broken, or "by eye only" when nothing does. Checks are the numbered tests of
`tango anim check` (SOLVER section 8); tests are in `tests/`. The long history of each
figure is in its `note:` in `figures.yaml`; the design is in `docs/SOLVER.md`.

Everything in the library is `verified: false`. These are the owner's rules as a student
of the class, not the teacher's check. Where two statements disagree, the later one holds
and the earlier is kept with a line saying so.

When the owner says something new about how a figure is danced: add it here first, with the
date, then change the content.

## The leader moves

- "The leader in ochos has to move, doesn't stay on place, especially in the exercises that
  are the not one figure, but the compound exercise. It needs to move and change weight from
  one foot to the other." (2026-12-11)
  **Reading:** in every ocho he changes weight with each of her steps.
  **Held by:** the figures' own steps (`system: parallel`, checked by `tango choreo check`:
  opposite feet after every step). How far he travels: by eye only.
- "ochos still one more time - the leader should move to ne feet, collect the other, move
  etc. There isn't enough MOVEMENT." (2026-12-12)
  **Reading:** he steps onto one foot, the other comes in beside it, and he steps again; a
  change of weight on the spot is not enough.
  **Held by:** `test_collect_brings_the_foot_in_before_it_steps_out_again` for the
  mechanism (`collect: true`); the back ochos' steps; for the forward ochos the next rule.
- "Forward ochos are still escaping you. Again the guy STEPS to the side" (2026-12-13)
  **Reading:** in the forward ochos too: side, collect, side.
  **Held by:** `test_the_leader_steps_to_the_side_in_the_forward_ochos`: a side step with
  each of her four ochos, his feet over 28 cm apart at every landing.
- "THe molinettes look completely wrong like the guy is just magically rotating."
  (2026-12-12)
  **Reading:** a turn must be seen to come from somewhere: chest before hips, a step or a
  hook before the turn, a change of weight in it.
  **Held by:** check 17 (nobody travelling stops); the lead of the chest in a run of
  pivots, `test_the_chest_leads_a_run_and_gives_it_back`; the hook and the walk before
  it, `test_the_molinete_has_one_hook_and_his_shoes_stay_apart`. The look: by eye only.

## Both partners move fully

**Both partners move fully: big steps, full pivots, his frame turns. Timid reads wrong.**

- "Ochos look genuinely better! and cadenzia turn. I htink problem with ochos is now lack
  of frame movement by the follow. Follow moves A LOT compared to lead." (2026-12-13)
- "Samw for molinettes, the follow in right molinette ends about a whole frame away from
  lead so she needs the space to unwinde" (2026-12-13)
- "She doesn't do enough either" (2026-12-13)
- "Thats the problem they BOTH don't do enough" (2026-12-13)
- "more gusto :)" (2026-12-13)
  **Reading:** the size of everything is the fault, for both of them: his steps and the
  turn of his chest and hips, her steps and the turn of her hips under a chest that stays
  toward him. A figure whose steps pass every check but are half the size of a dancer's
  is wrong. "Lack of frame movement" and "ends a whole frame away" are read as the same
  fault seen from two sides, not as two more rules; the second is not understood for
  certain (see the question below). "More gusto" is read as the same again and wider:
  danced with intent, not cautiously. Beyond size that means a weight that arrives and
  does not drift, a chest that leads the hips, and quicks that differ from slows: measured
  below the table, for the walks, the salida and the cadencia.
  **Measured, 2026-12-13,** against the lessons of the channel the teacher recommended
  (lesson frames read by eye, so its column is rough; ours from the solver, the rig's
  sizes; feet apart as a step lands):

  | | before | now | lesson |
  |---|---|---|---|
  | forward ochos, his feet apart | 25 to 37 cm | 29 to 42 | about 65 |
  | forward ochos, her feet apart | 15 to 29 cm | 16 to 30; 22 to 33 since 2026-12-14 (22, 33, 29, 28; were 16, 25, 25, 30) | 55 to 60 |
  | forward ochos, his hips side to side | 60 degrees | 70 | little; his chest about 30 to 40 |
  | forward ochos, his chest from his hips | up to 46 degrees | up to 55 | about 30 |
  | forward ochos, her hips from her chest | up to 62 degrees | up to 67 | about 60 to 80 |
  | forward ochos, pelvis path, he / she | 126 / 109 cm | 152 / 105; 152 / 123 since 2026-12-14 | both travel about 50 cm an ocho |
  | molinetes, her hips from her chest | 20 degrees through the turn | 53 to 57 | clearly turned on forward and back steps |
  | molinetes, her feet apart | 20 to 39 cm | 18 to 39 | 55 to 65 |
  | molinetes, her steps a turn | 7 | 7 | 5 to 6 in the giro lesson, 7 to 8 in the molinete timing lesson (counted again 2026-12-14 from frames at 10 a second; "about 4" was a misreading) |
  | molinetes, his chest from his hips | 14 to 33 degrees | 22 to 33; since 20.10's ruling 18 to 20 ahead of them into the turn, where it was 3 to 17 behind | not read |
  | molinetes, hips apart, he to she | 32 to 44 cm | 32 to 47 | chest to chest, feet 25 to 30 apart |
  | back ochos, his / her feet apart | 32 / 41 to 49 cm | 42 / 52 to 64 (20.10's ruling) | not read (the lesson is solo) |
  | zigzag, his / her feet apart | 34 to 55 / 42 to 56 cm | 37 to 57 / 45 to 58 (2026-12-14) | not read |

  **So:** her hips in the molinetes are mended; the forward ochos are a little larger and
  at the end of what their geometry allows; her steps in the molinetes and both dancers'
  steps in the forward ochos are still about half the lesson's. Why, and what would
  change it: SOLVER 20.10.
  **The walks and the cadencia, same day** (the walk lesson and the rock step lesson of the
  same channel; ours on the rig's sizes; a count is half a slow):

  | | before | now | lesson |
  |---|---|---|---|
  | walk, feet apart as the step lands | 41 cm | 56 | about 65 to 80 |
  | walk outside, his first step | 54 cm | 66 | not read |
  | salida, the step outside her | 37 cm | 52 | not read |
  | cadencia, the rock | 28 cm | 42 | about 50 to 60 |
  | walk, his hips as his foot lands, of the way to it | 41 % | 43 % | about half |
  | walk, his hips nine tenths of the way | 0.93 counts after landing | 0.80 | about a count (0.3 to 0.4 s) |
  | walk, his chest ahead of his hips | lean 5 degrees, turned 6 at most | unchanged | a lean of about that size, both |
  | fastest the hips go, slow walk | 0.30 m a count | 0.42 | not read |
  | fastest the hips go, cadencia quick | 0.41 m a count | 0.62 | not read (shown slowly) |

  **So:** what was wrong in the walks was their length, and that is changed (`stride: 1.4`
  on each walk; the rock's `place`). The arrival of the weight already matched the lesson:
  the hips are half-way as the foot lands and over it a count later, and a dancer walking
  through does the same. `weight.before` and `weight.after` stay 0.50: 0.30 would put his
  hips 61 % of the way at landing, ahead of the lesson, and it is the value SOLVER 19.8
  set so that nobody stops. The quick is faster than the slow by the same half as before,
  both faster. Nothing in `motion.yaml` changed. Longer than 1.4 her hips drop past check
  11's 9 cm; at 1.4 they drop 6.9 cm on the rig's bodies (4.9 at 1.3) and his shoe passes
  1.1 cm from her standing foot (2.4 before; the limit is 0.5).
  **Held by:** `test_both_partners_move_fully_in_the_turns` (her hips over 45 degrees from
  her chest in both molinetes, a pivot written on each forward and back step);
  `test_the_leader_steps_to_the_side_in_the_forward_ochos` (his feet over 28 cm apart at
  every landing); `test_forward_ochos_lead_with_his_chest_and_pivot_her_on_her_axis` (his
  hips 65 to 75 degrees from side to side);
  `test_the_walks_and_the_rock_are_a_dancers_size` (feet over 55 cm apart in the walks, 40
  in the rock, on the default bodies);
  `test_back_ochos_are_larger_and_her_chest_has_met_him_before_her_foot_turns`;
  `test_his_chest_leads_his_hips_into_the_molinete`. Size against a dancer's: by eye, and by
  `tango anim check`'s numbers; there is no check that fails a figure for being small.
  **Owner:** (1) the forward ochos in the lesson go the same way, he and she, which by
  the feet is cross system once she has taken her first step without him; you said
  parallel. Parallel and small, or the lesson's way and large? (2) "ends about a whole
  frame away": at the end of the right molinete their hips are 35 cm apart, as at the
  start of every clip. Is it the end you mean, or the whole turn (the lesson's couple are
  chest to chest all the way round)? (3) the molinete's count: the lessons' followers take
  five to eight steps to a whole turn (two lessons, by eye), ours seven. How many does the
  class take?
  **2026-12-14, what the ochos and the second half of the molinete still meet.** Tried, on
  both sizes, and not kept: the forward ochos with his chest 16 to 28 (her feet 31 to 39 cm
  apart, from 21 to 30) fail 7b (her free foot through his standing foot, 1.5 to 8.5 cm in)
  and 5 or 16; with his steps 8 cm wider his feet reach 47 but hers shrink to 18 to 20, so
  that is not taken. The travelling forward ochos with his steps 10 to 18 cm longer fail
  7b the same way (7.5 to 9 cm). The molinete in seven equal parts, with or without his
  hips waiting to the end, fails 11 and 12 (and 6 and 16). Kept: the zigzag, a little
  longer (the table). I wrote here that all of these were her free foot drawn through
  where he stands; that was wrong (Opus's trace, SOLVER 20.10).
  **2026-12-14, later: in the forward ochos his foot does not come in.** "There are two
  versions, one is he just shifts weight, one more common is he steps to side but doesn't
  collect then changes weight and again doesn't collect just slighly lifts the ball of
  foot." (2026-12-07)
  **Reading:** his side step goes out from where the foot stands. Since 2026-12-13 I had
  the foot come in beside the other first; that was mine, and it is what held his chest
  at 12 degrees (his foot coming in met hers in the air).
  **Held by:** `test_his_side_steps_in_the_forward_ochos_do_not_collect`.
  With it his chest turns 16 degrees, the embrace opens 14 cm with her first step, and
  her feet land 22, 33, 29 and 28 cm apart (16, 25, 25, 30); the lesson's are 55 to 60.
  (A first version with his chest at 20 put their heads into each other in the bake.)
  The travelling forward ochos and the molinetes are not changed by it (SOLVER 20.10,
  the rulings at its end, with the gusto measures against the lessons: nothing short;
  her hips rise and fall 7 to 8 cm in the back ochos and the molinete, the lessons'
  followers stay level).
  **2026-12-14, later still: both forward ochos are larger** (the owner: "they BOTH don't
  do enough"; SOLVER 20.12, the last note). On the spot: both give their hips out 5 cm and
  the embrace opens 14 to 16 cm; her feet land 29, 46, 44 and 36 cm apart (22, 35, 32, 28),
  about three quarters of the lesson's 55 to 60. Travelling: his steps back are 30 to 32 cm
  (20 to 24) and the hips go out 9 cm; her feet 40 and 41 cm apart in the two full ochos
  (30, 32), and the couple goes 11 to 12 cm a count (8 to 9). Baked, no head is nearer than
  4 cm to the partner. Guessed sizes, unverified.
  **2026-12-15, the hands in the forward ochos, from the lesson** (the same lesson, the
  couple dancing; by eye, rough): her left hand lies on his right upper arm and stays in
  that one place through the ochos to both sides, the fingers on his sleeve; his right hand
  lies flat on her back in every frame, his wrist straight, and it is the place on her back
  that changes, by about a hand's width, as she turns. Ours had her hand running along his
  back with every swing of his chest, and his wrist turning until the fingers left her back
  (SOLVER 20.13, items 1 to 3).
  **The same day, the back ochos and the molinete** (by eye, rough). The back ocho lesson,
  danced in an open embrace: her left hand on his right upper arm just below the shoulder,
  in one place through ochos to both sides, the four fingers together and round the arm, all
  on his sleeve. The molinete timing lesson, a close embrace: her left arm round his back,
  her hand flat on his back at the shoulder blades, and there it does move, about a hand's
  width across his back as the embrace breathes; his right hand flat on her back and round
  her far side. In neither does a finger stand off the partner. So ours keeps her hand in
  one place in the ochos, forward and back, and lets it travel in the molinetes (SOLVER
  20.13, items 7 and 10).

## Flow and timing

- "Ocho is one of most pretty moves with grace and expressive. this is just walks and
  turns." (2026-12-10)
  **Reading:** her pivot is part of the step, with the hips turning well past facing him;
  an ocho without it is a walk.
  **Held by:** check 15 (her chest goes first in a large pivot), check 17 (flow). Grace:
  by eye only.
- "Zigzag ochos doesn't look very "flowy" it's jerking movements". (2026-12-11)
  **Reading:** nobody stops on a foot between two steps of a figure, and no hips whip.
  **Held by:** check 17: no stop over `checks.flow_still` and no turn faster than
  `checks.flow_turn` degrees a count in a run of flow pivots; `step_still` for every other step
  (a note, not yet a failure).
- "The tango close is super fast and rushed." (2026-12-12)
  **Reading:** a step on a slow uses the slow: the closing foot is drawn in over it.
  **Held by:** `timing.close_late`; `test_a_close_on_a_slow_arrives_during_the_slow`.
- "The hand is also moving it's finger whenever leader moves". (2026-12-12)
  **Reading:** a hand that rests on the partner holds still; the fingers do not work with
  every step.
  **Held by:** the release gate (`release.jumpy_clips`, `FINGER_JUMP_DEG`) and
  `tango anim fingers`.

## The embrace

- Close embrace, opening for the forward ochos and the molinetes. (2026-12-12, the owner's
  choice between the lessons' two embraces; SOLVER 20.1)
  **Reading:** chests together in the walks, the basic figures, the cadencias and the back
  ochos; in the forward ochos and molinetes it opens for the turn and closes after.
  **Held by:** checks 5 and 5b (distance, chest fronts) and 16 (the arms reach). The shape
  of the close embrace (heads, backs): by eye only, SOLVER 20.2.
- "the embrace during ochos isn't static the hand kind moves from shoulder blade to almost
  elbow and back if needed" (2026-12-06)
  **Reading:** the resting hands slide along the partner as the couple turns; her hand goes
  to his bicep when her arm is short, toward his far shoulder blade when it is long.
  **Held by:** `tango anim contacts` and the release gate (`release.uncleared_clips`):
  nothing goes through the partner (SOLVER 17.6).
- "Well your rule is wrong right, chests move back and forth I think? Video is more
  authoritative then me. May be look at video and try to estimate from there how does
  distance and embrace change. You can't really have a fixed position of chest distance or
  brace I think?" (2026-12-14, on the limit that kept the chests within 41 cm through the
  molinetes)
  **Reading:** two rules. (1) Where a lesson video and the owner's memory disagree, the
  video holds. (2) The distance between the partners and the embrace are not one fixed
  number in a turning figure: they change with her step, and a check that holds them to one
  number measures the wrong thing. What the lessons show, read on 2026-12-14 from side-view
  frames (by eye, scaled on his height taken as 1.75 m, so within about 8 cm; a distance is
  only read where the couple stands in profile to the camera):

  | lesson, time | her step | chests (middles) | pelvis to pelvis | embrace |
  |---|---|---|---|---|
  | giro lesson, 26.5 s | before the turn | 22 cm, touching | 31 cm | closed, both lean in |
  | 27.17 s | first step round him, feet 53 cm apart | 31 | 36 | closed side still close |
  | 27.5 to 27.67 s | side, on his right | 36 | not readable | his right arm long round her back, her left arm nearly straight |
  | 28.0 to 28.17 s | her feet 55 and 70 cm apart | not readable | not readable | |
  | 28.5 to 28.67 s | side and back, on his left | 43 to 53, daylight between them | 48 | open: her hand on his upper arm, not behind his shoulder |
  | 29.5 s | forward, into him | together, heads touching | not readable | closed again |
  | 29.67 s | next step out | 29 | 48 (her hips out, both lean in) | closed above, apart below |
  | 30.0 s | her feet 62 cm apart | | | |
  | molinete timing lesson, 164.0 s | before the turn | 21, touching | 28 | closed |
  | 166.33 s | forward, on his right | 28 | 35 | a hand's width between the chests |
  | 168.0 to 169.0 s | back, then side, in profile | 45 (fronts about 14 cm apart) | 50 to 56 | open, her left arm long over his shoulder |
  | 170.67 s | forward, into him | together | not readable | closed again |
  | 171.33 s | going out | 42 | 35 | opening |

  So through a turn the chests go from touching to about 45 to 53 cm and back once or twice
  a turn, nearest on her forward step into him and furthest on her side and back steps; the
  pelvises go from about 35 to 48 to 56 cm; her arm on the closed side goes from bent, hand
  behind his shoulder, to nearly straight, hand on his upper arm. The ochos were not read
  again this time (SOLVER 20.1 has the earlier reading: the embrace opens for them).
  **Held by:** check 5 (25 to 56 cm while an opening is in force), check 16 (to where the
  hands may lie) and `test_through_the_molinetes_her_pelvis_stays_where_the_content_puts_it`,
  as built from SOLVER 20.11 on 2026-12-14. That it breathes with her steps: nothing yet.

  How long her steps take, and how fast her foot goes, read the same day from the feet at 10
  and 5 pictures a second (a landing is read to about 0.1 s; no beat was tracked, so these
  are seconds, not counts):

  | lesson | her landings, s | between them | her foot |
  |---|---|---|---|
  | giro lesson (large turn) | 26.95, then a pivot on the spot 27.4 to 27.9, 28.1, 28.35, (hidden 28.9 to 29.3), 29.6, 30.1 | 1.15 with the pivot, 0.25, 0.5 | collected at 27.9, down 70 cm away or more at 28.1: 2.3 to 3.5 m/s in the mean, so 3.5 to 5 at its fastest; its smear in one picture (at most 1/30 s) is about 20 cm, which is 5 m/s or more |
  | molinete timing lesson (small turn) | 166.2, 166.9, 167.3, 167.8, then she stands 168.0 to 169.4 | 0.7, 0.4, 0.5 | about 50 cm in 0.4 s: 1.2 m/s in the mean, 2 to 3 at its fastest |

  So her steps are not longer in time than ours (a quick is 0.5 s on the fastest track):
  the lessons' fast steps take 0.25 to 0.5 s, and they are uneven, two quick ones and then
  a pivot or a wait. The large turn is made with a faster foot, not with more time.
- "her hand is still poking through him" (2026-12-08)
  **Reading:** no arm, hand or finger is ever inside the partner.
  **Held by:** the bake's `CLEAR_FAIL` and the release gate.

### Her left elbow

- "The follow hand is still pointing straight up", "No sorry the elbow!", "Elbow is pointing
  up" (2026-12-16, on release 5)
  **Reading:** her left arm, the one on him. Measured on the app's files: in every clip her
  left elbow stands 11 to 22 cm above her own shoulder and 6 to 16 above his, level with
  his ear, and her forearm comes down from it onto his back.
  **The lesson** (a lesson on ochos of the channel the teacher recommended; by eye): her
  left elbow is always under her own shoulder, 9 to 15 cm in the open embrace with the hand
  on his upper arm or shoulder cap, 5 to 9 cm in the close embrace with the arm lying round
  his shoulders; the forearm is level or rises to the hand. Never above the shoulder.
  **The rule:** her left elbow is down and out to the side, not above her own shoulder, and
  her forearm does not fall toward her hand. The hand's place gives way to the elbow: it
  goes to his shoulder cap or down his upper arm rather than the elbow going up (as the
  owner said of the hands on 2026-12-06, under "The embrace").
  **Held by:** nothing yet. SOLVER 20.13 item 23 (to build): the home of her arm takes the
  elbow first, and the bake measures the elbow.
- "instead of up and down movements we try to keep her hand more or less sliding on the
  arm of lead. E.g. keep her hand give or take same orientation not pointing up or down
  etc." (2026-12-17, on the molinetes with item 23, after "looks better")
  **Reading:** her left hand lies on him one way and slides along his arm or back as the
  embrace changes; it does not pitch up and down or lift off and come back.
  **Held by:** nothing yet. SOLVER 20.13 item 23, step 9 (to build), on the molinetes
  first; its numbers are unverified.
  **In the molinete** (a lesson on the molinete's timing of the same channel; by eye,
  unverified): her arm goes round his shoulders and lies on him. From behind him her
  forearm is across his shoulder blades about level and her elbow is at her own
  shoulder's height; where she is closest, at his side, her arm comes over the top of his
  shoulder and her elbow rises to about her chin, the upper arm level or a little over.
  It is never steeper, and his arm does not move for hers. For the app's two bodies that
  is an elbow up to 10 cm over her shoulder in the closest part of the turn and no more
  (SOLVER 20.13 item 23, step 7b).
  **Lines changed, for owner review:** the square pose's line of item 23 is 101 degrees
  and 4.5 cm (was 100 and 4), because the first numbers were one trial's rounded reading
  and not the lesson's; the line at every sample, 6 cm, is as it was. Two more of that
  item's acceptance numbers, about his arm in the molinete, are listed with their reasons
  in SOLVER 20.13 item 23, step 8 as built.

### The hands (unverified)

- "Her hand should be almost resting on his, it be in the air like an arch" (2026-12-13)
- "His hand is pointing down towards butt it has to continue more to the shoulder blade
  height" (2026-12-13)

The readings below are SOLVER 17.21's, not the teacher's: unverified.

- **Open side, his hand:** his left hand is the support, palm toward her and tilted up,
  never an upright flat palm. Her right hand lies across it, not palm to palm with both
  hands' fingers up.
- **Open side, her hand:** her hand rests; it does not grip or press. The heel of her hand
  is on his palm, her knuckles are highest with air under her palm, and her fingers curve
  over his forefinger's side. His fingers fold lightly round the edge of her hand.
- **The arch:** the joined hands are held at her chin (the owner, 2026-12-19, from the lesson
  recording; earlier "about her eye level"), a hand's width from his face, with both elbows
  well below them, so the forearms rise like an arch. Seen from behind the leader, the joined hands are
  a closed hand: the back of his hand, his fingers and thumb folded round hers, nothing
  standing up out of it. Her hand is inside it, on the side facing her, and need not be
  visible from there (SOLVER 17.22).
- **His right hand:** it lies on her back under her left shoulder blade, at shoulder-blade
  height, never at the waist. The fingers point across her back, level or a little up,
  never down toward her hips. It lies on her back on its fingers and knuckles; the heel of
  the hand may stand slightly off, and the wrist bends back for it (SOLVER 17.22).
- **When she pivots:** his right hand stays on her back. It does not travel to her side,
  arm or armpit; his elbow gives instead.

**Held by:** SOLVER 17.21's and 17.22's checks (the fingertip and palm-on limits, the finger gate), and
the owner by eye from the "Behind me" view.

## Steps

- Asked how large the steps should be: "Like the lesson videos". (2026-12-12)
  **Reading:** his feet half a leg apart in a rock, 0.35 to 0.45 of a leg in a side step of
  the ochos, more in the open figures (SOLVER 20.1, read by eye from frames).
  **Held by:** by eye only; the measuring tool is SOLVER 20.2 item 1, not built.
- "cadencia you don't step back, your foot stays forward" (2026-12-05)
  **Reading:** in a rock the back foot stays where it stands; only the weight comes back.
  **Held by:** the `change` action in the content; the footwork sheet shows it as a change.
- No foot goes through a foot: "his foot goes through his foot because the pose is
  incorrect" (2026-12-10, of the molinete)
  **Reading:** a dancer's two shoes never overlap, and neither do the partners'.
  **Held by:** check 7b (the partners' shoes in plan: a failure under 0.5 cm; this is the
  check for a foot near the partner's foot), check 7c (a dancer's own shoes: a warning),
  `test_her_own_shoes_stay_apart_through_flow_pivots`.

## Figure by figure

### Cadencia (in place)

- "Cadencia is foot forward quick no weight change twice, then other foot forward quick no
  weight change twice. continue." (2026-12-06)
- "you are not supposed to collect your walking foot when you are doing cadenzia you keep
  going" (2026-12-06)
- "Case zuas exercise is wrong you cadenzia with left then immediately cadenzia with eight
  you don't do a in-step in between" (2026-12-13; the Cadencias sequence; "eight" is right)
  **Reading (2026-12-13):** a cadencia is three changes of weight and no walking step: the
  left foot goes forward, the weight comes back onto the right where it stands, the weight
  goes forward again onto the left where it stands. The right foot is then free and the
  cadencia on the right follows at once. **The reading of 2026-12-06 was wrong:** it made
  the third step a full walking step ("in") and put two walks between the two cadencias.
- Asked whether each cadencia has a second slow, as the notes' "QQ S S" would have it:
  "QQS, no extra slow" (2026-12-13)
  **Reading:** quick, quick, slow, and the next thing follows; the notes' count line (16
  for the walks and two cadencias) is not followed, the line is 12 counts.
  **Held by:** `test_the_cadencia_is_one_step_and_three_weights` (the third step is a
  change of weight for both; in seq2 nothing stands between the two cadencias) and
  `test_rock_steps_replace_without_lifting_the_foot`.

### Cadencia turns

- "can be a quarter, can be 90, can be 180, as much as you want; you keep changing weight
  until you're there." (2026-12-06)
- "Cadenzia turns are wrong you do basically just one cadencia not jmup back and forth"
  (2026-12-12)
  **Reading:** one cadencia carries the turn; not a row of small rocks.
- "Cadenzia turn - he kicks her, no dude imagine cadenzia with a rotation when the back foot
  loses the weight it does a step to the side." (2026-12-13)
  **Reading:** the rock forward is a plain cadencia step. As the weight goes forward the
  back foot is free; it does not take the weight back where it stands, it steps out to the
  side from where it is (`direct`, SOLVER 20.7), and the couple turns on it. His free foot
  never comes in past her feet.
  **Held by:** check 7b; `test_the_cadencia_turn_steps_to_the_side` (the partners' shoes 3
  cm apart or more in the quarter turn, 2 cm in the half; they passed at 0.4 cm);
  `test_a_direct_step_goes_straight_from_where_the_foot_stands`.
- To the right: "proper right turns when you put your left foot forward, then hook your
  right and rotate in place" (2026-12-06); "Yes you change weight" (on the hook, 2026-12-06).
- "Cadenzia turn to the right.. it's usually with travel, you travel , then you hook you
  don't really do it in place." (2026-12-13)
  **Reading:** the right turn is entered from walking: steps that travel, then the hook
  behind with weight, then the turn. The later statement holds over "rotate in place".
  **Held by:** the figure's `lead_in: walk_in` (its clip walks two steps first) and a
  walking step before the hook. That it reads as travel: by eye only.

### Forward ochos

- "start going to the cross; end with TA close (LF free, left side)" (the notes' starred rule)
  **Held by:** the `preceded_by` and `followed_by` rules in `drills.yaml`.
- "There are two versions, one is he just shifts weight, one more common is he steps to side
  but doesn't collect then changes weight and again doesn't collect just slighly lifts the
  ball of foot." (2026-12-07)
- "Forward ochos are still escaping you. Again the guy STEPS to the side" (2026-12-13)
  **Reading:** he steps to the side with her ochos. Whether the other foot comes in
  between (2026-12-12: "collect the other") or stays out (2026-12-07): the later statement
  is followed, he collects. In parallel system his free foot is on the side away from
  her step, so his side step goes the other way to hers; to step WITH her he would stand
  on the other foot (cross system).
- Asked which it is: "Parallel, step every ocho" (2026-12-13)
  **Reading:** parallel system, and a side step of his with every one of her four ochos,
  also where it takes him away from her. So since later that day: left, right, left,
  right, 12 cm out each time, the last three also back (18, 18, 28 cm), and he turns 35
  degrees to his right and 25 to his left to carry her across. He ends 22 cm behind where
  he began and she has come forward with him. That he gives ground, and the sizes, are a
  guess (SOLVER 20.9). Sized up later that day ("they BOTH don't do enough"): 14 to 18 cm
  out, 24 to 32 back, 40 degrees to his right and 30 to his left; see "Both partners move
  fully".
  **Held by:** `test_the_leader_steps_to_the_side_in_the_forward_ochos` (a side step with
  each of her four, the opposite foot to hers, feet apart at every landing, shoes apart);
  see also "The leader moves".
- "but the gusto looks better" (2026-12-16, on release 5, the second half of the sentence
  quoted under the zigzag below)
  **Reading:** approval of the larger ochos of 2026-12-14 ("Both partners move fully"). The
  sizes are still guesses, three quarters of the lesson's.

### Back ochos, and the zigzag (travelling back ochos)

- "start QQ on the diagonal (LF); end with check, RF outside partner, to cross" (the notes'
  starred rule; "The instructions are for me - the lead.", 2026-12-06)
  **Held by:** the `followed_by` rule (the cruzada follows). **The two quicks are not
  followed:** asked on 2026-12-13 whether the zigzag's first two ochos are quick, the owner
  said "All slows". The later statement holds.
- "I step out: L step left, then right, not straight forward." (2026-12-06)
- "ochos don't look like ochos. She is just walking back. None of them look like ochos"
  (2026-12-10)
- "Zigzag ochos - the follow is not ocking for some reason ochos are infinity simbols she
  needs to travel and turn he pushes her and guides her" (2026-12-13)
  **Reading:** her feet draw a figure eight as the couple travels: before each back step
  her hips turn well past square (not the small turn of a walk), and his steps, out to the
  side and forward, are what move her. Her hips turn 65 to 75 degrees to either side (60
  before), 135 to 140 between two steps. That much turn did not fit a quick in the solver,
  so each ocho was written as a slow; SOLVER 20.8 item 1 then made the turn fit a quick.
- Asked whether the first two are quick: "All slows" (2026-12-13)
  **Reading:** each of the zigzag's four ochos takes a slow, eight counts.
  **Held by:** `test_the_zigzag_turns_her_hips_past_a_quarter_between_steps` (the turns and
  the counts); checks 6, 15 and 17. That it reads as an eight: by eye only.
- "So for traveling ochos the LEAD goes forward with zigzag not the follow. but the gusto
  looks better" (2026-12-16, on release 5)
  **Reading:** ochos that travel are the zigzag: he walks forward, stepping out to either
  side, and she goes backward. The clip where she travels forward and he backs away
  (`travelling_forward_ochos`) is not a figure he knows. It was written from a reading of
  "both ochos. forward backward, in zigzag in place, left right" as four forms, and its own
  note called his walking backward a guess. Hidden from the app that day.
  **The lesson agrees** (the ochos that walk, in a lesson on ochos of the channel the
  teacher recommended; video read 2026-12-16): he walks forward along the line of dance,
  on the diagonal and round her, with more power than a walk; she goes backward, all but
  crossing behind herself. His feet land about a third of his height apart seen from the
  side (about 60 cm; ours 37 to 57). The sideways part cannot be measured from that side;
  from behind, once, his feet land plainly wider than his hips. None of the five ocho
  lessons read has forward ochos travelling with him walking backward.
  **His zigzag as written, measured, not changed:** his second and third steps land 32 and
  49 cm to the side of the other foot and 27 and 29 cm ahead of it; his hips swing 29 cm
  one way and 47 the other (hers 50 and 38).
  **Not followed, and open:** the lesson walks these ochos in cross system (he changes
  weight alone first, then steps on the same foot as she does); ours are parallel. The
  notes' "start QQ on the diagonal (LF)" may be that change of weight. For the owner or
  the teacher.
  **Held by:** `travelling_forward_ochos` has `hidden: true`;
  `test_a_hidden_figure_is_kept_out_of_the_app_and_of_sequences`,
  `test_anim_render_skips_a_hidden_figure_unless_named`.

### Molinetes

- "I hook them, turn, then" [steps out if he hooked the right; continues and collects if the
  left] (2026-12-06); "Molinette only one hook"; "molinette you end pretty much in line of
  dance" (2026-12-06)
- "Right hook mulinette ends with left foot going at about 30deg angle to give follower a
  chance/space to untangle"; "Reaches 30 takes weight then we move with partner to collect."
  (2026-12-07)
- "Molinette starts with crusada-like thing, it should be in paper." (2026-12-07)
- "The molinettes are physically impossible" (2026-12-10)
- Asked what his feet do: "He pivots and eventually transfers weight." Asked where and how
  often: "Once, near the end". (2026-12-12)
- "Milinettes - there needs to be a hook.. let's travel then do molinette too, imagine almost
  a crusada." (2026-12-13)
  **Reading:** the molinete is entered from travel; his entry is like the cruzada's (a step
  forward, the other foot brought up to it) but the foot hooks behind instead of closing
  and takes the weight; he turns half round on both feet, which undoes the hook, and the
  rest on one foot; one hook only, one more change of weight near the end. The hook was
  taken out on 2026-12-10 from a lesson; the owner has now asked for it twice, so it is in.
  **Held by:** `test_the_molinete_has_one_hook_and_his_shoes_stay_apart` (one hook with
  weight after a walk, half a turn on both feet, his own shoes never meeting: check 7c).
  That it reads as a hook: by eye only.
- "Better better. Milinettes the follow still has to travel more" (2026-12-14, on the app)
  **Reading:** her path round him in both molinetes has to be visibly larger: a larger
  circle, longer steps. Ours: her feet land 36 cm from his pelvis, 30 cm apart, and her
  pelvis travels 240 cm in the turn; the lessons: 55 to 60 cm from his standing foot, 53 to
  70 cm apart. In the content since 2026-12-14 (SOLVER 20.11, item 5; a branch, not yet in
  the app: its bake does not pass the release gate, items 9 to 11): the embrace opens 10 cm
  and her hips go 9 cm further out through the turn. Right molinete: her feet land 52 cm
  from his pelvis, 42 apart, her pelvis travels 316 cm (were 37, 31 and 237). Left: 48, 36
  and 345 (35, 26 and 257).
  **Held by:** `test_her_circle_is_the_lessons` (at least 50 cm, 42 cm and 300 cm) for the
  right molinete; for the left it is marked as expected to fail (eight steps round a leader
  who stays in one place).

### Tango close, and with a turn

- "The tango close is super fast and rushed." (2026-12-12): see Flow and timing.
- "Now that I think of it may be I recall tango close turn, I don't recall is there a video."
  "Yes, roughly that" (2026-12-12); "Tango close with turn eh idk." (2026-12-13)
  **Reading:** not a figure the owner stands behind. `resolution_turn_left` is hidden from
  the app until the teacher has been asked.
  **Held by:** the figure's `hidden: true`;
  `test_a_hidden_figure_is_kept_out_of_the_app_and_of_sequences`.

### Sequences

- "may be it looks better in full exercises should I look there?" (2026-12-13)
  **Answer:** no: a sequence plays the same solved motion as the figures in it. A figure
  that is wrong alone is wrong in the exercise. What an exercise adds is what comes before
  a figure: the turns that should start from travel (the molinetes, the cadencia turn to
  the right) now show a walk first in their own clips.
- Asked whether to add a sequence that travels into the turns (walks, molinete to the right,
  walks, cadencia turn to the right, resolution): "Yes, add it" (2026-12-13)
  **Held by:** `turns1` in `drills.yaml` (32 counts; `tango choreo check`, and every solver
  check on it as on the other sequences).
- "swithc between cadenzia and walks in - only 2 cadenzias plz" (2026-12-06)
  **Held by:** seq2's items.

### The embrace in the owner's own lesson (unverified, by eye, 2026-12-19)

From a recording of the owner dancing with the teacher (kept locally). Embrace, hands and
posture only: the owner says the dancing was not good and does not remember the figures.

- "its more like 'imagine holding a cup' rather than interlocked hands." (the owner, of
  the joined hands, 2026-12-19)
  **Reading:** the joined hands are a small bundle at her chin, a hand's width from his
  jaw, elbows down; her hand folded over the edge of his, no fingers between fingers and
  no flat palms. SOLVER 20.13 item 25 (to build).
- Her left hand is on his back, flat on his right shoulder blade with the fingers toward
  his spine, her forearm over the top of his shoulder. It slides sideways across his back
  as the embrace closes and opens and keeps its direction. SOLVER 20.13 item 23, step 10
  (to build). This differs from the ocho lesson's open embrace (her hand on his upper
  arm), which the four ochos keep.
- **For the owner:** the hands at her chin against "about her eye level" above; her elbow
  at the top of his shoulder against "elbow down".
