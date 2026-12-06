# Motion solver design

Design for the procedural animation of the couple (SPEC section 9). The solver turns expanded step data
into poses for two dancers at any moment in time. It is pure Python and numpy; Blender only bakes the
result onto a rig. All numbers below are starting defaults, kept in `choreo/motion.yaml`, to be tuned
during review.

Lines marked **[changed]** were decided on 2026-12-05 after the first measurements of the C1 figures
(hip drop, speeds, lanes, loops). The numbers they were decided on are in section 10.

## 1. Pipeline

```
figures.yaml + drills.yaml
   │ expand (choreo loader: explicit steps for both roles)
   ▼
solve.py  (pure maths, no Blender)        rig_metrics.json (measured from the rig)
   │ pose(u) sampled at 30 samples per count      │
   ▼                                              │
poses.json ───────────────────────────────────────┘
   │ blender -b couple.blend -P bake.py -- poses.json out.glb
   ▼
out/anim/<name>.glb + <name>.steps.json   →  three.js playback
```

- **[changed]** The solver lives in the package, `src/tango_sergeant/anim/` (`params.py`, `curves.py`,
  `solve.py`, `pose.py`, `checks.py`, `output.py`): importable and tested in CI without Blender.
- `anim/blender/rig_setup.py` (top level, P7): builds control bones and constraints on the two
  characters, writes `rig_metrics.json` (leg length, hip width, foot length, heel height, shoulder
  height, arm length).
- `anim/blender/bake.py`: reads `poses.json`, keys the controls, bakes to plain bone rotations
  (visual keying, constraints removed, since glTF carries no IK), exports glTF. It must not import the
  `tango_sergeant` package: Blender ships its own Python.
- `tango anim preview` renders the baked result from three cameras to mp4.

## 2. Conventions

- **Space:** metres, floor is the XY plane, Z up. Line of dance starts along +Y.
- **Heading** θ of a body or foot: forward = (cos θ, sin θ), left = (−sin θ, cos θ).
- **Animation time** `u` is measured in counts. Integer `u` is exactly on a count. The app maps audio
  time to `u` through `beats.json`: `u = i + (t − b[i]) / (b[i+1] − b[i])`.
- **A step lands on the first count of its duration.** "S S Q Q S" starting at count 0 lands at
  u = 0, 2, 4, 5, 6. Call the landing time of step *i* `L[i]` and its own duration `c[i]` (2 for a
  slow, 1 for a quick).
- **Preparation window** of step *i* is `[L[i−1], L[i]]`, length `w` = 1 (after a quick) or 2 (after a
  slow). All motion toward a landing happens inside its window.
  **[changed]** The first step always has a window of 2 counts, `[−2, 0]`: standing in neutral counts
  as a slow. (With 1 count the first walk moved the pelvis at 3 m/s at the fastest tempo.)
- **Foot origin is the ball of the foot.** A foot pose is (position of the ball, yaw, pitch, contact).
  Pivots are then pure yaw changes with the position fixed.
- **[changed] Pitch** is measured from the shoe's rest angle (`asin(heel_height / ball_to_heel)`: the
  follower's heel already tilts her foot). Pitch 0 is the foot standing in its shoe; **negative pitch
  raises the heel**, turning about the ball. "Heel rise" below is −pitch.
- **Side sign** σ = +1 for a left foot, −1 for a right foot.
- **[changed] Couple scale** `k = min(leader leg, follower leg) / reference_leg` (0.84 / 0.90 with
  the default bodies). The couple moves together, so both dancers use the same step lengths, set by
  the shorter legs.

## 3. Input per step, per role

```yaml
foot: LF | RF | none
action: fwd | back | side | close | cross | pivot | hold | brush | change
weight: transfer | none
place: {x: , y: }        # optional override, metres: x forward, y to the mover's left
turn: 0                  # degrees the hips rotate during this step's window, positive = left
pivot: {degrees: 180}    # optional, on the standing foot, before the reach
cross: front | behind    # for action cross
partner_side: inside | outside-right | outside-left
lower: 0.0               # extra knee bend in metres, held until changed
```

Default `place`, relative to the collected position of the moving foot (beside the standing ankle),
in the mover's heading at landing:

| action | x | y |
|---|---|---|
| fwd | +stride | 0 |
| back | −stride | 0 |
| side | 0 | σ · side |
| close, change | 0 | 0 |
| cross front | +0.10 | −σ · 0.20 |
| cross behind | −0.10 | −σ · 0.20 |
| hold, pivot, brush | no landing | |

**[changed]** `stride` = k · 0.55 for a slow, k · 0.40 for a quick; `side` = k · 0.45, with the couple
scale k of section 2 for both dancers (was: each dancer's own leg, which gave every follower walk a
3.7 cm correction). An explicit `place` is never scaled. The collected position is the standing ball
plus 0.10 sideways toward the moving foot's own side.

**[changed]** `dir` on a step is for people (calls, footwork sheet). The solver ignores it: a side
step goes to the moving foot's own side, and anything else needs `place`.

## 4. Solving one dancer

State carried from step to step: pose of each foot, which foot bears weight, hips heading θh.

### 4.1 Landing targets

For step *i* with a landing:

1. θh at landing = previous θh + pivot degrees + turn.
2. target ball position = standing ball + R(θh) · (collected offset + place).
3. target foot yaw = θh + σ · 8° turnout.

**[changed]** "Standing ball" here, and for the collected position, means the standing foot's
**support point moved 4 cm forward along the foot**. For every foot but one that is the ball itself.
For a foot standing in a tight cross (section 5) it is the point level with the foot it crossed, so
the step out of a cross is measured as if the feet stood side by side: the body left the cross where
it entered it, and the next step is as long as any other. (Measured from the real ball, the
follower's back step after the cruzada landed 0.10 m toward the leader.) The crossed foot itself
does not move until its own next step.

### 4.2 Standing foot

Fixed position of the ball, always. Yaw is fixed except during a pivot, when it rotates by the pivot
angle with a smoothstep over the pivot interval, heel raised 1 cm.
The free foot stays collected and is carried around the standing ball during the pivot.

**[changed] Pivot interval** = `[L[i−1] + 0.30·w, L[i−1] + 0.70·w]`, both ends fractions of the
window (was `L[i−1] + 0.20` counts to `0.60·w`, which began turning the foot while the body was
still arriving on it). The body arrives at `0.40·w` and leaves at `0.60·w` (4.4), so the pivot
starts with 96% of the weight in and ends with 4% gone; a quick still has 0.4 counts to turn.

**[changed] A pivot is danced on the ball.** The support point of a pivoting foot moves from 4 cm
behind the ball onto the ball itself, with a smoothstep from the start of the window to the start of
the pivot interval, and stays on the ball until that foot next lands. The pelvis then does not swing
round the ball as the foot turns, and the embrace target does not depend on which way the foot
faces: a follower landing that pivots in the next window is placed with its ball under the required
pelvis position (section 5), not 4 cm ahead of it. (With the offset kept, a 180° pivot moved her
8 cm off the target unseen.) A tight-cross support point (section 5) is not changed by this.
**[changed]** The heel of a planted foot rises when the hips leave it behind (4.7); the ball stays.

### 4.3 Moving foot

Normalised time in the window `s = (u − L[i−1]) / w`. **[changed]** Two phases, the same after a
slow and after a quick:

| phase | s | what happens |
|---|---|---|
| release | 0 → 0.10 | the ball stays where it was, in contact; any pitch left from its landing returns to 0 |
| travel | 0.10 → 1 | one motion through the collected position to the target, arriving exactly at s = 1 |

- **[changed] One motion, no stop at the collected position.** The path is a Catmull-Rom curve
  through start, collected and target, parametrised by chord length, and the distance travelled along
  it is `minjerk(τ)` with `minjerk(τ) = 10τ³ − 15τ⁴ + 6τ⁵` and τ running once over the whole travel
  phase. Velocity is zero at release and at landing only. (Two separate motions made the foot stop
  beside the ankle and peak at 4.3–5.6 m/s.) When the foot starts collected there is one segment.
- The release is short because the foot must be coming in while the body finishes arriving (4.4);
  a foot left planted until the body has fully arrived is what stretched the legs.
- `cross` skips the collect waypoint and curves directly around the standing foot.
- `close` and `change` end at the collected position.
- **[changed]** `brush` is, for now, exactly this: the free foot travels to the collected position
  with the ball on the floor (no lift), heel carried as in a normal travel, arrives on the count,
  takes no weight and stays there; the next step starts from collected. From collected it does
  nothing. `place` on a brush is an error. A brush that goes out and comes back (the side brush of
  C2) will be defined with that figure, not guessed here.
- **[changed] Hold with the free foot out.** A dancer does not wait in an open stride. When a
  dancer's step is a `hold` (a hold step, a `hold:` item, or no step for that role) and the free foot
  is not collected, the foot closes without weight in that hold's window, landing on the hold's
  count. This is the same weightless close as at the end of the content (section 6) and is not a
  called step. A pose held with the leg out would need a field of its own; none exists yet.
- **[changed]** `turn` and `pivot` on a `hold` are validation errors. A pivot has its own action,
  and turning the hips over two planted feet is not defined: say so here when a figure needs it.
- Height: the ball lifts at most 2 cm in each segment and touches down at the collected position
  (tango keeps the feet near the floor); 0 for brush.
- **[changed] Pitch of a carried foot:** the heel rises to `peel` (20°) by the time the foot reaches
  the collected position (over the first 30% of the travel when it starts collected) and returns to
  the landing pitch over the last 20% of the travel. The 35° peel during the release is gone: a foot
  behind the hips gets its heel rise from 4.7, and a foot in front of the hips (the front foot after a
  back step) must stay flat, because raising its heel pushes the ankle further away.
- Back steps reach toe first: landing pitch −10°, the heel lowers over 0.20 counts after the landing.
- Contact flag is true from `L[i]` until the foot's next release ends.
- **Replace (added with C1).** When a step's target is within 3 cm of where the moving foot already
  stands, the foot does not release or travel: it stays planted (contact stays true) and only
  the weight moves, as in 4.4. This is how rock steps are written (cadencia, hesitation): the rock is a
  short `fwd` with an explicit `place`, and the step back onto the other foot is a `back` whose `place`
  is the same length with the opposite sign.

### 4.4 Hips (pelvis)

- Support point of a foot = its ball moved 4 cm back along the foot, using the foot's current yaw.
  **[changed]** Exceptions: a pivoting foot (4.2: the ball itself) and a tight cross (section 5).
- **[changed]** Horizontal position = blend from the old support point to the new one with weight
  `ω(u) = smoothstep(L[i] − 0.40·w, L[i] + 0.40·c[i], u)`: the transfer starts 40% of the preparation
  window before the landing and ends 40% of the step's own duration after it. A slow after a slow
  travels from 0.8 counts before the count to 0.8 after, is half way at the landing, and rests for 0.4
  counts between steps. (Was `L − 0.35·w` to `L + 0.20`: the body was 87% across before the new foot
  touched the floor, which no leg can follow, and crossed in 0.55 counts.)
- `weight: none` steps leave ω at 0.
- **[changed]** Height = `min(stand − lower, h_reach)` (was written `min(stand, h_reach) − lower`,
  which subtracted `lower` twice once the heel rise of 4.7 aimed at `stand − lower`). `stand` = ankle
  height at rest + 0.96 · leg; `lower` is held until a step changes it; `h_reach` is the greatest
  height at which both hip-to-ankle distances stay within 0.995 · leg, with the ankles where 4.6 and
  4.7 put them. Smooth it with a 0.15-count low-pass that never rises above
  its input.
- Yaw = θh(u): the step's `turn` is applied with a smoothstep across the whole window; pivots as in 4.2.

### 4.5 Chest, head

- The chest sits over the pelvis (no lean yet). **[changed]** Chest yaw is computed after both
  dancers' pelvis paths are known: it aims at the partner's chest centre, limited to ±45° from the
  hips. Dissociation in ochos and the molinete comes out of this rule: the hips pivot, the chest stays
  with the partner. Outside partner the leader's chest turns about 30° toward her; that is intended.
- The twist is spread evenly over the spine bones.
- Head yaw = chest yaw + offset (leader +20°, follower −25°), tunable.

### 4.6 Legs and feet on the rig

Two-bone IK from hip joint to ankle. Knee pole target lies ahead of the knee along the foot's yaw, so
knees track the toes. The follower's heel height comes from `rig_metrics.json`.

**[changed]** Ankle from the ball, in the foot's own vertical plane (forward along the foot's yaw,
up), with `d` = `ball_to_ankle`, `a` = `ankle_height` (both measured on the flat foot) and
`α = rest angle − pitch`:

```
forward = −d · cos α + a · sin α
up      =  d · sin α + a · cos α
```

As the heel rises the ankle moves up **and forward over the ball** (with the foot vertical it is `a`
ahead of the ball). The first implementation had `− a · sin α`, which moves the ankle backward and
alone accounts for about 4 cm of the measured hip drop.

### 4.7 Heel rise **[changed, new]**

A planted or carried foot that the hips have left behind points: its heel rises, about the ball, as
far as the leg needs. This is the trailing foot of a tango walk, and it is what keeps the hips level.

For each foot at each sample, after the pelvis path is known (the pelvis does not depend on pitch, so
there is no circularity):

1. `scripted` = the heel rise from 4.2/4.3 (pivot, carry, toe-first landing).
2. `allowed` = `max_sole − rest angle` (the sole never passes 75° to the floor: 67° of rise for the
   leader, 51° for the follower in heels), multiplied by `smoothstep(0, 0.10, b)`, where `b` is how
   far the foot's flat ankle lies behind its hip joint, measured along the foot's own direction. A
   foot whose ankle is ahead of the hip gets no heel rise from this rule.
3. Heel rise = the smallest value in `[scripted, max(scripted, allowed)]` at which the hip-to-ankle
   distance is within 0.995 · leg with the hips at `stand − lower`; if there is none, the value in
   that range that allows the greatest hip height. The hips then lower by the rest (4.4).

The ball does not move, so test 2 (no sliding) is untouched. The rule is continuous in time: it
carries from the standing foot into the release and the travel with no handover.

## 5. Solving the couple

Solving each dancer alone lets small errors accumulate until the embrace breaks. So:

1. **The leader is solved first and is authoritative.**
2. For each follower landing that takes weight, compute where her pelvis must be when she has
   arrived, at `L[i] + 0.40·c[i]`:
   **[changed]** `leader pelvis position + R(leader hips yaw) · (0.35 forward, side offset)`.
   The frame is the leader's **hips**, not his chest: the chest aims at the partner (4.5), so using it
   here was circular.
   Side offset: `inside` 0, `outside-right` −0.20, `outside-left` +0.20 (the leader's body shifted so he
   steps outside her on that side; **verify the sign convention with the teacher's usage**).
   **Lane changes belong to the leader (added with C1).** When `partner_side` on a leader step differs
   from the step before and the step has no explicit `place`, the leader's own landing is shifted
   sideways by the change in side offset with the sign reversed (inside → `outside-right`: +0.20, to
   his left; back inside: −0.20). The follower keeps walking straight. Without this the follower would
   be dragged sideways to satisfy the embrace target, which is not how outside partner is danced.
   **[changed]** The shift applies to the leader's travelling steps only: `fwd`, `back`, `side`.
   `close`, `change` and `cross` always land where section 3 puts them. When the lane changes on such
   a step the follower's own step has to absorb it, and her correction (item 4) says whether her
   footwork does. In the cruzada it does: the leader closes, her cross moves her 0.20 back in front
   of him.
3. Her nominal target from her own step data (section 4.1) is then moved so that her support point
   is at that required position. The size of this correction is recorded per step.
   **[changed] Tight cross.** A `cross` that lands with its ball within 0.20 m of the standing ball
   locks the feet, and the body does not travel forward or back onto it: the pelvis moves sideways
   only. The crossed foot's support point is its usual one moved along the hips heading until it is
   level with the standing foot's support point (cross front with the default place: 0.14 behind the
   ball instead of 0.04), and it stays that until the foot next moves. The correction then moves the
   crossed foot sideways only; it keeps its own forward offset. Cross front stays at x = +0.10: it is
   what makes the cross visible, and with this rule it costs no correction. Applies to both roles.
4. **Validation:** a correction above 0.15 m is an error naming the figure and step: the two roles'
   footwork do not describe the same movement. This is how inconsistent YAML is caught.

### Embrace

Arm IK targets are fixed points in the partner's frames, defined in `choreo/motion.yaml`:

| hand | target |
|---|---|
| leader right | follower's back, below her right shoulder blade |
| follower left | back of the leader's right upper arm |
| leader left, follower right | a shared point: from the leader's chest 0.25 forward, 0.45 left, at the follower's eye height minus 0.10 |

Elbow pole targets point outward and slightly down. If a target is out of reach the hand goes as far as
it can and the frame error is logged; over 5 cm for more than 0.25 counts is a validation warning.

## 6. Sequences and looping

- A drill is solved as one continuous sequence, so transitions between figures are real motion.
- The sequence starts from neutral: feet collected, weight on the foot that does not move first, partners
  in embrace, facing line of dance (follower backing it).
- Each drill must be back in neutral with the same free foot as at the start before it repeats. Where
  the padded sequence has spare counts the content ends with a `change` (seq1). Where it ends exactly
  on a phrase with the other foot free (seq2), the solver adds one `change` on the first slow of the
  rest phrase between repetitions (SPEC section 10); content does not pad a whole phrase for it.
  The app can then repeat the clip, applying the end-of-clip root transform once per repetition so the
  couple keeps travelling.
- **[changed] Free foot left out.** When the weight is right but the free foot is not collected
  (seq1b ends with a walk), the solver adds a `close` with `weight: none` for that dancer. It lands on
  the first count after the last content step's duration, which is in the padding when there is
  padding (seq1b: count 22, not 24) and otherwise on the first count of the rest. Nobody stands
  through padding in an open stride. It is not a called step.
- Each figure is also solved alone as a loop for the Glossary and L0, bracketed by neutral.
- **[changed] Figures that end outside partner** (walk_out, salida) **or with either dancer standing
  in a tight cross** (cruzada) cannot loop alone: the couple would have to jump back in line, or the
  crossed foot, which bears the weight, would have to slide back. A cross is undone by stepping out of
  it, never in place. Solved alone, such a figure is followed by an **exit**: the figure
  named in `loop_exit` for the leader's free foot (`LF: walk_in`, `RF: walk_in_right`), whose first
  step brings the leader back in line as in a drill. Exit steps are solved like any others, carry
  kind `exit` in `steps.json`, and the app shows them as what comes next, not as part of the figure.
  **[changed]** A figure that ends in a tight cross takes its exit from `loop_exit_cross` instead
  (`LF: resolution`): the step out of a cross is short, as in the content, where the cruzada is
  followed by the resolution's quick step. A slow walk out of the cross stretched the follower's
  crossed leg (hip drop 0.118 m). There is no fallback from `loop_exit_cross` to `loop_exit`.
  A figure that needs an exit and has none that fits its free foot is a solver error.
- **[changed] Clip range.** The clip is sampled from `u = −2` (the first step's preparation) to
  `u = total − 2`, where `total` = padded content (plus exit) + rest: 8 counts of rest for drills, 4
  for figures. The first preparation of the next repetition is the last two counts of the rest, so
  the clip repeats seamlessly. The rest must be at least 4 counts.

## 7. Output

`poses.json`: for each sample (30 per count) and each dancer: pelvis position, yaw and height; chest yaw;
head yaw; both feet (ball position, yaw, pitch, contact); both hand targets and elbow poles.

`<name>.steps.json`: per step: landing time `u`, figure id, kind (content, padding, exit, rest), role
footwork, `verified` flag, and the follower correction size.

glTF time uses 1 second per count at 30 fps; the app converts.

## 8. Tests (pure maths, run in CI)

1. **Landing:** at `u = L[i]` the moving ball is within 1 mm of its target.
2. **No sliding:** while a foot is in contact its ball position is constant within 1 mm, and its yaw is
   constant outside pivot intervals.
3. **Reach:** hip-to-ankle distance never exceeds the leg length, for both legs, at every sample.
4. **Weight:** **[changed]** at `L[i] + 0.40·c[i]` the pelvis is within 3 cm of the new support point.
5. **Embrace:** chest-to-chest distance stays within 0.25–0.50 m; each chest faces the other within 45°.
6. **Smoothness:** **[changed]** at 0.5 s per count (the fastest registered track) the pelvis and
   chest never exceed 2.5 m/s and the balls of the feet never exceed 4.0 m/s. (One limit of 3 m/s for
   everything was wrong: a foot covers two strides while the body covers one.)
7. **Clearance:** no ball comes within 6 cm of a planted foot of the partner (warning, not failure).
8. **Determinism:** identical input gives byte-identical `poses.json`.
9. **Golden cases:** four forward walks move the pelvis 4 × stride (the couple's stride, section 3)
   along the line of dance; a resolution (QQS) ends collected; a 180° pivot changes heading by π with
   the ball fixed; a baldosa returns to its starting point within 5 cm.
10. **Inconsistent input:** deliberately mismatched follower footwork raises the validation error of section 5, step 4.
11. **Hip drop [changed, new]:** standing hip height minus the lowest, per role, with the default
    bodies and parameters: at most 0.02 m for the leader in `walk_in`; at most 0.09 m for either role
    in every C1 figure and drill.
12. **Loop [changed, new]:** every C1 figure solved alone (with its exit where it has one) and every
    drill ends in its starting pose within 1 cm after the loop transform.
13. **Corrections [changed, new]:** with the couple's stride and the tight-cross rule, the largest
    follower correction in the C1 content is at most 0.02 m.

## 9. Known limits and tuning order

The model gets feet, weight, frame and timing right. It does not model sway, breathing, musical
expression or the follower's free-leg styling, so first results will look mechanical. Tune in this order
while watching preview renders: timing splits (4.3) → weight curve (4.4) → hip height → chest limit →
embrace points. Change `motion.yaml`, not code. If a figure cannot be made to read correctly with
parameters alone, that is a design problem: stop and escalate per the plan.

**[changed]** Things known to need a look in the first renders (R1):

- **Knees.** `hips.stand` 0.96 means both knees are bent about 30° when standing. It is the slack
  that keeps the hips level; if it reads as a crouch, raise it and expect the follower's hip drop to
  grow by the same amount.
- **The follower lowers more than the leader** (about 7 cm against 0 to 4): her legs are shorter and
  her front foot stays flat on back steps. The skeleton has no pelvis rotation, which is how a dancer
  absorbs this. If it shows, the next step is contra-body rotation of the pelvis, not more heel.
- **The front foot after a back step** releases flat. A dancer lifts the toes and draws the heel.
- **Crossed feet** sit 10 cm apart with 8° of turnout each, toes converging: check the shoe meshes do
  not intersect; if they do, reduce the turnout of a crossed foot before widening the cross.
- **Chests have no lean** and sit over the pelvis: the embrace may look upright and far apart.
- **Quick side steps** move the pelvis at 2 m/s at the fastest tempo: the largest body speed left.

## 10. What the 2026-12-05 changes were decided on

Measured on the C1 content with the default bodies, at 0.5 s per count, with the changed rules
patched onto the first implementation (a design simulation, not the shipped code: expect small
differences).

| | as first built | with the changes |
|---|---|---|
| leader hip drop, walk_in | 0.253 m | 0.000 m |
| leader hip drop, worst (salida back step, baldosa) | 0.295 m | 0.044 m |
| follower hip drop, back walks | 0.084 m | 0.071 m |
| follower hip drop, forward steps (salida, baldosa) | 0.27 m | 0.071 m |
| pelvis speed, worst | 3.38 m/s | 2.02 m/s (quick side step) |
| ball speed, worst | 5.59 m/s | 3.38 m/s (resolution) |
| greatest heel rise used | 35° (scripted) | leader 67°, follower 50° |

Not simulated, decided by reasoning: the tight cross (the cruzada's 0.10 m correction is still there
in these runs), the exit figures (walk_out and salida still miss their loop by 0.20 m) and the early
weightless close (seq1b's follower stands through the padding 0.11 m low until it is in).

Sensitivity, for tuning: release 0.15 instead of 0.10 of the window adds about 1 cm of follower drop;
`hips.stand` 0.97 adds about 1 cm for everyone; scaling the stride by the leader's leg instead of the
shorter one adds about 2 cm for the follower; transfers ending 50% into the step instead of 40% take
about 2 cm off.
