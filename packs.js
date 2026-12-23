// Drill packs (SPEC section 11, "Drill packs: the music is downloaded into the app").
//
// The app has no music. The owner's drills arrive as a pack from his own computer
// (`tango serve --pack`, over his private network): a manifest at <address>/pack/manifest.json
// and every file at <address>/pack/<sha256>. The builds he picks are downloaded, each file is
// checked against its hash, and kept in the origin private file system:
//
//   packs/state.json        the source address and the builds on this device (a build sent by
//                           the partner's phone has from: "partner"; files arriving from it
//                           are listed in incoming until the build is whole)
//   packs/files/<sha256>    the files, once each however many builds use them
//
// A build is listed only when every file of it is here and checked, so a download that stops
// half way never plays; the next one fetches only what is missing. `packFetch` serves the app's
// own requests for those files from here, so drills play with no network.

const DIR = "packs";
const PARALLEL = 6;
const TYPES = { json: "application/json", opus: "audio/ogg", ogg: "audio/ogg", mp3: "audio/mpeg" };

export const PRIVACY =
  "Drill packs contain music recordings. They are for your own devices and the partner you dance with. Don't share a pack or its address.";

export const supported = () => Boolean(globalThis.navigator?.storage?.getDirectory);

async function folder(...names) {
  let dir = await navigator.storage.getDirectory();
  for (const name of [DIR, ...names]) dir = await dir.getDirectoryHandle(name, { create: true });
  return dir;
}

/**
 * The device's state; empty only when there is none yet. A read that fails otherwise (the file
 * replaced under it by a write at the same moment, as the automatic update does at start) is
 * tried again, then throws: an empty state written back would forget every drill.
 */
async function readState() {
  for (let attempt = 0; ; attempt++) {
    try {
      const file = await (await (await folder()).getFileHandle("state.json")).getFile();
      return JSON.parse(await file.text());
    } catch (err) {
      if (err?.name === "NotFoundError") return { source: null, builds: {} };
      if (attempt >= 5) throw err;
      await new Promise((resolve) => setTimeout(resolve, 40 * (attempt + 1)));
    }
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
  return Object.values(state.builds).map((b) => ({
    ...b.entry,
    fingerprint: b.fingerprint || null,
    revision: b.revision,
    from: b.from || null,
  }));
}

/** {build id: {revision, files, from}} of the builds on this device (pairdrills.js). */
export async function localIndex() {
  if (!supported()) return {};
  const state = await readState();
  return Object.fromEntries(
    Object.entries(state.builds).map(([id, b]) => [id, { revision: b.revision, files: b.files, from: b.from || null }]),
  );
}

/** The manifest entries of builds on this device, as a pack lists them (to send to the partner). */
export async function packEntries(ids) {
  const state = await readState();
  return ids
    .filter((id) => state.builds[id])
    .map((id) => ({ id, ...state.builds[id] }));
}

/** A file of this device's packs by its SHA-256, as bytes. */
export async function readPackFile(sha) {
  const file = await (await (await folder("files")).getFileHandle(sha)).getFile();
  return new Uint8Array(await file.arrayBuffer());
}

/**
 * The store a drill from the partner's phone arrives into (transfer.js): each file is written as
 * it comes and checked, but the builds are listed only at commit, marked from: "partner". The
 * files of a transfer under way are kept by the sweep, so one that stops resumes with what is
 * missing.
 */
export function partnerStore() {
  const shas = (builds) => builds.flatMap((b) => b.files.map((f) => f.sha256));
  return {
    async has(sha) {
      try {
        await (await folder("files")).getFileHandle(sha);
        return true;
      } catch {
        return false;
      }
    },
    async put(sha, bytes) {
      await writeFile(await folder("files"), sha, bytes);
    },
    async begin(builds) {
      if (navigator.storage.persist) await navigator.storage.persist().catch(() => false);
      await roomFor(builds.reduce((s, b) => s + size(b.files), 0));
      const state = await readState();
      state.incoming = [...new Set([...(state.incoming || []), ...shas(builds)])];
      await writeState(state);
    },
    async commit(builds) {
      const state = await readState();
      for (const b of builds) keep(state, b, "partner");
      const done = new Set(shas(builds));
      state.incoming = (state.incoming || []).filter((s) => !done.has(s));
      await writeState(state);
    },
    async abort() {
      // nothing is listed; the files already checked stay in incoming for the next try
    },
  };
}

// ---------- the source ----------

export function cleanAddress(text) {
  let address = text.trim().replace(/\/+$/, "").replace(/\/pack$/, "");
  // Typed on a phone: the scheme can be left out, and the keyboard capitalises the first letter.
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(address)) address = `https://${address}`;
  address = address.replace(/^[a-z]+:\/\/[^/]+/i, (origin) => origin.toLowerCase());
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
    throw new Error(
      `Can't reach ${address} (${err.message}). Check the address, that the computer runs ` +
        "`tango serve --pack`, and that Tailscale is on here. The drills on this device still work.",
    );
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

/**
 * Each build's state on this device: ready, update, missing for the manifest's builds; gone for
 * a build on the device the source no longer has (it stays playable until deleted).
 */
export function buildStates(manifest, state) {
  const rows = manifest.builds.map((b) => {
    const here = state.builds[b.id];
    return { build: b, state: !here ? "missing" : here.revision === b.revision ? "ready" : "update" };
  });
  const listed = new Set(manifest.builds.map((b) => b.id));
  for (const [id, here] of Object.entries(state.builds)) {
    if (!listed.has(id)) rows.push({ build: { id, ...here, ...here.entry, size: size(here.files) }, state: "gone" });
  }
  return rows;
}

const size = (files) => files.reduce((s, f) => s + f.size, 0);

/**
 * Whether the app can play a build: its sequence is here and is the one the drill was made from
 * (the pack records the sequence's fingerprint). "" when it can, else why not.
 */
export function mismatch(build, sequences) {
  const seq = sequences?.[build.sequence || build.entry?.sequence];
  if (!seq) return "This drill was made for a different version of the app. Rebuild the pack.";
  if (build.fingerprint && seq.fingerprint && build.fingerprint !== seq.fingerprint) {
    return "This drill was made for a different version of the app. Rebuild the pack.";
  }
  return "";
}

// ---------- a file pack (`tango pack --file`): a zip of manifest.json and files/<sha256> ----------

const u16 = (v, at) => v.getUint16(at, true);
const u32 = (v, at) => v.getUint32(at, true);

/**
 * The entries of a zip `blob` (a File), read from its central directory without loading the
 * whole file: name -> { read() -> ArrayBuffer }. Stored and deflated entries.
 */
export async function readZip(blob) {
  const tailSize = Math.min(blob.size, 65557);
  const tail = new DataView(await blob.slice(blob.size - tailSize).arrayBuffer());
  let end = -1;
  for (let i = tailSize - 22; i >= 0; i--) {
    if (u32(tail, i) === 0x06054b50) {
      end = i;
      break;
    }
  }
  if (end < 0) throw new Error("That file is not a drill pack.");
  const count = u16(tail, end + 10);
  const dirSize = u32(tail, end + 12);
  const dirAt = u32(tail, end + 16);
  const dir = new DataView(await blob.slice(dirAt, dirAt + dirSize).arrayBuffer());
  const names = new TextDecoder();
  const entries = new Map();
  for (let i = 0, p = 0; i < count; i++) {
    if (u32(dir, p) !== 0x02014b50) throw new Error("That drill pack is damaged.");
    const method = u16(dir, p + 10);
    const packed = u32(dir, p + 20);
    const n = u16(dir, p + 28);
    const skip = n + u16(dir, p + 30) + u16(dir, p + 32);
    const local = u32(dir, p + 42);
    const name = names.decode(new Uint8Array(dir.buffer, dir.byteOffset + p + 46, n));
    entries.set(name, {
      async read() {
        const head = new DataView(await blob.slice(local, local + 30).arrayBuffer());
        const start = local + 30 + u16(head, 26) + u16(head, 28);
        const data = blob.slice(start, start + packed);
        if (method === 0) return data.arrayBuffer();
        if (method === 8) return new Response(data.stream().pipeThrough(new DecompressionStream("deflate-raw"))).arrayBuffer();
        throw new Error("That drill pack is packed in a way this app cannot read.");
      },
    });
    p += 46 + skip;
  }
  return entries;
}

function checkManifest(m) {
  if (m?.format !== 1 || !m.private || !Array.isArray(m.builds)) throw new Error("That is not a drill pack this app can read.");
  return m;
}

/** A file pack's manifest and entries, and whether it is the pack already on this device. */
export async function openPackFile(file) {
  const entries = await readZip(file);
  const head = entries.get("manifest.json");
  if (!head) throw new Error("That file is not a drill pack.");
  const manifest = checkManifest(JSON.parse(new TextDecoder().decode(await head.read())));
  const state = await readState();
  const other = Boolean(state.source?.id && state.source.id !== manifest.id && Object.keys(state.builds).length);
  return { manifest, entries, name: file.name, other };
}

/**
 * Import everything a file pack holds (SPEC 11: importing takes all it holds). The same pack id
 * is an update of the same pack; another one replaces the list (the caller has asked first).
 */
export async function importPack({ manifest, entries, name, other }, progress = () => {}) {
  if (navigator.storage.persist) await navigator.storage.persist().catch(() => false);
  const files = await folder("files");
  const have = await present(files);
  const wanted = new Map();
  for (const b of manifest.builds) for (const f of b.files) if (!have.has(f.sha256)) wanted.set(f.sha256, f);
  const total = size([...wanted.values()]);
  await roomFor(total);
  let done = 0;
  for (const f of wanted.values()) {
    const entry = entries.get(`files/${f.sha256}`);
    if (!entry) throw new Error(`The pack is missing ${f.path}. Make it again with tango pack --file.`);
    const data = await entry.read();
    if ((await sha256(data)) !== f.sha256) throw new Error(`${f.path} is damaged in the pack file.`);
    await writeFile(files, f.sha256, data);
    done += f.size;
    progress(done, total);
  }
  const state = await readState();
  if (other) state.builds = {};
  for (const b of manifest.builds) keep(state, b);
  state.source = { file: name, checked: new Date().toISOString(), id: manifest.id };
  await writeState(state);
  await sweep(state);
}

function keep(state, b, from = null) {
  state.builds[b.id] = {
    revision: b.revision,
    entry: b.entry,
    files: b.files,
    fingerprint: b.fingerprint || null,
    at: new Date().toISOString(),
    ...(from ? { from } : {}),
  };
  if (state.declined) state.declined = state.declined.filter((id) => id !== b.id); // wanted again
}

async function roomFor(total) {
  const { quota = 0, usage = 0 } = (await navigator.storage.estimate?.()) || {};
  if (quota && total > quota - usage) {
    throw new Error(`Not enough room: ${mb(total)} needed, ${mb(quota - usage)} free.`);
  }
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
  const total = size(queue);
  await roomFor(total);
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
  for (const b of builds) keep(state, b);
  await writeState(state);
  await sweep(state);
}

/**
 * Remove builds from this device (all with no ids), and the files no build uses any more. A
 * build removed here is not fetched again by the automatic update; downloading it by hand
 * takes it back.
 */
export async function remove(ids = null) {
  const state = await readState();
  const declined = new Set(state.declined || []);
  for (const id of ids || Object.keys(state.builds)) {
    delete state.builds[id];
    declined.add(id);
  }
  state.declined = [...declined];
  await writeState(state);
  await sweep(state);
}

// ---------- the automatic update (owner decision, 2026-12-09: "we need to have pack autoupdates") ----------

/**
 * What the automatic update fetches from `manifest`: every build on the device whose revision
 * changed, and every build the pack has that this device has not got and was not deleted here.
 */
export function autoPicks(manifest, state) {
  const declined = new Set(state.declined || []);
  return manifest.builds.filter((b) => {
    const here = state.builds[b.id];
    return here ? here.revision !== b.revision : !declined.has(b.id);
  });
}

/**
 * With an address source: read its manifest and download what `autoPicks` chooses. Returns the
 * builds fetched (empty when nothing changed). Throws when the computer cannot be reached or a
 * download fails; what was already here is kept and still plays.
 */
export async function autoUpdate(progress = () => {}) {
  if (!supported()) return [];
  const { source } = await readState();
  if (!source?.address) return [];
  const manifest = await readSource(source.address);
  const picks = autoPicks(manifest, await readState());
  if (picks.length) await download(source.address, picks, progress);
  return picks;
}

async function sweep(state) {
  const used = new Set(Object.values(state.builds).flatMap((b) => b.files.map((f) => f.sha256)));
  for (const sha of state.incoming || []) used.add(sha); // a drill still arriving from the partner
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
