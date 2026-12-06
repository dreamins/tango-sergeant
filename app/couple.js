// The 3D couple (SPEC section 9): three.js playback of the baked motion on the dancers' model.
//
// The model (`out/anim/couple.glb`, both dancers in their rest pose) is loaded once; each figure or
// drill brings its own motion (`<name>.anim.json`, see motion.js). Every frame the caller gives an
// animation time `u` and a repetition; the view poses both rigs, applies the loop transform,
// moves the camera and draws.
//
// Inside `world` everything is in the solver's coordinates (Z up, line of dance +Y): the glTF scene
// (Y up) is turned back by +90° about X, and `world` turns the lot to three.js's Y up.

import * as THREE from "three";
import { GLTFLoader } from "./vendor/three/examples/jsm/loaders/GLTFLoader.js";
import { clone } from "./vendor/three/examples/jsm/utils/SkeletonUtils.js";
import { boneRotation, footprints, frameAt, loopPower, pelvisAt, yawAt } from "./motion.js";

export const VIEWS = { behind: "Behind me", couple: "Couple", feet: "Feet", floor: "Floor" };
export const ROLES = { leader: "Leader", follower: "Follower", both: "Both" };
const COLOURS = { leader: 0x2f6fd6, follower: 0xd6336c };
const FADED = 0.45; // opacity of the partner not selected

let modelPromise = null;

/** The dancers' model, loaded once per page. */
export function loadModel(url) {
  if (!modelPromise) {
    modelPromise = new GLTFLoader().loadAsync(url);
    modelPromise.catch(() => (modelPromise = null));
  }
  return modelPromise;
}

function plankTexture() {
  // Long narrow boards: one tile is 2 m along the boards by 1.12 m across, 8 boards of 14 cm.
  const c = document.createElement("canvas");
  c.width = 1024;
  c.height = 512;
  const g = c.getContext("2d");
  const rows = 8;
  for (let r = 0; r < rows; r++) {
    let x = -((r * 379) % 700);
    while (x < c.width) {
      const w = 600 + ((r * 211 + x * 3) % 400);
      const tone = 0.88 + (((r * 31 + x * 7) % 17) / 17) * 0.12;
      g.fillStyle = `rgb(${Math.round(118 * tone)},${Math.round(76 * tone)},${Math.round(45 * tone)})`;
      g.fillRect(x, r * 64, w - 2, 63);
      g.fillStyle = "rgba(40,22,10,0.35)";
      g.fillRect(x + w - 2, r * 64, 2, 64);
      x += w;
    }
  }
  g.fillStyle = "rgba(40,22,10,0.35)";
  for (let r = 0; r <= rows; r++) g.fillRect(0, r * 64 - 1, c.width, 1);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(20, 36);
  t.anisotropy = 8;
  return t;
}

/** A foot's outline on the floor: ball at the origin, heel along -X, in metres. */
function soleShape() {
  const s = new THREE.Shape();
  s.moveTo(0.06, 0);
  s.quadraticCurveTo(0.06, 0.045, 0.0, 0.045);
  s.quadraticCurveTo(-0.12, 0.04, -0.19, 0.03);
  s.quadraticCurveTo(-0.23, 0, -0.19, -0.03);
  s.quadraticCurveTo(-0.12, -0.04, 0.0, -0.045);
  s.quadraticCurveTo(0.06, -0.045, 0.06, 0);
  return s;
}

class Rig {
  constructor(root, names) {
    this.root = root;
    this.meshes = [];
    root.traverse((o) => {
      if (o.isMesh) this.meshes.push(o);
    });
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

  /** Rest transforms in `space` (the world group's frame), taken once at load. */
  measure(space) {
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

  /**
   * Fade the dancer, or make it solid again. Solid means opaque with alpha cut-outs (hair cards
   * keep their soft edges through alpha to coverage); the exporter marks every MPFB material as
   * blended, which would leave the dancer see-through and unsorted.
   */
  setOpacity(alpha) {
    const solid = alpha >= 1;
    for (const m of this.meshes) {
      for (const mat of Array.isArray(m.material) ? m.material : [m.material]) {
        const cards = /short\d|long\d|eyebrow|eyelash/i.test(mat.name);
        mat.transparent = !solid;
        mat.opacity = alpha;
        mat.depthWrite = solid;
        mat.alphaTest = 0.5 * alpha; // the cut-off scales with the fade, or a faded dancer vanishes
        mat.alphaToCoverage = solid && cards;
        mat.needsUpdate = true; // transparency is compiled into the shader
      }
      m.castShadow = solid;
    }
  }
}

export class CoupleView {
  constructor(container, { view = "behind", role = "leader", controls = true } = {}) {
    this.container = container;
    this.viewName = view;
    this.role = role;
    this.anim = null;
    this.steps = [];

    const renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "high-performance" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer = renderer;
    container.classList.add("couple");
    container.append(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(0x2b2724);
    scene.fog = new THREE.Fog(0x2b2724, 9, 22);
    this.scene = scene;
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.05, 60);

    this.world = new THREE.Group(); // solver coordinates
    this.world.rotation.x = -Math.PI / 2;
    scene.add(this.world);
    this.travel = new THREE.Group(); // the loop transform per repetition
    this.travel.matrixAutoUpdate = false;
    this.world.add(this.travel);

    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(40, 40),
      new THREE.MeshStandardMaterial({ map: plankTexture(), roughness: 0.55, metalness: 0 }),
    );
    floor.receiveShadow = true;
    this.world.add(floor);
    this.floor = floor; // follows the couple, so the floor never ends (see place)
    // Line of dance, marked subtly: a faint line with arrowheads along +Y.
    const lod = new THREE.Group();
    const mark = new THREE.MeshBasicMaterial({ color: 0xffffff, transparent: true, opacity: 0.12 });
    for (let y = -18; y < 18; y += 2) {
      const arrow = new THREE.Mesh(new THREE.CircleGeometry(0.12, 3), mark);
      arrow.position.set(-1.6, y, 0.002);
      arrow.rotation.z = Math.PI / 2;
      lod.add(arrow);
    }
    this.world.add(lod);
    this.lod = lod;

    scene.add(new THREE.HemisphereLight(0xfff2e0, 0x3a2a1e, 1.1));
    const key = new THREE.DirectionalLight(0xffffff, 2.2);
    key.castShadow = true;
    key.shadow.mapSize.set(1024, 1024);
    key.shadow.camera.left = key.shadow.camera.bottom = -2.5;
    key.shadow.camera.right = key.shadow.camera.top = 2.5;
    key.shadow.camera.near = 0.5;
    key.shadow.camera.far = 15;
    key.shadow.bias = -0.0005;
    key.shadow.radius = 4;
    scene.add(key, key.target);
    this.key = key;

    this.prints = new THREE.Group();
    this.travel.add(this.prints);
    this.sole = new THREE.ShapeGeometry(soleShape());
    this.outline = new THREE.BufferGeometry().setFromPoints(soleShape().getPoints(12));

    this.badge = document.createElement("div");
    this.badge.className = "couple-badge";
    this.badge.textContent = "not checked by a teacher";
    this.badge.hidden = true;
    container.append(this.badge);
    if (controls) this.addControls();

    this.camPos = null;
    this.camLook = null;
    this.printMaterials = new Map();
    this.resize = new ResizeObserver(() => this.fit());
    this.resize.observe(container);
    this.fit();
  }

  addControls() {
    const bar = document.createElement("div");
    bar.className = "couple-bar";
    const group = (items, current, pick) => {
      const g = document.createElement("div");
      g.className = "couple-group";
      for (const [id, label] of Object.entries(items)) {
        const b = document.createElement("button");
        b.textContent = label;
        b.dataset.id = id;
        b.classList.toggle("on", id === current);
        b.addEventListener("click", (e) => {
          e.stopPropagation();
          pick(id);
          for (const x of g.children) x.classList.toggle("on", x === b);
        });
        g.append(b);
      }
      return g;
    };
    bar.append(
      group(VIEWS, this.viewName, (id) => this.setView(id)),
      group(ROLES, this.role, (id) => this.setRole(id)),
    );
    this.container.append(bar);
  }

  fit() {
    const w = this.container.clientWidth || 320;
    const h = this.container.clientHeight || 240;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
  }

  /** Load the model (once) and a figure's or drill's motion and steps. */
  async load(modelUrl, anim, steps = []) {
    const gltf = await loadModel(modelUrl);
    if (!this.model) {
      // Each view has its own copy, with its own materials (the faded partner is per view).
      this.model = clone(gltf.scene);
      this.model.rotation.x = Math.PI / 2;
      this.travel.add(this.model);
      this.model.traverse((o) => {
        if (o.isMesh) {
          o.material = Array.isArray(o.material) ? o.material.map((m) => m.clone()) : o.material.clone();
          o.castShadow = true;
          o.frustumCulled = false; // skinned: the bind-pose bounds do not follow the dance
        }
      });
    }
    this.anim = anim;
    this.steps = steps;
    this.rigs = {};
    this.travel.matrix.identity();
    this.world.updateMatrixWorld(true);
    for (const role of ["leader", "follower"]) {
      let root = null;
      this.model.traverse((o) => {
        if (!root && o.name.replace(/[^a-z]/gi, "").toLowerCase().startsWith(`${role}rig`)) root = o;
      });
      if (!root) throw new Error(`the model has no ${role}`);
      const rig = new Rig(root, anim.roles[role].bones);
      rig.measure(this.travel);
      this.rigs[role] = rig;
    }
    // Skinned meshes may sit beside the armature rather than in it: they go with their skeleton.
    this.model.traverse((o) => {
      if (!o.isSkinnedMesh) return;
      for (const rig of Object.values(this.rigs)) {
        if (rig.order.includes(o.skeleton.bones[0]) && !rig.meshes.includes(o)) rig.meshes.push(o);
      }
    });
    this.setRole(this.role);
    this.camPos = null;
  }

  setView(name) {
    this.viewName = name;
    this.camPos = null; // jump, do not glide, to a new view
    this.applyOpacity();
    if (this.last) this.update(...this.last);
  }

  setRole(role) {
    this.role = role;
    this.applyOpacity();
    if (this.last) this.update(...this.last);
  }

  /** The partner not selected is faded; seen from above both are, so the footprints show. */
  applyOpacity() {
    if (!this.rigs) return;
    for (const r of ["leader", "follower"]) {
      const mine = this.role === "both" || this.role === r;
      const alpha = this.viewName === "floor" ? (mine ? 0.4 : 0.2) : mine ? 1 : FADED;
      this.rigs[r].setOpacity(alpha);
    }
  }

  setBadge(show) {
    this.badge.hidden = !show;
  }

  pose(role, i, f) {
    const rig = this.rigs[role];
    const q = [0, 0, 0, 0];
    const dq = new THREE.Quaternion();
    const pos = new THREE.Vector3();
    const tmp = new THREE.Matrix4();
    const inv = new THREE.Matrix4();
    const [px, py, pz] = pelvisAt(this.anim, role, i, f);
    for (const b of rig.order) {
      const parent = b.parent.isBone ? rig.world.get(b.parent) : rig.parentFixed.get(b);
      const w = rig.world.get(b);
      const k = rig.index.get(b);
      if (k === undefined) {
        w.multiplyMatrices(parent, rig.restLocal.get(b));
      } else {
        boneRotation(this.anim, role, k, i, f, q);
        dq.set(q[1], q[2], q[3], q[0]).multiply(rig.restRot.get(b));
        if (b === rig.pelvis) pos.set(px, py, pz);
        else pos.setFromMatrixPosition(tmp.multiplyMatrices(parent, rig.restLocal.get(b)));
        w.compose(pos, dq, rig.restScale.get(b));
      }
      inv.copy(parent).invert();
      tmp.multiplyMatrices(inv, w);
      tmp.decompose(b.position, b.quaternion, b.scale);
    }
  }

  /** Show the couple at animation time `u` in repetition `rep`. */
  update(u, rep = 0) {
    if (!this.anim || !this.rigs) return;
    this.last = [u, rep];
    const [i, f] = frameAt(this.anim, u);
    for (const role of ["leader", "follower"]) this.pose(role, i, f);
    const loop = loopPower(this.anim.loop, rep);
    this.travel.matrix.makeRotationZ(loop.yaw).setPosition(loop.x, loop.y, 0);
    this.world.updateMatrixWorld(true);
    this.place(i, f);
    this.drawPrints(u);
    this.renderer.render(this.scene, this.camera);
  }

  /** Camera for the current view, in solver coordinates, then into the scene. */
  place(i, f) {
    const me = this.role === "follower" ? "follower" : "leader";
    const [lx, ly] = pelvisAt(this.anim, "leader", i, f);
    const [fx, fy] = pelvisAt(this.anim, "follower", i, f);
    const mid = new THREE.Vector3((lx + fx) / 2, (ly + fy) / 2, 0);
    const [mx, my] = pelvisAt(this.anim, me, i, f);
    const yaw = yawAt(this.anim, me, i, f);
    const ahead = new THREE.Vector3(Math.cos(yaw), Math.sin(yaw), 0);
    let pos;
    let look;
    const right = new THREE.Vector3(Math.sin(yaw), -Math.cos(yaw), 0);
    if (this.viewName === "behind") {
      // Over my right shoulder, high enough to see the partner's feet past me.
      pos = new THREE.Vector3(mx, my, 2.0).addScaledVector(ahead, -2.0).addScaledVector(right, 0.45);
      look = new THREE.Vector3(mx, my, 0.7).addScaledVector(ahead, 0.55);
    } else if (this.viewName === "feet") {
      pos = mid.clone().addScaledVector(right, 1.5).addScaledVector(ahead, 0.4).setZ(0.35);
      look = mid.clone().setZ(0.12);
    } else if (this.viewName === "floor") {
      pos = mid.clone().addScaledVector(ahead, -0.01).setZ(4.2);
      look = mid.clone();
    } else {
      pos = mid.clone().addScaledVector(right, 3.2).addScaledVector(ahead, 1.4).setZ(1.5);
      look = mid.clone().setZ(0.9);
    }
    const toScene = this.travel.matrixWorld;
    // An endless floor: the plane moves with the couple in whole texture tiles (2 m along X,
    // 40/36 m along Y), so the boards stay put under the dancers; the arrows in whole 2 m.
    const here = mid.clone().applyMatrix4(this.travel.matrix);
    const snap = (v, step) => Math.round(v / step) * step;
    this.floor.position.set(snap(here.x, 2), snap(here.y, 40 / 36), 0);
    this.lod.position.y = snap(here.y, 2);
    pos.applyMatrix4(toScene);
    look.applyMatrix4(toScene);
    if (!this.camPos) {
      this.camPos = pos.clone();
      this.camLook = look.clone();
    } else {
      this.camPos.lerp(pos, 0.12); // glide, so a pivot does not whip the camera round
      this.camLook.lerp(look, 0.2);
    }
    this.camera.position.copy(this.camPos);
    if (this.viewName === "floor") {
      // Straight down, with the line of dance up the screen when "me" faces it.
      const up = ahead.clone().transformDirection(toScene);
      this.camera.up.copy(up);
    } else {
      this.camera.up.set(0, 1, 0);
    }
    this.camera.lookAt(this.camLook);
    const centre = mid.clone().applyMatrix4(toScene);
    this.key.position.copy(centre).add(new THREE.Vector3(2.5, 5, 2));
    this.key.target.position.copy(centre);
  }

  drawPrints(u) {
    this.prints.clear();
    if (this.viewName !== "floor") return;
    for (const p of footprints(this.anim, this.steps, u)) {
      const colour = COLOURS[p.role];
      const faded = this.role !== "both" && this.role !== p.role;
      const opacity = (p.now ? 0.9 : 0.45) * (faded ? 0.5 : 1);
      const key = `${p.weighted}|${colour}|${opacity}`;
      if (!this.printMaterials.has(key)) {
        const Material = p.weighted ? THREE.MeshBasicMaterial : THREE.LineBasicMaterial;
        this.printMaterials.set(key, new Material({ color: colour, transparent: true, opacity }));
      }
      const mat = this.printMaterials.get(key);
      const obj = p.weighted ? new THREE.Mesh(this.sole, mat) : new THREE.LineLoop(this.outline, mat);
      obj.position.set(p.x, p.y, p.now ? 0.006 : 0.004);
      obj.rotation.z = p.yaw;
      if (p.foot === "LF") obj.scale.y = -1; // a left foot is the mirror of the shape
      this.prints.add(obj);
    }
  }

  dispose() {
    this.resize.disconnect();
    this.renderer.dispose();
    this.container.replaceChildren();
    this.container.classList.remove("couple");
  }
}
