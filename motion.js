// The 3D couple's motion (SPEC section 9): decoding `<name>.anim.json`, sampling it at an
// animation time `u` (in counts), and mapping the music's time onto `u`. No three.js here, so the
// Node tests can check it.
//
// Coordinates are the solver's and Blender's: metres, floor XY, Z up, line of dance +Y.

const QUANT = 32767;

/** The anim.json layout this code reads: ANIM_FORMAT in the bake, raised together. */
export const MOTION_FORMAT = 3;

/** The files are newer than the code running in this page: it has to reload. */
export class StaleApp extends Error {}

function decode(text, Type) {
  const bin = atob(text);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new Type(bytes.buffer);
}

/** The motion document, its arrays decoded. */
export function decodeAnim(doc) {
  if (doc.format > MOTION_FORMAT) throw new StaleApp(`motion format ${doc.format} is newer than this page`);
  if (doc.format !== MOTION_FORMAT) throw new Error(`unknown motion format ${doc.format}`);
  const roles = {};
  for (const [role, r] of Object.entries(doc.roles)) {
    roles[role] = {
      bones: r.bones,
      rot: decode(r.rot, Int16Array),
      pelvis: decode(r.pelvis, Float32Array),
      yaw: decode(r.yaw, Float32Array),
      feet: { LF: decode(r.feet.LF, Float32Array), RF: decode(r.feet.RF, Float32Array) },
      chest: decode(r.chest, Float32Array),
    };
  }
  const spc = doc.samples_per_count;
  return { spc, u0: doc.u0, frames: doc.frames, uEnd: doc.u0 + (doc.frames - 1) / spc, loop: doc.loop, roles };
}

/** The sample before `u` and the fraction to the next one; `u` is held inside the clip. */
export function frameAt(anim, u) {
  const x = (Math.min(Math.max(u, anim.u0), anim.uEnd) - anim.u0) * anim.spc;
  const i = Math.min(Math.floor(x), anim.frames - 2);
  return [i, x - i];
}

/** Bone `b`'s world rotation from its rest, [w, x, y, z], interpolated (normalised lerp). */
export function boneRotation(anim, role, b, i, f, out = [0, 0, 0, 0]) {
  const r = anim.roles[role];
  const n = r.bones.length;
  const a = (i * n + b) * 4;
  const c = a + n * 4;
  let len = 0;
  for (let k = 0; k < 4; k++) {
    out[k] = (r.rot[a + k] * (1 - f) + r.rot[c + k] * f) / QUANT;
    len += out[k] * out[k];
  }
  len = Math.sqrt(len) || 1;
  for (let k = 0; k < 4; k++) out[k] /= len;
  return out;
}

function lerp3(arr, i, f) {
  const a = i * 3;
  return [0, 1, 2].map((k) => arr[a + k] * (1 - f) + arr[a + 3 + k] * f);
}

function lerpAngle(a, b, f) {
  const d = Math.atan2(Math.sin(b - a), Math.cos(b - a));
  return a + d * f;
}

export const pelvisAt = (anim, role, i, f) => lerp3(anim.roles[role].pelvis, i, f);
export const yawAt = (anim, role, i, f) => {
  const y = anim.roles[role].yaw;
  return lerpAngle(y[i], y[i + 1], f);
};

/** A foot at sample i + f: ball position, yaw and whether it touches the floor. */
export function footAt(anim, role, foot, i, f) {
  const d = anim.roles[role].feet[foot];
  const a = i * 4;
  const b = a + 4;
  return {
    x: d[a] * (1 - f) + d[b] * f,
    y: d[a + 1] * (1 - f) + d[b + 1] * f,
    yaw: lerpAngle(d[a + 2], d[b + 2], f),
    contact: (f < 0.5 ? d[a + 3] : d[b + 3]) > 0.5,
  };
}

/**
 * The rigid floor transform after `rep` repetitions: the clip's end-to-start transform (rotate by
 * dyaw about the origin, then move by dx, dy) applied `rep` times, so the couple keeps travelling.
 */
export function loopPower(loop, rep) {
  let yaw = 0;
  let x = 0;
  let y = 0;
  for (let r = 0; r < rep; r++) {
    const c = Math.cos(loop.dyaw);
    const s = Math.sin(loop.dyaw);
    [x, y] = [c * x - s * y + loop.dx, s * x + c * y + loop.dy];
    yaw += loop.dyaw;
  }
  return { yaw, x, y };
}

/** Fractional count index at song time `t` on the beat grid (extrapolated past either end). */
export function countAt(beats, t) {
  const n = beats.length;
  if (n < 2) return 0;
  let lo = 0;
  let hi = n - 1;
  if (t <= beats[0]) return (t - beats[0]) / (beats[1] - beats[0]);
  if (t >= beats[hi]) return hi + (t - beats[hi]) / (beats[hi] - beats[hi - 1]);
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (beats[mid] <= t) lo = mid;
    else hi = mid;
  }
  return lo + (t - beats[lo]) / (beats[hi] - beats[lo]);
}

/**
 * Animation time in a built drill at song time `t`: `u` counts from the landing of the
 * repetition's first step (u = 0), so the picture follows the recording's real tempo. A
 * repetition takes over two counts before its first step, where its preparation starts. Half
 * time spends two beats on each count.
 */
export function drillU(timeline, t) {
  const per = timeline.drill.half_time ? 2 : 1;
  const starts = [];
  for (const e of timeline.events) {
    if (e.type === "step" && starts[e.rep] === undefined) starts[e.rep] = e.count;
  }
  const c = countAt(timeline.grid.beats, t);
  let rep = 0;
  starts.forEach((start, r) => {
    if (start !== undefined && c >= start - 2 * per) rep = r;
  });
  return { u: (c - (starts[rep] ?? 0)) / per, rep };
}

// The steps the couple dances (a figure's lead-in, the figure, its exit); not padding or rest.
const LED = new Set(["entry", "content", "exit"]);

/** Animation time of a figure looping on its own at `secondsPerCount`, `elapsed` seconds in. */
export function loopU(anim, elapsed, secondsPerCount) {
  const span = anim.uEnd - anim.u0;
  const x = elapsed / secondsPerCount;
  const rep = Math.floor(x / span);
  return { u: anim.u0 + (x - rep * span), rep };
}

/**
 * Footprints for the floor view: every landing in the current phrase (8 counts) up to `u`, and
 * where each dancer's feet are now. A landing that takes no weight is outlined.
 */
export function footprints(anim, steps, u) {
  const phrase = Math.floor(Math.max(u, 0) / 8) * 8;
  const prints = [];
  for (const s of steps) {
    if (s.u < phrase || s.u > u || !LED.has(s.kind)) continue;
    for (const role of ["leader", "follower"]) {
      const step = s[role];
      if (!step || step.action === "hold" || step.action === "pivot") continue; // no new print
      const [i, f] = frameAt(anim, s.u + 0.05);
      const at = footAt(anim, role, step.foot, i, f);
      const weighted = step.weight !== "none" && step.action !== "brush";
      prints.push({ role, foot: step.foot, ...at, weighted, now: false });
    }
  }
  const [i, f] = frameAt(anim, u);
  for (const role of ["leader", "follower"]) {
    const [px, py] = pelvisAt(anim, role, i, f);
    const feet = ["LF", "RF"].map((foot) => ({ foot, ...footAt(anim, role, foot, i, f) }));
    const d = feet.map((ft) => Math.hypot(ft.x - px, ft.y - py));
    feet.forEach((ft, k) => prints.push({ role, ...ft, weighted: d[k] <= d[1 - k], now: true }));
  }
  return prints;
}

/** The chest at sample i + f: the upper-spine point on the floor and the chest's facing. */
export function chestAt(anim, role, i, f) {
  const d = anim.roles[role].chest;
  const a = i * 3;
  const b = a + 3;
  return {
    x: d[a] * (1 - f) + d[b] * f,
    y: d[a + 1] * (1 - f) + d[b + 1] * f,
    yaw: lerpAngle(d[a + 2], d[b + 2], f),
  };
}

const STRIDE = 0.55; // a full (slow) stride, m: its lead arrow is FULL_ARROW long
const FULL_ARROW = 0.3;
const SHORT_ARROW = 0.1;


/**
 * The lead marks on the floor at `u` (SPEC 9, "Showing the lead"), under the leader's chest, in
 * his colour, from the start of a step's lead window to its landing: an arrow toward where his
 * body is about to go (its length in proportion, a full stride FULL_ARROW, never under
 * SHORT_ARROW); a short bar across his path for a step that leads by stopping (settle, stop); a
 * curved arrow for a led chest turn. `angle` is the arrow's or the bar's direction in the room.
 */
export function leadMarks(anim, steps, u) {
  const [i, f] = frameAt(anim, u);
  const chest = chestAt(anim, "leader", i, f);
  const marks = [];
  for (const s of steps) {
    const lead = s.lead;
    if (!lead || !LED.has(s.kind) || u < lead.from || u >= s.u) continue;
    const base = { x: chest.x, y: chest.y, step: s.step, figure: s.figure };
    if (lead.turn) {
      marks.push({ ...base, type: "turn", angle: chest.yaw, turn: (lead.turn * Math.PI) / 180 });
    } else if (lead.kind === "travel") {
      const distance = Math.hypot(lead.dx, lead.dy);
      const length = Math.max(SHORT_ARROW, (FULL_ARROW * distance) / STRIDE);
      marks.push({ ...base, type: "arrow", angle: Math.atan2(lead.dy, lead.dx), length });
    } else {
      marks.push({ ...base, type: "bar", angle: yawAt(anim, "leader", i, f) });
    }
  }
  return marks;
}

/**
 * Step-by-step (SPEC 9, item 1): two stops per step of the figure, the lead moment first
 * (`lead.at`: his body has begun to go, her foot has not arrived), then the landing.
 */
export function stepStops(steps) {
  const stops = [];
  steps.forEach((s, index) => {
    if (s.kind !== "content" && s.kind !== "entry") return;
    if (s.lead && s.lead.at < s.u) stops.push({ u: s.lead.at, index, at: "lead" });
    stops.push({ u: s.u, index, at: "land" });
  });
  return stops.sort((a, b) => a.u - b.u || (a.at === "lead" ? -1 : 1));
}
