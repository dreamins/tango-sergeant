import assert from "node:assert/strict";
import { test } from "node:test";
import {
  boneRotation,
  countAt,
  decodeAnim,
  drillU,
  footAt,
  footprints,
  frameAt,
  loopPower,
  loopU,
  MOTION_FORMAT,
  pelvisAt,
  StaleApp,
} from "../../app/motion.js";

const b64 = (Type, values) => Buffer.from(new Type(values).buffer).toString("base64");

// Three samples a count from u = -2 to u = 2 (13 frames); one bone that turns a quarter about Z
// by the end; the leader walks 1 m along +Y, the follower stands. Leader's LF steps at u = 0.
function anim() {
  const frames = 13;
  const q = (k) => {
    const a = (Math.PI / 4) * (k / (frames - 1)); // half angle: up to a quarter turn
    return [Math.cos(a), 0, 0, Math.sin(a)].map((c) => Math.round(c * 32767));
  };
  const role = (walk) => {
    const pelvis = [];
    const yaw = [];
    const LF = [];
    const RF = [];
    for (let k = 0; k < frames; k++) {
      const y = walk ? k / (frames - 1) : 0;
      pelvis.push(0, y, 0.95);
      yaw.push(Math.PI / 2);
      const lf = walk && k >= 6 ? 0.5 : 0; // LF lands at u = 0 (frame 6)
      LF.push(-0.1, walk ? lf : 0, Math.PI / 2, 1);
      RF.push(0.1, 0, Math.PI / 2, 1);
    }
    return {
      bones: ["pelvis"],
      rot: b64(Int16Array, Array.from({ length: frames }, (_, k) => q(k)).flat()),
      pelvis: b64(Float32Array, pelvis),
      yaw: b64(Float32Array, yaw),
      feet: { LF: b64(Float32Array, LF), RF: b64(Float32Array, RF) },
    };
  };
  return decodeAnim({
    format: MOTION_FORMAT,
    samples_per_count: 3,
    u0: -2,
    frames,
    loop: { dx: 0, dy: 1, dyaw: 0, error: 0 },
    roles: { leader: role(true), follower: role(false) },
  });
}

test("files newer than the code ask for a reload; older ones are refused", () => {
  assert.throws(() => decodeAnim({ format: MOTION_FORMAT + 1, roles: {} }), StaleApp);
  assert.throws(() => decodeAnim({ format: MOTION_FORMAT - 1, roles: {} }), (e) => !(e instanceof StaleApp));
});

test("samples are found by animation time and held at the clip's ends", () => {
  const a = anim();
  assert.equal(a.uEnd, 2);
  assert.deepEqual(frameAt(a, -2), [0, 0]);
  const [i, f] = frameAt(a, 0.5);
  assert.equal(i, 7);
  assert.ok(Math.abs(f - 0.5) < 1e-9);
  assert.deepEqual(frameAt(a, -5), [0, 0]);
  assert.deepEqual(frameAt(a, 9), [11, 1]);
});

test("bone rotations interpolate and stay unit quaternions", () => {
  const a = anim();
  const [w, , , z] = boneRotation(a, "leader", 0, 11, 1);
  assert.ok(Math.abs(w - Math.SQRT1_2) < 1e-3 && Math.abs(z - Math.SQRT1_2) < 1e-3);
  const mid = boneRotation(a, "leader", 0, 5, 0.5);
  assert.ok(Math.abs(Math.hypot(...mid) - 1) < 1e-9);
});

test("pelvis and feet are read per role", () => {
  const a = anim();
  const [x, y, z] = pelvisAt(a, "leader", 6, 0);
  assert.ok(Math.abs(x) < 1e-6 && Math.abs(y - 0.5) < 1e-6 && Math.abs(z - 0.95) < 1e-6);
  assert.equal(pelvisAt(a, "follower", 6, 0)[1], 0);
  assert.equal(footAt(a, "leader", "LF", 6, 0).y, 0.5);
  assert.equal(footAt(a, "leader", "RF", 6, 0).contact, true);
});

test("the loop transform is applied once per repetition", () => {
  assert.deepEqual(loopPower({ dx: 0.2, dy: 4, dyaw: 0 }, 0), { yaw: 0, x: 0, y: 0 });
  const two = loopPower({ dx: 0.2, dy: 4, dyaw: 0 }, 2);
  assert.ok(Math.abs(two.x - 0.4) < 1e-9 && Math.abs(two.y - 8) < 1e-9);
  // A half turn each time comes back to the start after two repetitions.
  const back = loopPower({ dx: 1, dy: 0, dyaw: Math.PI }, 2);
  assert.ok(Math.abs(back.x) < 1e-9 && Math.abs(back.y) < 1e-9);
});

test("song time maps to counts on an uneven beat grid", () => {
  const beats = [0, 1, 2, 3.5, 5];
  assert.equal(countAt(beats, 0.5), 0.5);
  assert.equal(countAt(beats, 2.75), 2.5);
  assert.equal(countAt(beats, 6.5), 5);
  assert.equal(countAt(beats, -1), -1);
});

function timeline(half = false) {
  const per = half ? 2 : 1;
  const beats = Array.from({ length: 80 }, (_, i) => i * 0.5);
  const events = [];
  for (const [rep, start] of [
    [0, 10],
    [1, 10 + 24 * per],
  ]) {
    for (let k = 0; k < 4; k++) events.push({ type: "step", rep, index: k, count: start + 2 * k * per });
  }
  return { drill: { half_time: half }, grid: { beats }, events };
}

test("a drill's animation time counts from each repetition's first landing", () => {
  const tl = timeline();
  assert.deepEqual(drillU(tl, 5.0), { u: 0, rep: 0 }); // count 10
  assert.deepEqual(drillU(tl, 6.25), { u: 2.5, rep: 0 });
  assert.deepEqual(drillU(tl, 3.0), { u: -4, rep: 0 }); // count-in: held at the clip start
  assert.deepEqual(drillU(tl, 16.0), { u: -2, rep: 1 }); // two counts before rep 1's first step
  assert.deepEqual(drillU(tl, 15.5), { u: 21, rep: 0 });
});

test("half time spends two beats on each count", () => {
  const tl = timeline(true);
  assert.deepEqual(drillU(tl, 6.0), { u: 1, rep: 0 }); // count 12 = two beats after 10
});

test("a figure alone loops at the tempo chosen", () => {
  const a = anim();
  assert.deepEqual(loopU(a, 1, 0.5), { u: 0, rep: 0 });
  const later = loopU(a, 2.5, 0.5); // 5 counts in a 4-count clip
  assert.equal(later.rep, 1);
  assert.equal(later.u, -1);
});

test("footprints show the phrase's landings and both dancers' feet now", () => {
  const a = anim();
  const steps = [
    { u: 0, kind: "content", leader: { foot: "LF", action: "fwd" }, follower: null },
    { u: 1, kind: "rest", leader: null, follower: null },
  ];
  const prints = footprints(a, steps, 1.5);
  const landed = prints.filter((p) => !p.now);
  assert.equal(landed.length, 1);
  assert.equal(landed[0].foot, "LF");
  assert.equal(landed[0].weighted, true);
  assert.equal(prints.filter((p) => p.now).length, 4);
  assert.equal(footprints(a, steps, -0.5).filter((p) => !p.now).length, 0);
});
