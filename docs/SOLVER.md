# Motion solver design

Design for the procedural animation of the couple (SPEC section 9). The solver turns expanded step data
into poses for two dancers at any moment in time. It is pure Python and numpy; Blender only bakes the
result onto a rig. All numbers below are starting defaults, kept in `choreo/motion.yaml`, to be tuned
during review.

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

- `anim/solve.py`, `anim/curves.py`, `anim/embrace.py`: tested in CI without Blender.
- `anim/blender/rig_setup.py`: builds control bones and constraints on the two characters, writes
  `rig_metrics.json` (leg length, hip width, foot length, heel height, shoulder height, arm length).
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
  u = 0, 2, 4, 5, 6. Call the landing time of step *i* `L[i]`.
- **Preparation window** of step *i* is `[L[i−1], L[i]]`, length `w` = 1 (after a quick) or 2 (after a
  slow). All motion toward a landing happens inside its window. The first step prepares during the
  count before the sequence starts.
- **Foot origin is the ball of the foot.** A foot pose is (position of the ball, yaw, pitch, contact).
  Pivots are then pure yaw changes with the position fixed.
- **Side sign** σ = +1 for a left foot, −1 for a right foot.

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
| side | 0 | σ · 0.45 |
| close, change | 0 | 0 |
| cross front | +0.10 | −σ · 0.20 |
| cross behind | −0.10 | −σ · 0.20 |
| hold, pivot, brush | no landing | |

`stride` = 0.55 for a slow, 0.40 for a quick, scaled by leg length / 0.90. The collected position is the
standing ball plus 0.10 sideways toward the moving foot's own side.

## 4. Solving one dancer

State carried from step to step: pose of each foot, which foot bears weight, hips heading θh.

### 4.1 Landing targets

For step *i* with a landing:

1. θh at landing = previous θh + pivot degrees + turn.
2. target ball position = standing ball + R(θh) · (collected offset + place).
3. target foot yaw = θh + σ · 8° turnout.

### 4.2 Standing foot

Fixed position, always. Yaw is fixed except during a pivot, when it rotates by the pivot angle with a
smoothstep over the pivot interval `[L[i−1] + 0.20, L[i−1] + 0.60·w]`, heel raised 1 cm. The free foot
stays collected and is carried around the standing ball during the pivot.

### 4.3 Moving foot

Normalised time in the window `s = (u − L[i−1]) / w`. Waypoints:

| phase | after a slow (w = 2) | after a quick (w = 1) | what happens |
|---|---|---|---|
| release | 0 → 0.25 | 0 → 0.15 | foot stays where it was; heel peels up to 35° as the hips leave |
| collect | 0.25 → 0.60 | 0.15 → 0.50 | ball travels to the collected position |
| reach | 0.60 → 1 | 0.50 → 1 | ball travels to the target, arriving exactly at s = 1 |

- Horizontal path: a Catmull-Rom curve through start, collected and target; progress along each segment
  follows a minimum-jerk curve `10τ³ − 15τ⁴ + 6τ⁵`, so velocity is zero at release and at landing.
- `cross` skips the collect waypoint and curves directly around the standing foot.
- `close` and `change` end at the collected position.
- `brush` goes to the collected position, touches, and returns or continues with no weight.
- Height: the ball lifts at most 2 cm mid-segment (tango keeps the feet near the floor); 0 for brush.
- Pitch returns to flat over the last 20% of the reach. Back steps reach toe first: pitch −10° until
  landing, heel lowers during the weight transfer.
- Contact flag is true from `L[i]` until the foot's next release ends.
- **Replace (added with C1).** When a step's target is within 3 cm of where the moving foot already
  stands, the foot does not release, collect or reach: it stays planted (contact stays true) and only
  the weight moves, as in 4.4. This is how rock steps are written (cadencia, hesitation): the rock is a
  short `fwd` with an explicit `place`, and the step back onto the other foot is a `back` whose `place`
  is the same length with the opposite sign.

### 4.4 Hips (pelvis)

- Support point of a foot = its ball moved 4 cm back along the foot.
- Horizontal position = blend from the old support point to the new one with weight
  `ω(u) = smoothstep(L[i] − 0.35·w, L[i] + 0.20, u)`. At the landing instant the body is a little past
  half way and settles over the new foot just after the count.
- `weight: none` steps leave ω at 0.
- Height = `min(0.96 · leg, h_reach) − lower`, where `h_reach` is the greatest height at which both
  hip-to-ankle distances stay within 0.995 · leg. Smooth it with a 0.15-count low-pass so it never snaps.
- Yaw = θh(u): the step's `turn` is applied with a smoothstep across the whole window; pivots as in 4.2.

### 4.5 Chest, head

- Chest yaw aims at the partner's chest centre, limited to ±45° from the hips. Dissociation in ochos and
  the molinete comes out of this rule: the hips pivot, the chest stays with the partner.
- The twist is spread evenly over the spine bones.
- Head yaw = chest yaw + offset (leader +20°, follower −25°), tunable.

### 4.6 Legs and feet on the rig

Two-bone IK from hip joint to ankle. The ankle position follows from the ball position, foot length,
heel height and pitch. Knee pole target lies ahead of the knee along the foot's yaw, so knees track the
toes. The follower's heel height comes from `rig_metrics.json`.

## 5. Solving the couple

Solving each dancer alone lets small errors accumulate until the embrace breaks. So:

1. **The leader is solved first and is authoritative.**
2. For each follower landing, compute where her support point must be for her chest to sit at the
   embrace target at `L[i] + 0.20`:
   `leader chest position + R(leader chest yaw) · (0.35 forward, side offset)`.
   Side offset: `inside` 0, `outside-right` −0.20, `outside-left` +0.20 (the leader's body shifted so he
   steps outside her on that side; **verify the sign convention with the teacher's usage**).
   **Lane changes belong to the leader (added with C1).** When `partner_side` on a leader step differs
   from the step before and the step has no explicit `place`, the leader's own landing is shifted
   sideways by the change in side offset with the sign reversed (inside → `outside-right`: +0.20, to
   his left; back inside: −0.20). The follower keeps walking straight. Without this the follower would
   be dragged sideways to satisfy the embrace target, which is not how outside partner is danced.
3. Her nominal target from her own step data (section 4.1) is then moved to that required position.
   The size of this correction is recorded per step.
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
- Each figure is also solved alone as a loop for the Glossary and L0, bracketed by neutral.

## 7. Output

`poses.json`: for each sample (30 per count) and each dancer: pelvis position, yaw and height; chest yaw;
head yaw; both feet (ball position, yaw, pitch, contact); both hand targets and elbow poles.

`<name>.steps.json`: per step: landing time `u`, figure id, role footwork, `verified` flag, and the
follower correction size.

glTF time uses 1 second per count at 30 fps; the app converts.

## 8. Tests (pure maths, run in CI)

1. **Landing:** at `u = L[i]` the moving ball is within 1 mm of its target.
2. **No sliding:** while a foot is in contact its ball position is constant within 1 mm, and its yaw is
   constant outside pivot intervals.
3. **Reach:** hip-to-ankle distance never exceeds the leg length, for both legs, at every sample.
4. **Weight:** at `L[i] + 0.20` the pelvis is within 3 cm of the new support point.
5. **Embrace:** chest-to-chest distance stays within 0.25–0.50 m; each chest faces the other within 45°.
6. **Smoothness:** no positional jump between samples beyond the limit implied by a 3 m/s maximum.
7. **Clearance:** no ball comes within 6 cm of a planted foot of the partner (warning, not failure).
8. **Determinism:** identical input gives byte-identical `poses.json`.
9. **Golden cases:** four forward walks move the pelvis 4 × stride along the line of dance; a
   resolution (QQS) ends collected; a 180° pivot changes heading by π with the ball fixed; a baldosa
   returns to its starting point within 5 cm.
10. **Inconsistent input:** deliberately mismatched follower footwork raises the validation error of section 5, step 4.

## 9. Known limits and tuning order

The model gets feet, weight, frame and timing right. It does not model sway, breathing, musical
expression or the follower's free-leg styling, so first results will look mechanical. Tune in this order
while watching preview renders: timing splits (4.3) → weight curve (4.4) → hip height → chest limit →
embrace points. Change `motion.yaml`, not code. If a figure cannot be made to read correctly with
parameters alone, that is a design problem: stop and escalate per the plan.
