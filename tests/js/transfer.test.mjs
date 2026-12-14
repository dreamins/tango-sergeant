// Sending a drill to the partner (P18 item 10): the hash check, nothing half-received, resume.
import assert from "node:assert/strict";
import { test } from "node:test";
import { DAMAGED, fromBase64, Receiver, Sender, sha256Hex, toBase64 } from "../../app/transfer.js";

function rng(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function bytes(n, seed) {
  const r = rng(seed);
  return Uint8Array.from({ length: n }, () => Math.floor(r() * 256));
}

/** A build of `sizes` files, and its files' bytes by hash. */
function build(id, sizes, seed = 1) {
  const blobs = new Map();
  const files = sizes.map((size, i) => {
    const b = bytes(size, seed * 100 + i);
    const sha = sha256Hex(b);
    blobs.set(sha, b);
    return { path: `out/t/${id}-${i}.bin`, size, sha256: sha };
  });
  return { build: { id, revision: `rev-${id}`, entry: { id, sequence: "seq1" }, fingerprint: "fp", files }, blobs };
}

/** The pack store's rules in memory: a build is listed only at commit. */
class MemoryStore {
  constructor() {
    this.files = new Map();
    this.builds = {};
    this.incoming = null;
    this.puts = [];
  }
  has(sha) {
    return this.files.has(sha);
  }
  put(sha, data) {
    this.puts.push(sha);
    this.files.set(sha, data);
  }
  begin(builds) {
    this.incoming = builds.map((b) => b.id);
  }
  commit(builds) {
    for (const b of builds) this.builds[b.id] = { ...b, from: "partner" };
    this.incoming = null;
  }
  abort() {
    this.incoming = null;
  }
  playable(id) {
    const b = this.builds[id];
    return Boolean(b) && b.files.every((f) => this.files.has(f.sha256));
  }
}

/**
 * A host and a joiner over a lossy wire: `cut(packet)` may drop packets. Returns the parts the
 * joiner asked for and the receiver's events.
 */
function wire({ blobs, store, loss = 0, seed = 1, corrupt = null, cutAfter = Infinity }) {
  let t = 0;
  const random = rng(seed);
  const queue = [];
  const events = [];
  let parts = 0;
  const deliver = (to, p) => {
    if (random() < loss) return;
    queue.push({ to, p: JSON.parse(JSON.stringify(p)) });
  };
  const sender = new Sender({
    send: (p) => deliver("joiner", p),
    read: (f) => {
      const b = blobs.get(f.sha256);
      if (corrupt === f.sha256) {
        const bad = b.slice();
        bad[0] ^= 0xff;
        return bad;
      }
      return b;
    },
  });
  const receiver = new Receiver({
    store,
    send: (p) => deliver("host", p),
    tell: (c) => events.push({ told: c }),
    now: () => t,
    onEvent: (e) => events.push(e),
  });
  const run = async (ms) => {
    for (let k = 0; k < ms; k += 10) {
      t += 10;
      while (queue.length) {
        const { to, p } = queue.shift();
        if (to === "host") await sender.onPacket(p);
        else {
          if (p.type === "part" && ++parts > cutAfter) continue; // the link is cut
          await receiver.onPacket(p);
        }
      }
      if (k % 100 === 0) receiver.tick();
    }
  };
  return { sender, receiver, events, run, parts: () => parts };
}

test("a build arrives whole, each file checked, and is listed only then", async () => {
  const { build: b, blobs } = build("t/seq1", [5000, 960, 0, 123_456]);
  const store = new MemoryStore();
  const w = wire({ blobs, store, loss: 0.15, seed: 4 });
  w.receiver.onOffer(w.sender.offer(1, [b], "Seq 1"));
  await w.run(20_000);
  assert.ok(store.playable("t/seq1"));
  assert.equal(store.builds["t/seq1"].from, "partner");
  for (const f of b.files) assert.deepEqual(store.files.get(f.sha256), blobs.get(f.sha256));
  assert.ok(w.events.some((e) => e.told?.kind === "done" && e.told.ok));
});

test("a file with a wrong hash is refused, never kept, and the transfer fails", async () => {
  const { build: b, blobs } = build("t/seq2", [3000, 4000]);
  const store = new MemoryStore();
  const bad = b.files[1].sha256;
  const w = wire({ blobs, store, corrupt: bad });
  w.receiver.onOffer(w.sender.offer(1, [b]));
  await w.run(5000);
  assert.equal(store.has(bad), false);
  assert.equal(store.builds["t/seq2"], undefined);
  assert.equal(w.events.filter((e) => e.type === "refused").length, 2);
  assert.ok(w.events.some((e) => e.type === "failed" && e.why === DAMAGED));
  assert.ok(w.events.some((e) => e.told?.kind === "done" && e.told.ok === false));
});

test("a transfer cut half way leaves nothing playable, and resumes with only the missing files", async () => {
  const { build: b, blobs } = build("t/seq3", [9600, 9600, 9600, 9600]);
  const store = new MemoryStore();
  const first = wire({ blobs, store, cutAfter: 25 });
  first.receiver.onOffer(first.sender.offer(1, [b]));
  await first.run(3000);
  first.receiver.stop();
  assert.equal(store.builds["t/seq3"], undefined, "not listed");
  assert.equal(store.playable("t/seq3"), false);
  const kept = [...store.files.keys()];
  assert.ok(kept.length >= 1 && kept.length < 4, `kept ${kept.length}`);
  // Sent again: only what is missing is asked for.
  const asked = [];
  const again = wire({ blobs, store });
  const onPacket = again.sender.onPacket.bind(again.sender);
  again.sender.onPacket = (p) => {
    if (p.type === "get") asked.push(p.sha);
    return onPacket(p);
  };
  again.receiver.onOffer(again.sender.offer(2, [b]));
  await again.run(5000);
  assert.ok(store.playable("t/seq3"));
  for (const sha of kept) assert.equal(asked.includes(sha), false, "a file already here is not sent again");
});

test("files the joiner already holds are not sent again", async () => {
  const { build: b, blobs } = build("t/seq4", [2000, 3000]);
  const store = new MemoryStore();
  store.files.set(b.files[0].sha256, blobs.get(b.files[0].sha256));
  const w = wire({ blobs, store });
  w.receiver.onOffer(w.sender.offer(1, [b]));
  await w.run(3000);
  assert.deepEqual(store.puts, [b.files[1].sha256]);
  assert.ok(store.playable("t/seq4"));
});

test("the host serves only files of what it offered", async () => {
  const { build: b, blobs } = build("t/seq5", [100]);
  const sent = [];
  const sender = new Sender({ send: (p) => sent.push(p), read: (f) => blobs.get(f.sha256) });
  sender.offer(1, [b]);
  await sender.onPacket({ type: "get", t: 1, sha: "0".repeat(64), i: 0, n: 4 });
  await sender.onPacket({ type: "get", t: 9, sha: b.files[0].sha256, i: 0, n: 4 });
  assert.equal(sent.length, 0);
  await sender.onPacket({ type: "get", t: 1, sha: b.files[0].sha256, i: 0, n: 4 });
  assert.equal(sent.length, 1);
});

test("base64 round trip", () => {
  const b = bytes(70_000, 9);
  assert.deepEqual(fromBase64(toBase64(b)), b);
});
