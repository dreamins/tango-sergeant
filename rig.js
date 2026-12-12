// One dancer's skeleton in the 3D view (couple.js): finding the baked bones in the model, their
// rest transforms, and posing them from the motion. three.js but no DOM, so the Node tests can
// check it. "three" in the page's import map is this same file, so both share one three.js.

import * as THREE from "./vendor/three/build/three.module.js";
import { boneRotation, pelvisAt } from "./motion.js?v=7a6d1f4e4233";

// Each bone's transform as the model was loaded. A view keeps its model and poses it for every
// figure; measuring the rest from a posed model would add the last figure's pose to every later
// one (the dancers' arms and hands fly off).
const REST = new WeakMap();

export class Rig {
  constructor(root, names) {
    this.root = root;
    const wanted = new Set(names);
    const found = new Map();
    root.traverse((o) => {
      if (!o.isBone) return;
      let name = o.name;
      if (!wanted.has(name)) {
        const m = name.match(/^(.*)_\d+$/); // three.js makes the second rig's names unique
        if (m && wanted.has(m[1])) name = m[1];
      }
      if (wanted.has(name) && !found.has(name)) found.set(name, o);
    });
    const missing = names.filter((n) => !found.has(n));
    if (missing.length) throw new Error(`the model lacks bones: ${missing.slice(0, 5).join(", ")}`);
    this.index = new Map(names.map((n, i) => [found.get(n), i]));
    this.order = [];
    root.traverse((o) => {
      if (o.isBone) this.order.push(o);
    });
    this.pelvis = found.get("pelvis");
  }

  /**
   * Rest transforms in `space` (the world group's frame). The bones are first put back as the
   * model was loaded, whatever figure posed them last; `space` must be up to date.
   */
  measure(space) {
    for (const b of this.order) {
      const rest = REST.get(b);
      if (rest) {
        b.position.copy(rest.position);
        b.quaternion.copy(rest.quaternion);
        b.scale.copy(rest.scale);
      } else {
        REST.set(b, { position: b.position.clone(), quaternion: b.quaternion.clone(), scale: b.scale.clone() });
      }
    }
    this.root.updateMatrixWorld(true);
    const inv = new THREE.Matrix4().copy(space.matrixWorld).invert();
    this.restLocal = new Map();
    this.restRot = new Map();
    this.restScale = new Map();
    this.parentFixed = new Map(); // a bone's non-bone parent (the armature), in `space`
    for (const b of this.order) {
      this.restLocal.set(b, b.matrix.clone());
      const w = new THREE.Matrix4().multiplyMatrices(inv, b.matrixWorld);
      const p = new THREE.Vector3();
      const q = new THREE.Quaternion();
      const s = new THREE.Vector3();
      w.decompose(p, q, s);
      this.restRot.set(b, q);
      this.restScale.set(b, s);
      if (!b.parent.isBone) this.parentFixed.set(b, new THREE.Matrix4().multiplyMatrices(inv, b.parent.matrixWorld));
    }
    this.world = new Map(this.order.map((b) => [b, new THREE.Matrix4()]));
  }

  /** Pose the bones as `role` in `anim` at sample i + f (their world transforms in `space`). */
  pose(anim, role, i, f) {
    const q = [0, 0, 0, 0];
    const dq = new THREE.Quaternion();
    const pos = new THREE.Vector3();
    const tmp = new THREE.Matrix4();
    const inv = new THREE.Matrix4();
    const [px, py, pz] = pelvisAt(anim, role, i, f);
    for (const b of this.order) {
      const parent = b.parent.isBone ? this.world.get(b.parent) : this.parentFixed.get(b);
      const w = this.world.get(b);
      const k = this.index.get(b);
      if (k === undefined) {
        w.multiplyMatrices(parent, this.restLocal.get(b));
      } else {
        boneRotation(anim, role, k, i, f, q);
        dq.set(q[1], q[2], q[3], q[0]).multiply(this.restRot.get(b));
        if (b === this.pelvis) pos.set(px, py, pz);
        else pos.setFromMatrixPosition(tmp.multiplyMatrices(parent, this.restLocal.get(b)));
        w.compose(pos, dq, this.restScale.get(b));
      }
      inv.copy(parent).invert();
      tmp.multiplyMatrices(inv, w);
      tmp.decompose(b.position, b.quaternion, b.scale);
    }
  }
}
