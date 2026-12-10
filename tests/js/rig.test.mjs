import assert from "node:assert/strict";
import { test } from "node:test";
import * as THREE from "../../app/vendor/three/build/three.module.js";
import { Rig } from "../../app/rig.js";

const NAMES = ["pelvis", "spine", "upperarm_l", "lowerarm_l", "hand_l"];

// A small dancer like the model's: an armature turned like the glTF scene, a chain of bones each
// offset and turned from its parent, inside a "space" group like the view's.
function dancer() {
  const space = new THREE.Group();
  space.position.set(0.3, 0, -0.2);
  space.rotation.set(-Math.PI / 2, 0, 0.4);
  const armature = new THREE.Group();
  armature.rotation.x = Math.PI / 2;
  space.add(armature);
  let parent = armature;
  NAMES.forEach((name, k) => {
    const b = new THREE.Bone();
    b.name = name;
    b.position.set(0.05 * k, 0.2 + 0.1 * k, 0.03 * k);
    b.quaternion.setFromEuler(new THREE.Euler(0.2 * k, -0.1 * k, 0.3));
    parent.add(b);
    parent = b;
  });
  space.updateMatrixWorld(true);
  return { space, root: armature };
}

// Two samples of motion: every bone turned by its own rotation, the pelvis moved.
function motion(seed) {
  const rot = [];
  for (let frame = 0; frame < 2; frame++) {
    NAMES.forEach((_, k) => {
      const q = new THREE.Quaternion().setFromEuler(new THREE.Euler(seed * (k + 1), 0.7 * seed - 0.2 * k, 0.5 * k));
      rot.push(...[q.w, q.x, q.y, q.z].map((c) => Math.round(c * 32767)));
    });
  }
  const pelvis = new Float32Array([0.1 * seed, 0.2, 0.95, 0.1 * seed, 0.2, 0.95]);
  return { roles: { leader: { bones: NAMES, rot: new Int16Array(rot), pelvis } } };
}

function posed(space, root, anim) {
  const rig = new Rig(root, NAMES);
  rig.measure(space);
  rig.pose(anim, "leader", 0, 0);
  space.updateMatrixWorld(true);
  return rig.order.map((b) => b.getWorldPosition(new THREE.Vector3()));
}

test("a figure looks the same whatever the view showed before it", () => {
  // The view keeps one model for every figure: a second figure must not start from the first
  // one's pose (the dancers' arms flew off, on every figure after the first).
  const fresh = dancer();
  const expected = posed(fresh.space, fresh.root, motion(-0.8));

  const reused = dancer();
  posed(reused.space, reused.root, motion(1.1));
  const got = posed(reused.space, reused.root, motion(-0.8));
  got.forEach((p, k) => assert.ok(p.distanceTo(expected[k]) < 1e-5, `${NAMES[k]} off by ${p.distanceTo(expected[k])} m`));

  // and again, a third time
  const third = posed(reused.space, reused.root, motion(-0.8));
  third.forEach((p, k) => assert.ok(p.distanceTo(expected[k]) < 1e-5, `${NAMES[k]} drifts`));
});

test("the motion moves the bones", () => {
  const a = dancer();
  const b = dancer();
  const pa = posed(a.space, a.root, motion(1.1));
  const pb = posed(b.space, b.root, motion(-0.8));
  assert.ok(pa.at(-1).distanceTo(pb.at(-1)) > 0.05, "two motions put the hand in the same place");
});
