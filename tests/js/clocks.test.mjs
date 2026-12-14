import assert from "node:assert/strict";
import { createHmac, createHash, randomBytes } from "node:crypto";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { open, parsePeer, seal, httpExchange } from "../../app/clocklink.js";
import { audioClock, drift, exchangeStats, tie, verdict } from "../../app/clocks.js";
import { hmacHex, sha256 } from "../../app/hmac.js";

const fixture = JSON.parse(readFileSync(new URL("./clock_samples.json", import.meta.url), "utf8"));
const close = (a, b, tol = 1e-6) => assert.ok(Math.abs(a - b) <= tol, `${a} vs ${b}`);

test("SHA-256 and HMAC-SHA256 match Node's", () => {
  for (const n of [0, 1, 55, 56, 63, 64, 65, 200, 1000]) {
    const data = randomBytes(n);
    assert.equal(Buffer.from(sha256(data)).toString("hex"), createHash("sha256").update(data).digest("hex"));
  }
  for (const key of ["abcdefghjkmn", "k".repeat(100)]) {
    const msg = '{"v":1,"type":"clock","seq":3,"t1":1234567890123}';
    assert.equal(hmacHex(key, msg), createHmac("sha256", key).update(msg).digest("hex"));
  }
});

test("a packet opens with its key and with no other", () => {
  const p = seal("abcdefghjkmn", { seq: 1, t1: 5 });
  assert.deepEqual(open("abcdefghjkmn", p), { seq: 1, t1: 5 });
  assert.equal(open("abcdefghjkmz", p), null);
  assert.equal(open("abcdefghjkmn", `${p.slice(0, 70)}9${p.slice(71)}`), null);
  assert.equal(open("abcdefghjkmn", "short"), null);
});

test("the stats match tango sync peer's on the same round trips", () => {
  const s = exchangeStats(fixture.samples);
  for (const k of ["n", "least", "median", "p95", "offset", "agree", "best", "at"]) {
    close(s[k], fixture.stats[k]);
  }
  const d = drift(fixture.points);
  close(d.ratePpm, fixture.drift.rate_ppm);
  close(d.scatter, fixture.drift.scatter);
  close(d.moved, fixture.drift.moved);
  assert.equal(verdict(s), "");
});

test("pairing refuses a least round trip over 30 ms, or 8 best apart by over 5 ms", () => {
  const slow = fixture.samples.map((x) => ({ ...x, t4: x.t4 + 31_000 })); // a delayed socket
  assert.match(verdict(exchangeStats(slow)), /least round trip 3\d\.\d ms, over 30/);
  const shaky = fixture.samples.map((x, i) => ({ ...x, t2: x.t2 + (i % 2 ? 6000 : 0), t3: x.t3 + (i % 2 ? 6000 : 0) }));
  assert.match(verdict(exchangeStats(shaky)), /disagree by/);
  assert.match(verdict(exchangeStats(fixture.samples.slice(0, 5))), /only 5 answers/);
});

test("the audio clock's rate and scatter come back from synthetic readings", () => {
  const readings = [{ contextTime: 0, performanceTime: 0 }];
  for (let i = 0; i < 600; i++) {
    const p = 1000 + i * 100; // ms, every 100 ms for a minute
    const jitter = (i % 3) - 1; // -1, 0, +1 ms
    readings.push({ contextTime: 5 + ((p - 1000) * (1 + 40e-6) + jitter) / 1000, performanceTime: p });
  }
  const a = audioClock(readings);
  assert.equal(a.n, 600);
  close(a.ratePpm, 40, 0.5);
  close(a.scatter, Math.sqrt(2 / 3), 0.01);
});

test("the narrowest bracket ties the page's clock to the native one", () => {
  const t = tie([
    { before: 100, native: 5_000_150_000, after: 104 },
    { before: 200, native: 5_000_250_500, after: 201 },
  ]);
  close(t.offset, 5_000_250.5 - 200.5);
  close(t.width, 1);
});

test("the address and key are read as the computer prints them", () => {
  assert.deepEqual(parsePeer(" 192.168.1.20:47100  abcd-efgh-jkmn "), {
    host: "192.168.1.20",
    port: 47100,
    key: "abcdefghjkmn",
  });
  assert.equal(parsePeer("10.0.0.2 ABCDEFGHJKMN").port, 47100);
  assert.throws(() => parsePeer("192.168.1.20:47100"), /address and the key/);
  assert.throws(() => parsePeer("192.168.1.20 abcd-efgh-jkm0"), /12 letters/);
});

test("the HTTP exchange stamps each round trip and reports the last", async () => {
  const key = "abcdefghjkmn";
  let clock = 1_000_000;
  const now = () => (clock += 700);
  const got = [];
  const fetch = async (_url, { body }) => {
    const m = open(key, body);
    got.push(m);
    if (m.type === "report") return { ok: true, text: async () => "" };
    const t2 = now() + 50_000;
    const reply = { v: 1, type: "clock", run: m.run, seq: m.seq, t1: m.t1, t2, t3: t2 + 100 };
    return { ok: true, text: async () => seal(m.seq === 3 ? "wrongwrongwr" : key, reply) };
  };
  const r = await httpExchange({ host: "10.0.0.2", port: 47100, key, count: 5, gapMs: 0 }, { fetch, now });
  assert.equal(r.samples.length, 4);
  assert.equal(r.bad, 1); // the answer under another key is dropped
  assert.equal(r.lost, 1);
  assert.equal(got.at(-1).type, "report");
  assert.deepEqual(got.at(-1).prev, r.samples.at(-1));
  assert.equal(got[1].prev.seq, 1);
});
