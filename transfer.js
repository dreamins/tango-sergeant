// Sending a drill to the partner's phone (SPEC 11, "Sending a drill to the partner"; P18 item
// 10). DOM-free: the link (pairlink.js) carries the packets, the store is handed in.
//
// The host offers builds by the hash of a small JSON of them (their manifest entries: id,
// revision, the library entry, fingerprint, files with size and SHA-256). The joiner pulls that
// JSON as it pulls every file: by SHA-256, in chunks, asking again for what has not come. It
// checks the JSON's hash, works out which files it lacks (a file it holds already is not sent
// again), pulls each, checks each hash before it is kept (a wrong one is refused, asked once
// more, then the transfer fails), and lists the builds only when every file is here. A transfer
// that stops leaves the files already checked; the next offer pulls only the rest.
//
//   host   -> offer {t, sha, size, title}   (a control, resent until it arrives)
//   joiner -> get {t, sha, i, n}            chunks i .. i+n-1 of a file
//   host   -> part {t, sha, i, d}           one chunk, base64
//   joiner -> done {t, ok, why}             (a control)
//
// The store: has(sha), put(sha, bytes), begin(builds) (the files arriving are kept by the
// store's sweep), commit(builds) (listed: "From your partner"), abort(builds).

import { sha256 } from "./hmac.js?v=5b19aa4f358c";

export const CHUNK = 960; // bytes: a part packet stays inside one 1500-byte datagram
export const WINDOW = 64; // chunks asked for and not yet come
export const RANGE = 16; // chunks asked for in one get
export const RETRY_MS = 800;
export const STALL_MS = 15000;
export const DAMAGED = "A file arrived damaged twice. Try sending again.";
export const STALLED = "The transfer stopped. Send again: what has arrived is kept.";

const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
export const sha256Hex = (bytes) => hex(sha256(bytes));

export function toBase64(bytes) {
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

export function fromBase64(text) {
  const s = atob(text);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out;
}

const chunks = (size, chunk) => Math.max(1, Math.ceil(size / chunk));

/** What the host offers: the builds' entries as the bytes the joiner pulls and checks. */
export function offerOf(builds) {
  const meta = builds.map((b) => ({
    id: b.id,
    revision: b.revision,
    entry: b.entry,
    fingerprint: b.fingerprint ?? null,
    files: b.files.map((f) => ({ path: f.path, size: f.size, sha256: f.sha256 })),
  }));
  const bytes = new TextEncoder().encode(JSON.stringify(meta));
  return { bytes, sha: sha256Hex(bytes), size: bytes.length, total: meta.reduce((s, b) => s + b.files.reduce((t, f) => t + f.size, 0), 0) };
}

/** The host's side: answers the joiner's gets for the files of what it offered, and nothing else. */
export class Sender {
  /** send(packet); read(file) -> Uint8Array for a file entry {path, sha256, size}. */
  constructor({ send, read, chunk = CHUNK }) {
    this.send = send;
    this.read = read;
    this.chunk = chunk;
    this.offers = new Map(); // t -> {meta bytes, sha, files: Map(sha -> file)}
    this.cache = new Map(); // sha -> Promise<Uint8Array>
    this.sent = 0;
  }

  /** Register an offer of `builds` under transfer id `t`: returns the control to tell. */
  offer(t, builds, title = "") {
    const o = offerOf(builds);
    const files = new Map();
    for (const b of builds) for (const f of b.files) files.set(f.sha256, f);
    this.offers.set(t, { ...o, files });
    return { kind: "offer", t, sha: o.sha, size: o.size, total: o.total, title };
  }

  bytesOf(offer, sha) {
    if (sha === offer.sha) return Promise.resolve(offer.bytes);
    const f = offer.files.get(sha);
    if (!f) return null;
    if (!this.cache.has(sha)) {
      if (this.cache.size > 4) this.cache.delete(this.cache.keys().next().value);
      this.cache.set(sha, Promise.resolve(this.read(f)));
    }
    return this.cache.get(sha);
  }

  /** A get from the joiner. */
  async onPacket(p) {
    if (p.type !== "get") return;
    const offer = this.offers.get(p.t);
    const pending = offer && this.bytesOf(offer, p.sha);
    if (!pending) return; // not offered: never sent
    const bytes = await pending;
    const n = Math.min(Number(p.n) || 1, RANGE * 2);
    const first = Math.max(0, Number(p.i) || 0);
    for (let i = first; i < first + n && i * this.chunk < Math.max(bytes.length, 1); i++) {
      const part = bytes.subarray(i * this.chunk, (i + 1) * this.chunk);
      this.send({ type: "part", t: p.t, sha: p.sha, i, d: toBase64(part) });
      this.sent += part.length;
    }
  }
}

/** The joiner's side. */
export class Receiver {
  /**
   * store (see the top); send(packet); tell(control): a control that must arrive; now(): ms;
   * onEvent({type: "progress" | "done" | "failed", ...}); hash(bytes) -> hex.
   */
  constructor({ store, send, tell, now, onEvent = () => {}, hash = sha256Hex, chunk = CHUNK, window = WINDOW }) {
    Object.assign(this, { store, send, tell, now, onEvent, hash, chunk, window });
    this.job = null;
  }

  /** An offer from the host: a control {kind: "offer", t, sha, size, total, title}. */
  onOffer(c) {
    if (this.job && this.job.t === c.t) return; // already on it
    this.job = {
      t: c.t,
      title: c.title || "",
      total: c.total || 0,
      done: 0,
      queue: [{ sha: c.sha, size: c.size, meta: true }],
      file: null,
      builds: null,
      failures: 0,
      progressAt: this.now(),
    };
    this.next();
  }

  next() {
    const job = this.job;
    const f = job.queue.shift();
    if (!f) return this.finish();
    job.file = { ...f, n: chunks(f.size, this.chunk), parts: new Map(), asked: new Map() };
    this.pull();
  }

  pull() {
    const file = this.job?.file;
    if (!file) return;
    const t = this.now();
    const wanted = [];
    for (let i = 0; i < file.n && wanted.length + file.asked.size < this.window; i++) {
      if (!file.parts.has(i) && !file.asked.has(i)) wanted.push(i);
    }
    for (let k = 0; k < wanted.length; ) {
      let j = k;
      while (j + 1 < wanted.length && wanted[j + 1] === wanted[j] + 1 && j - k + 1 < RANGE) j++;
      for (let x = k; x <= j; x++) file.asked.set(wanted[x], t);
      this.send({ type: "get", t: this.job.t, sha: file.sha, i: wanted[k], n: j - k + 1 });
      k = j + 1;
    }
  }

  /** A part from the host. */
  async onPacket(p) {
    const job = this.job;
    const file = job?.file;
    if (p.type !== "part" || !file || p.t !== job.t || p.sha !== file.sha || file.parts.has(p.i)) return;
    if (!Number.isInteger(p.i) || p.i < 0 || p.i >= file.n) return;
    file.parts.set(p.i, fromBase64(p.d || ""));
    file.asked.delete(p.i);
    job.progressAt = this.now();
    if (file.parts.size < file.n) return this.pull();
    const bytes = new Uint8Array(file.size);
    for (let i = 0; i < file.n; i++) bytes.set(file.parts.get(i).subarray(0, Math.max(0, file.size - i * this.chunk)), i * this.chunk);
    job.file = null;
    if (bytes.length !== file.size || this.hash(bytes) !== file.sha) return this.refused(file);
    if (file.meta) return this.planned(bytes);
    await this.store.put(file.sha, bytes);
    job.done += file.size;
    this.onEvent({ type: "progress", done: job.done, total: job.total, title: job.title });
    this.next();
  }

  /** A file whose hash is wrong is never kept: asked once more, then the transfer fails. */
  refused(file) {
    const job = this.job;
    job.failures += 1;
    this.onEvent({ type: "refused", sha: file.sha });
    if (job.failures >= 2) return this.fail(DAMAGED);
    job.queue.unshift({ sha: file.sha, size: file.size, meta: file.meta });
    this.next();
  }

  async planned(bytes) {
    const job = this.job;
    let builds;
    try {
      builds = JSON.parse(new TextDecoder().decode(bytes));
      if (!Array.isArray(builds) || !builds.every((b) => b.id && Array.isArray(b.files))) throw new Error("bad");
    } catch {
      return this.fail(DAMAGED);
    }
    job.builds = builds;
    const missing = new Map();
    for (const b of builds) {
      for (const f of b.files) if (!missing.has(f.sha256) && !(await this.store.has(f.sha256))) missing.set(f.sha256, f);
    }
    job.total = [...missing.values()].reduce((s, f) => s + f.size, 0);
    job.done = 0;
    job.queue = [...missing.values()].map((f) => ({ sha: f.sha256, size: f.size }));
    await this.store.begin(builds);
    this.onEvent({ type: "progress", done: 0, total: job.total, title: job.title, files: job.queue.length });
    this.next();
  }

  async finish() {
    const job = this.job;
    await this.store.commit(job.builds);
    this.job = null;
    this.tell({ kind: "done", t: job.t, ok: true });
    this.onEvent({ type: "done", builds: job.builds.map((b) => b.id), title: job.title });
  }

  fail(why) {
    const job = this.job;
    this.job = null;
    if (job?.builds) this.store.abort(job.builds);
    this.tell({ kind: "done", t: job?.t, ok: false, why });
    this.onEvent({ type: "failed", why });
  }

  /** Called every few hundred ms: asks again for chunks that have not come; gives up on a stall. */
  tick() {
    const file = this.job?.file;
    if (!file) return;
    const t = this.now();
    if (t - this.job.progressAt > STALL_MS) {
      this.job = null;
      this.onEvent({ type: "failed", why: STALLED });
      return;
    }
    for (const [i, at] of file.asked) if (t - at > RETRY_MS) file.asked.delete(i);
    this.pull();
  }

  /** The link was lost or the session ended: stop; what has arrived and been checked stays. */
  stop() {
    this.job = null;
  }
}
