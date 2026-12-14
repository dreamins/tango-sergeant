// Two phones in sync, stage B (P18 items 3, 4, 7, 8): the pairing code, the link between two
// phones with loss and delay, the drill list, and the one timeline.
import assert from "node:assert/strict";
import { test } from "node:test";
import { seal, open } from "../../app/clocklink.js";
import {
  ANCHOR_MS,
  contextTimeFor,
  driftVerdict,
  moved,
  nextRest,
  OUT_MS,
  rests,
  sharedForPage,
  songAt,
} from "../../app/pairclock.js";
import { codeAddresses, newKey, pairLink, parsePair, showKey, textLines } from "../../app/paircode.js";
import { canStart, drillRows, inventory, PARTNER_LACKS, PARTNER_OLDER, sendLabel } from "../../app/pairdrills.js";
import { BOTH_SAME_ROLE, LOST_MS, PairLink, UPDATE_APP } from "../../app/pairlink.js";
import { forPhone, newSession, receive } from "../../app/pairsession.js";

function rng(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// ---------- the pairing code ----------

test("the QR link and the text form both give the address, port and key", () => {
  const key = newKey(() => Uint8Array.from({ length: 24 }, (_, i) => i * 7));
  assert.match(key, /^[a-km-np-z2-9]{12}$/);
  const code = { addresses: ["192.168.43.1", "10.0.0.5"], port: 47100, key, ssid: "DIRECT-ab Phone", password: "p&ss=word" };
  const link = pairLink(code);
  assert.ok(link.startsWith("tangosergeant://pair?"));
  assert.deepEqual(parsePair(link), code);
  const [line] = textLines(code);
  assert.equal(line, `192.168.43.1:47100 ${showKey(key)}`);
  assert.deepEqual(parsePair(line), { addresses: ["192.168.43.1"], port: 47100, key, ssid: null, password: null });
  assert.deepEqual(parsePair(`  192.168.1.9   ${key.toUpperCase()}  `).addresses, ["192.168.1.9"]);
});

test("a wrong code says what is wrong", () => {
  assert.throws(() => parsePair(""), /Scan the code/);
  assert.throws(() => parsePair("192.168.1.9"), /address and the key/);
  assert.throws(() => parsePair("192.168.1.9:47100 abcd"), /12 letters/);
  assert.throws(() => parsePair("tangosergeant://pair?p=1&k=abcdefghjkmn"), /no address/);
  assert.throws(() => parsePair("tangosergeant://pair?a=1.2.3.4&k=abc"), /key is not right/);
});

test("the code carries the phone's Wi-Fi and hotspot addresses, not the mobile network", () => {
  const lines = ["rmnet_data0 10.64.3.9", "lo 127.0.0.1", "wlan0 192.168.1.5", "swlan0 192.168.43.1", "dummy0 169.254.1.1"];
  assert.deepEqual(codeAddresses(lines), ["192.168.1.5", "192.168.43.1"]);
});

// ---------- the link ----------

/**
 * Two ends on a simulated network: each packet is sealed and opened under a key (the native
 * side's and the computer's format), delayed and maybe lost. `wire.key` per direction lets a
 * test send under a wrong key.
 */
function pair({ loss = 0, delay = 5, seed = 1, hostInfo = {}, joinerInfo = {}, key = "abcdefghjkmn" } = {}) {
  let t = 0;
  const random = rng(seed);
  const queue = [];
  const events = { host: [], joiner: [] };
  const wire = { down: false, keys: { host: key, joiner: key }, dropped: 0 };
  const make = (role, listener, info) => {
    const link = new PairLink({
      role,
      listener,
      now: () => t,
      info: { content: "c1", builds: {}, ...info },
      send: (packet) => {
        if (wire.down || random() < loss) return;
        queue.push({ at: t + delay * (0.5 + random()), to: role === "host" ? "joiner" : "host", text: seal(wire.keys[role], packet) });
      },
      onEvent: (e) => events[role].push(e),
    });
    return link;
  };
  const ends = { host: make("host", true, hostInfo), joiner: make("joiner", false, joinerInfo) };
  const run = (ms) => {
    const end = t + ms;
    while (t < end) {
      t += 1;
      queue.sort((a, b) => a.at - b.at);
      while (queue.length && queue[0].at <= t) {
        const p = queue.shift();
        const m = open(key, p.text);
        if (m) ends[p.to].receive(m);
        else wire.dropped += 1;
      }
      if (t % 50 === 0) for (const e of Object.values(ends)) e.tick();
    }
  };
  ends.joiner.start();
  return { ends, events, run, wire, now: () => t };
}

test("pairing: the joiner's hello is answered and both ends are up", () => {
  const { ends, events, run } = pair({ hostInfo: { builds: { a: "r1" } }, joinerInfo: { builds: { b: "r2" } } });
  run(100);
  assert.equal(ends.host.state, "up");
  assert.equal(ends.joiner.state, "up");
  assert.deepEqual(ends.host.partner.builds, { b: "r2" });
  assert.deepEqual(ends.joiner.partner.builds, { a: "r1" });
  assert.equal(events.host.filter((e) => e.type === "up").length, 1);
});

test("another app build refuses pairing on both phones: Update the app", () => {
  const { ends, run } = pair({ joinerInfo: { content: "c2" } });
  run(200);
  assert.equal(ends.host.state, "refused");
  assert.equal(ends.host.why, UPDATE_APP);
  assert.equal(ends.joiner.state, "refused");
  assert.equal(ends.joiner.why, UPDATE_APP);
});

test("two phones that both took the same role refuse", () => {
  const { ends, run } = pair();
  ends.joiner.role = "host";
  run(200);
  assert.equal(ends.host.why, BOTH_SAME_ROLE);
});

test("a packet under a wrong key is dropped, and the link stays as it was", () => {
  const { ends, run, wire } = pair();
  run(100);
  wire.keys.joiner = "zzzzzzzzzzzz";
  const before = ends.host.seen.size;
  ends.joiner.post("pause", { rep: 0 });
  run(100);
  assert.ok(wire.dropped > 0);
  assert.equal(ends.host.seen.size, before);
});

test("with 30 % of packets lost, every message arrives exactly once", () => {
  for (const seed of [1, 2, 3, 4, 5]) {
    const { ends, events, run } = pair({ loss: 0.3, seed });
    run(3000);
    assert.equal(ends.joiner.state, "up", `seed ${seed}`);
    for (let i = 0; i < 20; i++) ends[i % 2 ? "host" : "joiner"].post("speed", { stage: "normal", i });
    run(4000);
    const got = (role) => events[role].filter((e) => e.type === "message").map((e) => e.m.i);
    assert.deepEqual(got("host").sort((a, b) => a - b), [0, 2, 4, 6, 8, 10, 12, 14, 16, 18], `seed ${seed}`);
    assert.deepEqual(got("joiner").sort((a, b) => a - b), [1, 3, 5, 7, 9, 11, 13, 15, 17, 19], `seed ${seed}`);
    assert.equal(ends.host.out.size + ends.joiner.out.size, 0);
  }
});

test("a lost link is noticed after LOST_MS of silence, retried quietly, and comes back", () => {
  const { ends, events, run, wire } = pair();
  run(100);
  wire.down = true;
  ends.host.post("pause", { rep: 1 }); // pressed while the link is down: it waits
  run(LOST_MS + 500);
  assert.equal(ends.joiner.state, "lost");
  assert.equal(ends.host.state, "lost");
  wire.down = false;
  run(1500);
  assert.equal(ends.joiner.state, "up");
  assert.ok(events.joiner.some((e) => e.type === "back"));
  assert.ok(events.joiner.some((e) => e.type === "message" && e.m.type === "pause" && e.m.rep === 1));
});

test("the shared clock is the listener's: the dialer adds its offset", () => {
  const { ends, run } = pair();
  run(10);
  ends.joiner.setClock({ offset: 1234.5 });
  assert.equal(ends.joiner.sharedNow() - ends.host.sharedNow(), 1234.5);
  ends.host.setClock({ offset: 99 }); // the listener's own offset stays 0
  assert.equal(ends.host.offset, 0);
  const m = ends.joiner.post("pause", { rep: 0 });
  assert.equal(m.sent, Math.round(ends.joiner.sharedNow()));
  assert.equal(m.from, "joiner");
});

test("a drill that arrives updates the partner's list", () => {
  const { ends, events, run } = pair();
  run(100);
  ends.joiner.setBuilds({ "t/seq1": "r9" });
  run(100);
  assert.deepEqual(ends.host.partner.builds, { "t/seq1": "r9" });
  assert.ok(events.host.some((e) => e.type === "partner"));
});

test("shared pause, resume and WHAT? over a lossy link end both phones in the same state", () => {
  for (const seed of [11, 12, 13]) {
    const { ends, run } = pair({ loss: 0.2, seed, delay: 20 });
    const sessions = { host: newSession(), joiner: newSession() };
    for (const role of ["host", "joiner"]) {
      ends[role].onEvent = (e) => {
        if (e.type === "message") sessions[role] = receive(sessions[role], e.m);
      };
    }
    const post = (role, type, fields) => {
      const m = ends[role].post(type, fields);
      sessions[role] = receive(sessions[role], m);
    };
    run(2000);
    post("host", "role", { role: "leader" });
    post("host", "drill", { drill: "t/seq1", track: "t" });
    run(500);
    post("host", "ready", { ready: true });
    post("joiner", "ready", { ready: true });
    run(1500);
    post("host", "start", { at: ends.host.sharedNow() + 3500 });
    run(5000);
    post("joiner", "pause", { rep: 1 });
    run(300);
    post("host", "what", { figure: "salida", at: ends.host.sharedNow() + 4000, rep: 1 });
    post("joiner", "resume", { at: ends.joiner.sharedNow() + 2500 });
    run(4000);
    assert.deepEqual(sessions.host.state, sessions.joiner.state, `seed ${seed}`);
    assert.equal(sessions.host.state.phase, "running");
    assert.equal(sessions.host.state.rep, 1);
    assert.deepEqual(forPhone(sessions.joiner.state, "joiner").drops, []); // WHAT? on the host drops nothing here
  }
});

// ---------- the drill list ----------

const group = (id, normal = "r1", half = "r1h") => ({
  id,
  normal: { id: `${id}`, revision: normal },
  half: half ? { id: `${id}-half`, revision: half } : null,
});

test("the drill list: both have it, the partner lacks it, or has another revision", () => {
  const groups = [group("t/seq1"), group("t/seq2"), group("t/seq3")];
  const partner = inventory([
    { id: "t/seq1", revision: "r1" },
    { id: "t/seq1-half", revision: "r1h" },
    { id: "t/seq3", revision: "OLD" },
    { id: "t/seq3-half", revision: "r1h" },
  ]);
  const files = [{ path: "a", sha256: "x", size: 3 * 2 ** 20 }];
  const local = {
    "t/seq2": { revision: "r1", files },
    "t/seq2-half": { revision: "r1h", files: [{ path: "b", sha256: "y", size: 2 ** 20 }] },
    "t/seq3": { revision: "r1", files, from: "partner" },
  };
  const [one, two, three] = drillRows(groups, partner, local);
  assert.equal(one.both, true);
  assert.equal(two.both, false);
  assert.equal(two.why, PARTNER_LACKS);
  assert.equal(two.send, true);
  assert.equal(sendLabel(two.size), "Send to partner (4.0 MB)");
  assert.equal(three.why, PARTNER_OLDER);
  assert.equal(three.send, false, "a received build cannot be sent on");
  assert.equal(drillRows(groups, partner, local, { host: false })[1].send, false, "only the host sends");
  assert.equal(canStart(groups[0], partner), true);
  assert.equal(canStart(groups[1], partner), false, "a drill one phone lacks cannot be started");
});

test("a build served by tango serve (no revision) matches the partner's build of that id", () => {
  const g = { id: "t/seq1", normal: { id: "t/seq1" }, half: null };
  assert.equal(canStart(g, { "t/seq1": "r5" }), true);
  assert.equal(canStart(g, {}), false);
});

// ---------- one timeline ----------

test("a shared instant maps to the context time that makes it heard then", () => {
  const m = { offset: 5000, tie: 120.5, pageOffset: 900, delay: 180, fine: 7 };
  const shared = 100_000;
  const ctx = contextTimeFor(shared, m);
  // Heard at: scheduled page time + delay - fine = the page time of the shared instant.
  const heardPage = ctx * 1000 + m.pageOffset + m.delay - m.fine;
  assert.ok(Math.abs(sharedForPage(heardPage, m) - shared) < 1e-6);
  assert.equal(songAt(103_000, { at: 100_000, from: 12 }), 15);
});

test("two phones with different clocks and delays hear a shared instant together", () => {
  const random = rng(3);
  for (let k = 0; k < 50; k++) {
    // The truth, against a common time T (ms): each phone's link clock reads T + link0, its page
    // clock T + page0, and its audio clock is at T + ctx0 * 1000 (ms) as the sound leaves the
    // output; its dancer hears that sound `delay` later.
    const phone = () => ({ link0: random() * 1e7, page0: random() * 1e6, ctx0: random() * 1e3, delay: 20 + random() * 300 });
    const a = phone();
    const b = phone();
    const shared = (T) => T + a.link0; // the listener's (a's) link clock
    const mapping = (p) => ({
      offset: a.link0 - p.link0, // shared minus this phone's link clock
      tie: p.link0 - p.page0, // link minus page
      pageOffset: p.page0 - p.ctx0 * 1000, // page minus context time at output
      delay: p.delay,
    });
    const T = 50_000 + random() * 1e5;
    // The common time the dancer hears a sound scheduled for the shared instant of T.
    const heard = (p) => contextTimeFor(shared(T), mapping(p)) * 1000 - p.ctx0 * 1000 + p.delay;
    assert.ok(Math.abs(heard(a) - T) < 1e-6);
    assert.ok(Math.abs(heard(b) - T) < 1e-6);
  }
});

test("drift: the sound's move since the anchor, and the pair's verdict", () => {
  const anchor = { pageOffset: 100, offset: 50, tie: 3 };
  assert.equal(moved(anchor, { pageOffset: 104, offset: 52, tie: 3 }), 6);
  assert.equal(driftVerdict(6, 0), "ok");
  assert.equal(driftVerdict(ANCHOR_MS + 1, 0), "anchor");
  assert.equal(driftVerdict(10, 10 - OUT_MS - 1), "out");
});

// A timeline: grid beats every 0.5 s, two repetitions of a 4-step figure each with a count-in,
// a padding step after the first.
function timeline() {
  const beats = Array.from({ length: 80 }, (_, i) => i * 0.5);
  const step = (rep, count, figure, k) => ({ type: "step", rep, count, counts: 1, time: beats[count], figure, key: `${figure}/${k}` });
  const events = [
    { type: "count", at: beats[2], rep: 0 },
    ...[0, 1, 2, 3].map((k) => step(0, 10 + k, figure(k), k)),
    step(0, 14, null, 0),
    { type: "count", at: beats[20], rep: 1 },
    ...[0, 1, 2, 3].map((k) => step(1, 28 + k, figure(k), k)),
  ];
  function figure() {
    return "salida";
  }
  return { grid: { beats, phrases: beats.filter((_, i) => i % 8 === 0), free: [] }, drill: { half_time: false }, events };
}

test("'Link lost' waits for the next rest, never inside a figure", () => {
  const tl = timeline();
  const r = rests(tl);
  assert.deepEqual(r, [
    [7, 10], // after the figure, through its padding, to the next count-in
    [16, Infinity], // after the last step
  ]);
  assert.equal(nextRest(tl, 5.2), 7); // lost inside the figure: said when it ends
  assert.equal(nextRest(tl, 8), 8); // lost in the rest: said at once
  assert.equal(nextRest(tl, 9.5), 16); // too little rest left: after the second repetition
  assert.equal(nextRest(tl, 11), 16); // in the count-in: not there either
  assert.equal(nextRest(tl, 14.2), 16);
});
