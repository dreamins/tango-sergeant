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
import { RoomEnvironment } from "./vendor/three/examples/jsm/environments/RoomEnvironment.js";
import { chestAt, footprints, frameAt, leadMarks, loopPower, loopU, pelvisAt, yawAt } from "./motion.js?v=7c32153677e9";
import { Rig as BaseRig } from "./rig.js?v=7c32153677e9";

export const VIEWS = { behind: "Behind me", couple: "Couple", feet: "Feet", floor: "Floor" };
export const ROLES = { leader: "Leader", follower: "Follower", both: "Both" };
const COLOURS = { leader: 0xece7df, follower: 0xcf3e2e }; // the app's ink and its one red
const FADED = 0.45; // opacity of the partner not selected
const BACKGROUND = 0x2b2724;
const FLOOR_SIZE = 200; // m: far past the fog, so the floor never shows an edge
const TILE = [2, 40 / 36]; // one plank-texture tile on the floor, m
const CARDS = /short\d|long\d|eyebrow|eyelash/i; // hair cards: alpha cut-outs

const models = new Map(); // detail on or off -> the model, loaded once per page each

// The light 3D mode, for phones whose graphics give up on the full one (the picture turns white):
// no shadows, no reflections, no smoothing, one pixel per CSS pixel. On after the picture was
// lost once on this device, or with ?light=1 in the address (?light=0 turns it off).
const LIGHT_KEY = "light3d";
const DIAG_KEY = "diag3d";

export function lightMode() {
  const asked = new URLSearchParams(location.search).get("light");
  if (asked !== null) localStorage.setItem(LIGHT_KEY, asked === "1" ? "1" : "0");
  return localStorage.getItem(LIGHT_KEY) === "1";
}

export function setLightMode(on) {
  localStorage.setItem(LIGHT_KEY, on ? "1" : "0");
}

/**
 * What the 3D view switches on. The full picture: smoothed edges, up to two pixels per CSS
 * pixel, shadows, the room's reflections and the model's detail pictures (normal, roughness,
 * clear coat). The light one: none of them.
 */
export const FULL = { antialias: true, ratio: 2, shadows: true, environment: true, detail: true };
export const LIGHT = { antialias: false, ratio: 1, shadows: false, environment: false, detail: false };
export const quality = () => (lightMode() ? LIGHT : FULL);

/** Keep what went wrong with the 3D picture on this device (the last 20), for the 3D check. */
export function note3d(what) {
  let log = [];
  try {
    log = JSON.parse(localStorage.getItem(DIAG_KEY) || "[]");
  } catch {}
  log.push(`${new Date().toISOString().slice(0, 19)} ${what}`);
  localStorage.setItem(DIAG_KEY, JSON.stringify(log.slice(-20)));
}

// three.js reports shader and WebGL trouble on the console, which a phone does not show: keep it.
for (const level of ["error", "warn"]) {
  const original = console[level];
  console[level] = (...args) => {
    const text = args.map((a) => (a instanceof Error ? a.message : String(a))).join(" ");
    if (/THREE|WebGL|GL_|shader|program/i.test(text)) note3d(`${level}: ${text.slice(0, 400)}`);
    original.apply(console, args);
  };
}

/** The 3D check (Settings): what this device's graphics offer and what went wrong before. */
export function check3d() {
  const lines = [`light mode: ${lightMode() ? "on" : "off"}`];
  lines.push(`screen: ${screen.width}x${screen.height} css px, pixel ratio ${window.devicePixelRatio}`);
  const canvas = document.createElement("canvas");
  const gl = canvas.getContext("webgl2");
  if (!gl) lines.push("WebGL 2: NOT AVAILABLE (the 3D picture needs it)");
  else {
    const info = gl.getExtension("WEBGL_debug_renderer_info");
    lines.push(`GPU: ${info ? gl.getParameter(info.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER)}`);
    lines.push(`max texture: ${gl.getParameter(gl.MAX_TEXTURE_SIZE)}, samples: ${gl.getParameter(gl.MAX_SAMPLES)}`);
    lines.push(`half-float targets: ${gl.getExtension("EXT_color_buffer_half_float") || gl.getExtension("EXT_color_buffer_float") ? "yes" : "no"}`);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  }
  lines.push(`browser: ${navigator.userAgent}`);
  let log = [];
  try {
    log = JSON.parse(localStorage.getItem(DIAG_KEY) || "[]");
  } catch {}
  lines.push(log.length ? "problems seen:" : "problems seen: none", ...log);
  return lines.join("\n");
}

// The light mode's model: only the colour pictures, at most this many pixels a side, and no
// clear-coat layer. The full model's 17 pictures at up to 1024 px need about 75 MB of graphics
// memory; this needs a few.
const LIGHT_PICTURE = 256;
const DETAIL_MAPS = [
  "normalMap", "roughnessMap", "metalnessMap", "aoMap", "emissiveMap", "clearcoatMap",
  "clearcoatNormalMap", "clearcoatRoughnessMap", "sheenColorMap", "sheenRoughnessMap",
  "specularIntensityMap", "specularColorMap",
];

function lighten(root) {
  const shrunk = new Set();
  root.traverse((o) => {
    if (!o.isMesh) return;
    for (const m of [o.material].flat()) {
      for (const key of DETAIL_MAPS) if (m[key]) m[key] = null;
      if ("clearcoat" in m) m.clearcoat = 0;
      const tex = m.map;
      const img = tex?.image;
      if (img?.width && !shrunk.has(tex) && Math.max(img.width, img.height) > LIGHT_PICTURE) {
        const s = LIGHT_PICTURE / Math.max(img.width, img.height);
        const c = document.createElement("canvas");
        c.width = Math.max(1, Math.round(img.width * s));
        c.height = Math.max(1, Math.round(img.height * s));
        c.getContext("2d").drawImage(img, 0, 0, c.width, c.height);
        tex.image = c; // not on the graphics card yet: it is sent at the first draw
        tex.needsUpdate = true;
      }
      if (tex) shrunk.add(tex);
      m.needsUpdate = true;
    }
  });
}

/** The dancers' model, loaded once per page; without its detail pictures when `detail` is off. */
export function loadModel(url, detail = true) {
  if (!models.has(detail)) {
    const pending = new GLTFLoader().loadAsync(url).then((gltf) => {
      if (!detail) lighten(gltf.scene);
      return gltf;
    });
    models.set(detail, pending);
    pending.catch(() => models.delete(detail));
  }
  return models.get(detail);
}

function plankTexture() {
  // Long narrow boards: one tile is 2 m along the boards by 1.12 m across, 8 boards of 14 cm.
  const c = document.createElement("canvas");
  c.width = 1024;
  c.height = 512;
  const g = c.getContext("2d");
  const rows = 8;
  // Each row's boards fill exactly one texture width from a staggered start, and a board that
  // runs off the right edge is drawn again off the left: the tile repeats without a seam.
  for (let r = 0; r < rows; r++) {
    const start = (r * 379) % c.width;
    const widths = [];
    let total = 0;
    while (c.width - total > 0) {
      const w = 360 + ((r * 211 + total * 3) % 300);
      widths.push(c.width - total - w < 200 ? c.width - total : w); // no sliver at the end
      total += widths.at(-1);
    }
    let x = start;
    widths.forEach((w, k) => {
      const tone = 0.93 + (((r * 31 + k * 7) % 17) / 17) * 0.07;
      for (const dx of [0, -c.width]) {
        g.fillStyle = `rgb(${Math.round(112 * tone)},${Math.round(74 * tone)},${Math.round(46 * tone)})`;
        g.fillRect(x + dx, r * 64, w - 2, 63);
        g.fillStyle = "rgba(40,22,10,0.18)";
        g.fillRect(x + dx + w - 2, r * 64, 2, 64);
      }
      x += w;
    });
  }
  g.fillStyle = "rgba(40,22,10,0.18)";
  for (let r = 0; r <= rows; r++) g.fillRect(0, r * 64 - 1, c.width, 1);
  const t = new THREE.CanvasTexture(c);
  t.colorSpace = THREE.SRGBColorSpace;
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(FLOOR_SIZE / TILE[0], FLOOR_SIZE / TILE[1]);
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

/**
 * A depth-only twin of a mesh, drawn just before the faded dancer: it keeps only the ghost's
 * front surface, so neither the body under the clothes nor the eyes inside the head show through.
 * It shares the mesh's geometry and skeleton, and is kept on the mesh for the next figure.
 */
function depthProxy(mesh) {
  if (mesh.userData.proxy) return mesh.userData.proxy;
  const one = (mat) => {
    const d = new THREE.MeshBasicMaterial({ colorWrite: false, transparent: true, depthWrite: true });
    if (CARDS.test(mat.name) && mat.map) {
      d.map = mat.map;
      d.alphaTest = 0.5;
    }
    // A hair behind the drawn surface, so the ghost's own pass meets it and draws.
    d.polygonOffset = true;
    d.polygonOffsetFactor = 1;
    d.polygonOffsetUnits = 1;
    return d;
  };
  const proxy = mesh.clone(false); // a skinned clone keeps the skeleton
  proxy.material = Array.isArray(mesh.material) ? mesh.material.map(one) : one(mesh.material);
  proxy.userData = { depthProxy: true };
  proxy.castShadow = proxy.receiveShadow = false;
  proxy.frustumCulled = false;
  proxy.renderOrder = 1; // after everything solid, before the ghost's colour (2)
  proxy.visible = false;
  mesh.parent.add(proxy);
  mesh.userData.proxy = proxy;
  return proxy;
}

/** A dancer: the skeleton (rig.js) and the meshes it moves. */
class Rig extends BaseRig {
  constructor(root, names) {
    super(root, names);
    this.meshes = [];
    root.traverse((o) => {
      if (o.isMesh && !o.userData.depthProxy) this.meshes.push(o);
    });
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
        const cards = CARDS.test(mat.name);
        mat.transparent = !solid;
        mat.opacity = alpha;
        mat.depthWrite = solid;
        mat.alphaTest = 0.5 * alpha; // the cut-off scales with the fade, or a faded dancer vanishes
        mat.alphaToCoverage = solid && cards;
        mat.needsUpdate = true; // transparency is compiled into the shader
      }
      m.castShadow = solid;
      m.renderOrder = solid ? 0 : 2;
      depthProxy(m).visible = !solid;
    }
  }
}

export class CoupleView {
  constructor(container, { view = "behind", role = "leader", controls = true, q = quality() } = {}) {
    this.container = container;
    this.viewName = view in VIEWS ? view : "behind";
    this.role = role;
    this.ownRole = role === "follower" ? "follower" : "leader"; // where the role chip starts
    this.anim = null;
    this.steps = [];

    this.q = q;
    const light = (this.light = !q.detail && !q.shadows && !q.environment);
    const renderer = new THREE.WebGLRenderer({ antialias: q.antialias, powerPreference: light ? "default" : "high-performance" });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, q.ratio));
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.shadowMap.enabled = q.shadows;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    this.renderer = renderer;
    container.classList.add("couple");
    container.append(renderer.domElement);
    this.frames = 0;
    this.born = performance.now();
    this.watchContext(renderer.domElement);

    const scene = new THREE.Scene();
    scene.background = new THREE.Color(BACKGROUND);
    scene.fog = new THREE.Fog(BACKGROUND, 6, 16);
    if (q.environment) {
      const pmrem = new THREE.PMREMGenerator(renderer);
      scene.environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
      scene.environmentIntensity = 0.35;
      pmrem.dispose();
    }
    this.scene = scene;
    this.camera = new THREE.PerspectiveCamera(40, 1, 0.05, 60);

    this.world = new THREE.Group(); // solver coordinates
    this.world.rotation.x = -Math.PI / 2;
    scene.add(this.world);
    this.travel = new THREE.Group(); // the loop transform per repetition
    this.travel.matrixAutoUpdate = false;
    this.world.add(this.travel);

    const floor = new THREE.Mesh(
      new THREE.PlaneGeometry(FLOOR_SIZE, FLOOR_SIZE),
      new THREE.MeshStandardMaterial({ map: plankTexture(), roughness: 0.6, metalness: 0 }),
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

    scene.add(new THREE.HemisphereLight(0xfff2e0, 0x3a2a1e, q.environment ? 0.8 : 1.4)); // without the room's glow, more sky
    const key = new THREE.DirectionalLight(0xfff4e6, 2.0);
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
    const rim = new THREE.DirectionalLight(0xdfe8ff, 0.9); // from behind, to lift the silhouettes
    rim.position.set(-3, 4, -4);
    scene.add(rim);

    this.prints = new THREE.Group();
    this.travel.add(this.prints);
    // The lead on the floor (SPEC 9, "Showing the lead"): chest bars and the lead marks.
    this.marks = new THREE.Group();
    this.travel.add(this.marks);
    this.showLead = false;
    this.markMaterials = {
      leader: new THREE.MeshBasicMaterial({ color: COLOURS.leader, transparent: true, opacity: 0.85, depthWrite: false }),
      follower: new THREE.MeshBasicMaterial({ color: COLOURS.follower, transparent: true, opacity: 0.85, depthWrite: false }),
    };
    this.chestBar = new THREE.PlaneGeometry(0.34, 0.035);
    this.stopBar = new THREE.PlaneGeometry(0.24, 0.045);
    this.arrows = new Map(); // length in cm -> geometry
    this.sole = new THREE.ShapeGeometry(soleShape());
    this.outline = new THREE.BufferGeometry().setFromPoints(soleShape().getPoints(12));

    this.badge = document.createElement("div");
    this.badge.className = "couple-badge";
    this.badge.textContent = "not checked by a teacher";
    this.badge.hidden = true;
    container.append(this.badge);
    this.pauseNote = document.createElement("div");
    this.pauseNote.className = "couple-paused";
    this.pauseNote.textContent = "\u275a\u275a paused \u00b7 tap to play";
    this.pauseNote.hidden = true;
    container.append(this.pauseNote);
    this.play = document.createElement("button");
    this.play.className = "couple-play";
    this.play.textContent = "\u25b6 play";
    this.play.hidden = true;
    this.play.addEventListener("click", (e) => {
      e.stopPropagation();
      this.onPlay?.();
    });
    container.append(this.play);
    this.caption = document.createElement("div");
    this.caption.className = "couple-caption";
    this.caption.hidden = true;
    container.append(this.caption);
    if (controls === "chips") this.addChips();
    else if (controls) this.addControls();

    this.camPos = null;
    this.camLook = null;
    this.orbit = { yaw: 0, pitch: 0, zoom: 1 }; // the viewer's own turn of the camera
    this.addOrbit();
    this.printMaterials = new Map();
    this.resize = new ResizeObserver(() => this.fit());
    this.resize.observe(container);
    this.fit();
  }

  /**
   * Drag to turn the camera round the couple, wheel or pinch to zoom, double tap to reset. A
   * drag is not a tap: the click that ends it is swallowed before the page's pause handler.
   */
  addOrbit() {
    const el = this.renderer.domElement;
    const pointers = new Map();
    let pinch = 0;
    this.dragged = false;
    const redraw = () => this.last && this.update(...this.last);
    el.addEventListener("pointerdown", (e) => {
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY, x0: e.clientX, y0: e.clientY });
      el.setPointerCapture(e.pointerId);
      if (pointers.size === 1) this.dragged = false;
      pinch = 0;
    });
    el.addEventListener("pointermove", (e) => {
      const p = pointers.get(e.pointerId);
      if (!p) return;
      const dx = e.clientX - p.x;
      const dy = e.clientY - p.y;
      p.x = e.clientX;
      p.y = e.clientY;
      if (Math.hypot(p.x - p.x0, p.y - p.y0) > 6) this.dragged = true;
      if (!this.dragged) return;
      if (pointers.size === 1) {
        const k = (2 * Math.PI) / Math.max(el.clientHeight, 200);
        this.orbit.yaw -= dx * k;
        this.orbit.pitch -= dy * k * 0.6;
      } else if (pointers.size === 2) {
        const [a, b] = [...pointers.values()];
        const d = Math.hypot(a.x - b.x, a.y - b.y);
        if (pinch) this.zoomBy(pinch / d);
        pinch = d;
      }
      redraw();
    });
    const end = (e) => {
      pointers.delete(e.pointerId);
      pinch = 0;
    };
    el.addEventListener("pointerup", end);
    el.addEventListener("pointercancel", end);
    el.addEventListener(
      "wheel",
      (e) => {
        e.preventDefault();
        this.zoomBy(Math.exp(e.deltaY * 0.001));
        redraw();
      },
      { passive: false },
    );
    el.addEventListener("dblclick", () => {
      this.resetOrbit();
      redraw();
    });
    this.container.addEventListener(
      "click",
      (e) => {
        if (this.dragged && e.target === el) {
          e.stopPropagation();
          this.dragged = false;
        }
      },
      true,
    );
  }

  zoomBy(factor) {
    this.orbit.zoom = Math.min(Math.max(this.orbit.zoom * factor, 0.35), 3);
  }

  resetOrbit() {
    this.orbit = { yaw: 0, pitch: 0, zoom: 1 };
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

  /**
   * The drill's two chips in the picture's top right (SPEC 11, "The drill screen"), each showing
   * its present value: the camera, a tap to the next of VIEWS; the role, a tap from the dancer's
   * own role to Both to the partner and round. `onView` hears the camera chosen.
   */
  addChips() {
    const chips = document.createElement("div");
    chips.className = "couple-chips";
    const chip = (next) => {
      const b = document.createElement("button");
      b.addEventListener("click", (e) => {
        e.stopPropagation();
        next();
      });
      chips.append(b);
      return b;
    };
    const views = Object.keys(VIEWS);
    this.viewChip = chip(() => {
      this.setView(views[(views.indexOf(this.viewName) + 1) % views.length]);
      this.onView?.(this.viewName);
    });
    this.roleChip = chip(() => {
      const own = this.ownRole;
      const round = [own, "both", own === "leader" ? "follower" : "leader"];
      this.setRole(round[(round.indexOf(this.role) + 1) % round.length]);
    });
    this.container.append(chips);
    this.showChips();
  }

  showChips() {
    if (!this.viewChip) return;
    this.viewChip.textContent = VIEWS[this.viewName];
    this.viewChip.setAttribute("aria-label", `Camera: ${VIEWS[this.viewName]}`);
    this.roleChip.textContent = ROLES[this.role];
    this.roleChip.setAttribute("aria-label", `Shown: ${ROLES[this.role]}`);
  }

  /** A new run: the role chip starts again at the dancer's own role. */
  setOwnRole(role) {
    this.ownRole = role === "follower" ? "follower" : "leader";
    this.setRole(this.ownRole);
  }

  fit() {
    const w = this.container.clientWidth || 320;
    const h = this.container.clientHeight || 240;
    this.renderer.setSize(w, h, false);
    this.camera.aspect = w / h;
    // 40 degrees top to bottom, the views' framing; a tall picture (a phone held upright) opens
    // it so the couple still has at least 36 degrees across.
    const across = Math.tan(THREE.MathUtils.degToRad(18));
    this.camera.fov = Math.max(40, 2 * THREE.MathUtils.radToDeg(Math.atan(across / this.camera.aspect)));
    this.camera.updateProjectionMatrix();
    // With the wider angle the camera comes nearer, so the couple keeps most of its size, and
    // the over-the-shoulder view swings in towards the middle of a narrow picture.
    const opened = Math.tan(THREE.MathUtils.degToRad(20)) / Math.tan(THREE.MathUtils.degToRad(this.camera.fov / 2));
    this.near = opened ** 0.7;
    this.side = Math.max(0.5, Math.min(1, this.camera.aspect * 0.75));
  }

  /** Load the model (once) and a figure's or drill's motion and steps. */
  async load(modelUrl, anim, steps = []) {
    const gltf = await loadModel(modelUrl, this.q.detail);
    if (!this.model) {
      // Each view has its own copy, with its own materials (the faded partner is per view).
      this.model = clone(gltf.scene);
      this.model.rotation.x = Math.PI / 2;
      this.travel.add(this.model);
      this.model.traverse((o) => {
        if (o.isMesh) {
          const own = (m) => {
            const c = m.clone();
            if (!/skin|eye|teeth|tongue/i.test(c.name) && "roughness" in c) c.roughness = Math.max(c.roughness, 0.75);
            return c;
          };
          o.material = Array.isArray(o.material) ? o.material.map(own) : own(o.material);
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
      if (!o.isSkinnedMesh || o.userData.depthProxy) return;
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
    this.resetOrbit();
    this.applyOpacity();
    this.showChips();
    if (this.last) this.update(...this.last);
  }

  setRole(role) {
    this.role = role;
    this.camPos = null;
    this.applyOpacity();
    this.showChips();
    if (this.last) this.update(...this.last);
  }

  /** The partner not selected is faded; seen from above both are, so the footprints show. */
  applyOpacity() {
    if (!this.rigs) return;
    for (const r of ["leader", "follower"]) {
      const mine = this.role === "both" || this.role === r;
      const alpha = this.viewName === "floor" ? (mine ? 0.55 : 0.3) : mine ? 1 : FADED;
      this.rigs[r].setOpacity(alpha);
    }
  }

  setBadge(show) {
    this.badge.hidden = !show;
  }

  /**
   * When the phone's graphics drop the picture (Chrome then shows it white with a broken-image
   * mark), say so on the picture and offer the light mode instead of leaving a blank box.
   */
  watchContext(canvas) {
    const lost = document.createElement("div");
    lost.className = "couple-lost";
    lost.hidden = true;
    this.lostNote = lost;
    canvas.addEventListener("webglcontextlost", () => {
      const secs = ((performance.now() - this.born) / 1000).toFixed(1);
      note3d(`picture lost (${this.light ? "light" : "full"} mode) after ${this.frames} frames, ${secs} s, `
        + `drawing ${canvas.width}x${canvas.height}, model ${this.rigs ? "loaded" : "not loaded"}`);
      lost.replaceChildren();
      const p = document.createElement("p");
      const button = document.createElement("button");
      if (this.light) {
        p.textContent = "The 3D picture stopped on this device. Settings, 3D check, shows why.";
        button.textContent = "Try again";
      } else {
        p.textContent = "The 3D picture stopped: this device's graphics gave up.";
        button.textContent = "Use the light 3D";
      }
      button.addEventListener("click", (e) => {
        e.stopPropagation();
        setLightMode(true);
        location.reload();
      });
      lost.append(p, button);
      lost.hidden = false;
    });
    canvas.addEventListener("webglcontextrestored", () => {
      note3d("picture restored");
      lost.hidden = true;
    });
    queueMicrotask(() => this.container.append(lost)); // above the other overlays
  }

  /**
   * Paused: the note in the middle, or in step-by-step (`stepping`) a small one at the foot of
   * the picture and a play button, so the picture and its caption stay clear.
   */
  setPaused(paused, stepping = false) {
    this.pauseNote.hidden = !paused;
    this.pauseNote.classList.toggle("step", stepping);
    this.pauseNote.textContent = stepping ? "tap: next stop" : "\u275a\u275a paused \u00b7 tap to play";
    this.play.hidden = !(paused && stepping);
    if (!stepping) this.setCaption();
  }

  /** The chest bars and lead marks: always in the Floor view, elsewhere when asked for. */
  setShowLead(show) {
    this.showLead = show;
    if (this.last) this.update(...this.last);
  }

  /** The step-by-step caption: the played role's line, and the partner's below it, smaller. */
  setCaption(main = "", partner = "") {
    this.caption.replaceChildren();
    this.caption.hidden = !main && !partner;
    for (const [text, cls] of [
      [main, "main"],
      [partner, "partner"],
    ]) {
      if (!text) continue;
      const line = document.createElement("div");
      line.className = cls;
      line.textContent = text;
      this.caption.append(line);
    }
  }

  arrow(length) {
    const key = Math.round(length * 100);
    if (!this.arrows.has(key)) {
      const l = key / 100;
      const head = Math.min(0.08, l * 0.5);
      const s = new THREE.Shape();
      s.moveTo(0, -0.016);
      s.lineTo(l - head, -0.016);
      s.lineTo(l - head, -0.05);
      s.lineTo(l, 0);
      s.lineTo(l - head, 0.05);
      s.lineTo(l - head, 0.016);
      s.lineTo(0, 0.016);
      s.lineTo(0, -0.016);
      this.arrows.set(key, new THREE.ShapeGeometry(s));
    }
    return this.arrows.get(key);
  }

  curvedArrow(turn) {
    const key = `turn${Math.sign(turn)}`;
    if (!this.arrows.has(key)) {
      // A third of a circle round the chest, from in front of him the way the chest turns.
      const r = 0.2;
      const sweep = (Math.sign(turn) * Math.PI) / 3;
      const pts = [];
      const n = 16;
      for (let k = 0; k <= n; k++) {
        const a = (sweep * k) / n;
        pts.push([Math.cos(a), Math.sin(a)]);
      }
      const s = new THREE.Shape();
      pts.forEach(([c, sn], k) => (k ? s.lineTo : s.moveTo).call(s, (r + 0.016) * c, (r + 0.016) * sn));
      const end = sweep;
      const tangent = end + (Math.sign(turn) * Math.PI) / 2;
      const tip = [r * Math.cos(end) + 0.07 * Math.cos(tangent), r * Math.sin(end) + 0.07 * Math.sin(tangent)];
      s.lineTo((r + 0.05) * Math.cos(end), (r + 0.05) * Math.sin(end));
      s.lineTo(tip[0], tip[1]);
      s.lineTo((r - 0.05) * Math.cos(end), (r - 0.05) * Math.sin(end));
      [...pts].reverse().forEach(([c, sn]) => s.lineTo((r - 0.016) * c, (r - 0.016) * sn));
      this.arrows.set(key, new THREE.ShapeGeometry(s));
    }
    return this.arrows.get(key);
  }

  drawLead(u, i, f) {
    this.marks.clear();
    if (this.viewName !== "floor" && !this.showLead) return;
    for (const role of ["leader", "follower"]) {
      const c = chestAt(this.anim, role, i, f);
      const bar = new THREE.Mesh(this.chestBar, this.markMaterials[role]);
      bar.position.set(c.x, c.y, 0.012);
      bar.rotation.z = c.yaw + Math.PI / 2; // across the chest's facing
      this.marks.add(bar);
    }
    for (const m of leadMarks(this.anim, this.steps, u)) {
      let mesh;
      if (m.type === "arrow") {
        mesh = new THREE.Mesh(this.arrow(m.length), this.markMaterials.leader);
        mesh.position.set(m.x + 0.06 * Math.cos(m.angle), m.y + 0.06 * Math.sin(m.angle), 0.014);
        mesh.rotation.z = m.angle;
      } else if (m.type === "bar") {
        mesh = new THREE.Mesh(this.stopBar, this.markMaterials.leader);
        mesh.position.set(m.x + 0.12 * Math.cos(m.angle), m.y + 0.12 * Math.sin(m.angle), 0.014);
        mesh.rotation.z = m.angle + Math.PI / 2; // across his path
      } else {
        mesh = new THREE.Mesh(this.curvedArrow(m.turn), this.markMaterials.leader);
        mesh.position.set(m.x, m.y, 0.014);
        mesh.rotation.z = m.angle;
      }
      this.marks.add(mesh);
    }
  }

  /** Show the couple at animation time `u` in repetition `rep`. */
  update(u, rep = 0) {
    if (!this.anim || !this.rigs) return;
    this.last = [u, rep];
    const [i, f] = frameAt(this.anim, u);
    for (const role of ["leader", "follower"]) this.rigs[role].pose(this.anim, role, i, f);
    const loop = loopPower(this.anim.loop, rep);
    this.travel.matrix.makeRotationZ(loop.yaw).setPosition(loop.x, loop.y, 0);
    this.world.updateMatrixWorld(true);
    this.place(i, f);
    this.drawPrints(u);
    this.drawLead(u, i, f);
    this.renderer.render(this.scene, this.camera);
    this.frames++;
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
      // Over my right shoulder and well up, so the partner shows past me, feet included.
      pos = new THREE.Vector3(mx, my, 2.35).addScaledVector(ahead, -2.3).addScaledVector(right, 0.8 * (this.side ?? 1));
      look = new THREE.Vector3(mx, my, 0.6).addScaledVector(ahead, 0.5);
    } else if (this.viewName === "feet") {
      // Low at the side: from the floor to the knees fills the frame.
      pos = mid.clone().addScaledVector(right, 1.6).addScaledVector(ahead, 0.3).setZ(0.45);
      look = mid.clone().setZ(0.22);
    } else if (this.viewName === "floor") {
      pos = mid.clone().addScaledVector(ahead, -0.01).setZ(3.2);
      look = mid.clone();
    } else {
      pos = mid.clone().addScaledVector(right, 3.2).addScaledVector(ahead, 1.4).setZ(1.5);
      look = mid.clone().setZ(0.9);
    }
    if (this.viewName !== "floor") pos.sub(look).multiplyScalar(this.near ?? 1).add(look); // floor: the whole phrase
    const toScene = this.travel.matrixWorld;
    // An endless floor: the plane moves with the couple in whole texture tiles, so the boards
    // stay put under the dancers; the arrows in whole 2 m.
    const here = mid.clone().applyMatrix4(this.travel.matrix);
    const snap = (v, step) => Math.round(v / step) * step;
    this.floor.position.set(snap(here.x, TILE[0]), snap(here.y, TILE[1]), 0);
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
    // The viewer's turn on top of the view's camera: round the vertical through the look
    // point, up and down (never under the floor), and nearer or further.
    const offset = this.camPos.clone().sub(this.camLook);
    const s = new THREE.Spherical().setFromVector3(offset);
    s.theta += this.orbit.yaw;
    s.phi = Math.min(Math.max(s.phi + this.orbit.pitch, 0.02), Math.PI / 2 - 0.04);
    s.radius *= this.orbit.zoom;
    this.camera.position.copy(this.camLook).add(offset.setFromSpherical(s));
    if (this.viewName === "floor") {
      // Straight down, with the line of dance up the screen when "me" faces it.
      const up = ahead.clone().transformDirection(toScene);
      this.camera.up.copy(up.applyAxisAngle(new THREE.Vector3(0, 1, 0), this.orbit.yaw));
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

// ---------- the 3D test (Settings, 3D check) ----------

/**
 * The couple dancing with everything off, then one thing switched on at a time; each step is a
 * fresh picture that dances for two seconds. The first step this device's graphics cannot do
 * names the culprit. It stops there: a browser blocks 3D for a page that loses it too often.
 */
export const LADDER = [
  ["everything off", LIGHT],
  ["+ detail pictures (normal, roughness, clear coat)", { detail: true }],
  ["+ room reflections", { environment: true }],
  ["+ shadows", { shadows: true }],
  ["+ smoothed edges", { antialias: true }],
  ["+ full sharpness", { ratio: 2 }],
];

async function testStep(box, q, modelUrl, anim, steps) {
  box.replaceChildren();
  let view;
  try {
    view = new CoupleView(box, { q, controls: false });
  } catch (err) {
    return `FAILED to start: ${err.message}`;
  }
  let lost = false;
  view.renderer.domElement.addEventListener("webglcontextlost", () => (lost = true));
  try {
    await view.load(modelUrl, anim, steps);
  } catch (err) {
    view.dispose();
    return `FAILED loading the model: ${err.message}`;
  }
  const t0 = performance.now();
  let frames = 0;
  let worst = 0;
  let last = t0;
  try {
    while (!lost && performance.now() - t0 < 2000) {
      await new Promise((r) => requestAnimationFrame(r));
      const now = performance.now();
      worst = Math.max(worst, now - last);
      last = now;
      const { u, rep } = loopU(anim, (now - t0) / 1000, 0.6);
      view.update(u, rep);
      frames++;
    }
  } catch (err) {
    view.dispose();
    return `FAILED drawing after ${frames} frames: ${err.message}`;
  }
  const gl = view.renderer.getContext();
  const error = gl.isContextLost() ? 0 : gl.getError();
  const size = `${view.renderer.domElement.width}x${view.renderer.domElement.height}`;
  view.dispose();
  if (lost) return `LOST after ${frames} frames (${size})`;
  const fps = Math.round(frames / ((last - t0) / 1000));
  return `ok, ${fps} fps, slowest frame ${Math.round(worst)} ms (${size})${error ? `, GL error ${error}` : ""}`;
}

/** Run the ladder in `box`; `report(lines)` after each step. Returns the lines. */
export async function test3d(box, modelUrl, anim, steps, report = () => {}) {
  const lines = [];
  let q = {};
  for (const [name, add] of LADDER) {
    q = { ...q, ...add };
    lines.push(`${name}: running…`);
    report(lines);
    const result = await testStep(box, q, modelUrl, anim, steps);
    lines[lines.length - 1] = `${name}: ${result}`;
    report(lines);
    if (!result.startsWith("ok")) {
      note3d(`3D test stopped at "${name}": ${result}`);
      break;
    }
  }
  box.replaceChildren();
  if (lines.every((l) => l.includes(": ok"))) note3d("3D test: every step ok");
  return lines;
}
