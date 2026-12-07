// Drill packs (SPEC section 11, "Drill packs: the music is downloaded into the app").
//
// The app has no music. The owner's drills arrive as a pack from his own computer
// (`tango serve --pack`, over his private network): a manifest at <address>/pack/manifest.json
// and every file at <address>/pack/<sha256>. The builds he picks are downloaded, each file is
// checked against its hash, and kept in the origin private file system:
//
//   packs/state.json        the source address and the builds on this device
//   packs/files/<sha256>    the files, once each however many builds use them
//
// A build is listed only when every file of it is here and checked, so a download that stops
// half way never plays; the next one fetches only what is missing. `packFetch` serves the app's
// own requests for those files from here, so drills play with no network.

const DIR = "packs";
const PARALLEL = 6;
const TYPES = { json: "application/json", opus: "audio/ogg", ogg: "audio/ogg", mp3: "audio/mpeg" };

export const PRIVACY =
  "Drill packs contain music recordings. They are for your own devices only. Don't share a pack or its address.";

export const supported = () => Boolean(globalThis.navigator?.storage?.getDirectory);

async function folder(...names) {
  let dir = await navigator.storage.getDirectory();
  for (const name of [DIR, ...names]) dir = await dir.getDirectoryHandle(name, { create: true });
  return dir;
}

async function readState() {
  try {
    const file = await (await (await folder()).getFileHandle("state.json")).getFile();
    return JSON.parse(await file.text());
  } catch {
    return { source: null, builds: {} };
  }
}

async function writeFile(dir, name, data) {
  const handle = await dir.getFileHandle(name, { create: true });
  const out = await handle.createWritable(); // written aside, swapped in on close
  await out.write(data);
  await out.close();
}

async function writeState(state) {
  await writeFile(await folder(), "state.json", JSON.stringify(state));
  index = null;
}

// ---------- reading: the app's requests for pack files ----------

let index = null; // promise of Map: absolute URL -> sha256, for every build on this device

function absolute(url) {
  return new URL(url, document.baseURI).href.split("?")[0];
}

function loadIndex() {
  if (!index) {
    index = (async () => {
      const map = new Map();
      if (!supported()) return map;
      const state = await readState();
      for (const b of Object.values(state.builds)) for (const f of b.files) map.set(absolute(f.path), f.sha256);
      return map;
    })().catch(() => new Map());
  }
  return index;
}

/** `fetch`, but a file of a build on this device comes from the device. */
export async function packFetch(url, init) {
  const sha = (await loadIndex()).get(absolute(url));
  if (sha) {
    try {
      const file = await (await (await folder("files")).getFileHandle(sha)).getFile();
      const type = TYPES[url.split("?")[0].split(".").pop()] || "application/octet-stream";
      return new Response(file, { headers: { "Content-Type": type } });
    } catch {} // gone: fall through to the network
  }
  return fetch(url, init);
}

/** The library.json entries of the builds on this device. */
export async function localBuilds() {
  if (!supported()) return [];
  const state = await readState();
  return Object.values(state.builds).map((b) => b.entry);
}

// ---------- the source ----------

export function cleanAddress(text) {
  const address = text.trim().replace(/\/+$/, "").replace(/\/pack$/, "");
  const url = new URL(address); // throws on nonsense
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
  if (url.protocol !== "https:" && !local) throw new Error("The address must start with https://");
  return address;
}

/** The source's manifest. */
export async function readSource(address) {
  let r;
  try {
    r = await fetch(`${address}/pack/manifest.json`, { cache: "no-store" });
  } catch (err) {
    throw new Error(`Can't reach the computer (${err.message}). The drills on this device still work.`);
  }
  if (!r.ok) throw new Error(r.status === 404 ? "No drill pack there: start the server with `tango serve --pack`." : `The computer answered ${r.status}.`);
  const m = await r.json();
  if (m.format !== 1 || !m.private || !Array.isArray(m.builds)) throw new Error("That is not a drill pack this app can read.");
  const state = await readState();
  state.source = { address, checked: new Date().toISOString(), id: m.id };
  await writeState(state);
  return m;
}

export async function deviceState() {
  return readState();
}

/** Each manifest build's state on this device: ready, update, missing. */
export function buildStates(manifest, state) {
  return manifest.builds.map((b) => {
    const here = state.builds[b.id];
    return { build: b, state: !here ? "missing" : here.revision === b.revision ? "ready" : "update" };
  });
}

// ---------- downloading ----------

async function sha256(buffer) {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return [...new Uint8Array(digest)].map((x) => x.toString(16).padStart(2, "0")).join("");
}

async function present(files) {
  const have = new Set();
  for await (const [name, handle] of files.entries()) if (handle.kind === "file") have.add(name);
  return have;
}

/**
 * Download `builds` (manifest entries) from `address`: only the files not already here, each
 * checked against its hash before it is kept; each build is switched to its new revision only
 * when all of it is here. `progress(doneBytes, totalBytes)`.
 */
export async function download(address, builds, progress = () => {}) {
  if (navigator.storage.persist) await navigator.storage.persist().catch(() => false);
  const files = await folder("files");
  const have = await present(files);
  const wanted = new Map();
  for (const b of builds) for (const f of b.files) if (!have.has(f.sha256)) wanted.set(f.sha256, f);
  const queue = [...wanted.values()];
  const total = queue.reduce((s, f) => s + f.size, 0);
  const { quota = 0, usage = 0 } = (await navigator.storage.estimate?.()) || {};
  if (quota && total > quota - usage) {
    throw new Error(`Not enough room: ${mb(total)} needed, ${mb(quota - usage)} free.`);
  }
  let done = 0;
  const worker = async () => {
    for (let f = queue.shift(); f; f = queue.shift()) {
      const r = await fetch(`${address}/pack/${f.sha256}`, { cache: "no-store" });
      if (!r.ok) throw new Error(`${f.path}: the computer answered ${r.status}`);
      const data = await r.arrayBuffer();
      if ((await sha256(data)) !== f.sha256) throw new Error(`${f.path} arrived damaged; try again.`);
      await writeFile(files, f.sha256, data);
      done += f.size;
      progress(done, total);
    }
  };
  await Promise.all(Array.from({ length: PARALLEL }, worker));
  const state = await readState();
  for (const b of builds) {
    state.builds[b.id] = { revision: b.revision, entry: b.entry, files: b.files, at: new Date().toISOString() };
  }
  await writeState(state);
  await sweep(state);
}

/** Remove builds from this device (all with no ids), and the files no build uses any more. */
export async function remove(ids = null) {
  const state = await readState();
  for (const id of ids || Object.keys(state.builds)) delete state.builds[id];
  await writeState(state);
  await sweep(state);
}

async function sweep(state) {
  const used = new Set(Object.values(state.builds).flatMap((b) => b.files.map((f) => f.sha256)));
  const files = await folder("files");
  for (const name of await present(files)) if (!used.has(name)) await files.removeEntry(name);
}

/** The room: used by drills on this device, the browser's quota, and whether it is kept. */
export async function room() {
  const state = await readState();
  const sizes = new Map();
  for (const b of Object.values(state.builds)) for (const f of b.files) sizes.set(f.sha256, f.size);
  const used = [...sizes.values()].reduce((s, x) => s + x, 0);
  const { quota = 0, usage = 0 } = (await navigator.storage.estimate?.()) || {};
  const persisted = (await navigator.storage.persisted?.()) ?? false;
  return { used, quota, usage, persisted, builds: Object.keys(state.builds).length };
}

export const mb = (bytes) => `${(bytes / 2 ** 20).toFixed(1)} MB`;
