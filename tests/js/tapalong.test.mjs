import assert from "node:assert/strict";
import { test } from "node:test";
import {
  AGAIN,
  clickSamples,
  clickTimes,
  estimate,
  median,
  RECHECK,
  RECHECK_CLICKS,
  recheck,
  TapStore,
} from "../../app/tapalong.js";

// A small seeded generator (mulberry32) and normal draws, so every run is the same.
function rng(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
function normal(r) {
  let u = 0;
  while (u === 0) u = r();
  return Math.sqrt(-2 * Math.log(u)) * Math.cos(2 * Math.PI * r());
}

const clicks = clickTimes(5000);
const tapsFor = (r, delay, spread = 25) => clicks.map((c) => c + delay + spread * normal(r));

test("a run is 20 clicks 600 ms apart", () => {
  assert.equal(clicks.length, 20);
  assert.equal(clicks[19] - clicks[0], 19 * 600);
});

test("16 taps with a 25 ms spread give the delay within 16 ms in 95 of 100 seeded runs", () => {
  // Delays from 50 ms early to a slow Bluetooth set; seeds 1 to 100, chosen before running.
  let within = 0;
  for (let seed = 1; seed <= 100; seed++) {
    const r = rng(seed);
    const delay = -50 + 450 * r();
    const result = estimate(clicks, tapsFor(r, delay));
    assert.ok(result.ok, `seed ${seed} refused`);
    assert.equal(result.used, 16);
    if (Math.abs(result.delay - delay) <= 16) within++;
  }
  assert.ok(within >= 95, `${within} of 100`);
});

test("the first four taps are dropped", () => {
  const r = rng(7);
  const taps = tapsFor(r, 120);
  for (let i = 0; i < 4; i++) taps[i] += 150; // a slow start, still within the window
  const result = estimate(clicks, taps);
  const expected = median(taps.slice(4).map((t, i) => t - clicks[i + 4]));
  assert.equal(result.delay, expected);
  assert.equal(result.good, 16);
  assert.equal(result.used, 16);
});

test("a Bluetooth delay past half a click is matched to the right click", () => {
  const r = rng(11);
  const result = estimate(clicks, tapsFor(r, 370));
  assert.ok(result.ok);
  assert.ok(Math.abs(result.delay - 370) <= 16, result.delay);
  const early = estimate(clicks, tapsFor(rng(12), -60));
  assert.ok(Math.abs(early.delay + 60) <= 16, early.delay);
});

test("fewer than 12 good taps are refused", () => {
  const r = rng(3);
  const taps = tapsFor(r, 200, 10);
  for (const i of [4, 6, 8, 10, 12]) taps[i] += 300; // five taps far from any click
  const result = estimate(clicks, taps);
  assert.equal(result.ok, false);
  assert.equal(result.good, 11);
  assert.equal(result.delay, null);
  assert.equal(result.message, AGAIN);
  assert.equal(estimate(clicks, tapsFor(rng(4), 200).slice(0, 15)).ok, false); // 11 after the drop
  assert.equal(estimate(clicks, []).ok, false);
});

test("a spread over 60 ms is refused, and one under it is not", () => {
  const wild = estimate(clicks, tapsFor(rng(5), 150, 90));
  assert.equal(wild.ok, false);
  assert.ok(wild.spread > 60, wild.spread);
  const steady = estimate(clicks, tapsFor(rng(5), 150, 30));
  assert.equal(steady.ok, true);
  assert.ok(steady.spread < 60);
});

test("a stray tap 400 ms out does not move the result by more than 3 ms", () => {
  for (let seed = 1; seed <= 100; seed++) {
    const r = rng(seed);
    const delay = -50 + 450 * r();
    const taps = tapsFor(r, delay);
    const before = estimate(clicks, taps).delay;
    const k = 6 + Math.floor(r() * 13); // after the dropped taps, not on the last click
    const after = estimate(clicks, [...taps, clicks[k] + delay + 400]);
    assert.ok(Math.abs(after.delay - before) <= 3, `seed ${seed}: ${before} then ${after.delay}`);
  }
});

test("of two taps on one click the one nearer to the beat counts", () => {
  const r = rng(9);
  const taps = tapsFor(r, 80, 5);
  const extra = [...taps, taps[10] + 60, taps[11] - 70];
  const a = estimate(clicks, taps);
  const b = estimate(clicks, extra);
  assert.equal(b.good, 16);
  assert.equal(b.delay, a.delay);
});

test("taps are judged in time order whatever order they come in", () => {
  const taps = tapsFor(rng(2), 140);
  const shuffled = [...taps].reverse();
  assert.deepEqual(estimate(clicks, shuffled), estimate(clicks, taps));
});

test("the click is item 2's, sample for sample", () => {
  // Values from tango_sergeant.sync.click_wave(48000, 1000.0, 0.0, 0.6).
  const w = clickSamples(48000, 1000, 0.6);
  assert.equal(w.length, 3841);
  const want = { 10: 0.003870465, 100: 0.159810469, 1000: -0.169163617 };
  for (const [i, v] of Object.entries(want)) assert.ok(Math.abs(w[i] - v) < 1e-6, `${i}: ${w[i]}`);
});

test("a re-check is 12 clicks: 8 taps judged, 6 good needed", () => {
  const short = clickTimes(5000, RECHECK_CLICKS);
  const taps = short.map((c, i) => c + 90 + (i % 3) * 10);
  const r = estimate(short, taps, RECHECK);
  assert.ok(r.ok);
  assert.equal(r.used, 8);
  const sloppy = taps.map((t, i) => (i >= 4 && i < 7 ? t + 300 : t)); // 5 good of 8
  assert.equal(estimate(short, sloppy, RECHECK).ok, false);
});

test("a re-check within 30 ms changes nothing stored; one beyond replaces both and drops the fine tune", () => {
  const stored = { mine: 210, partner: 180, fineTune: 4 };
  const same = recheck(stored, { mine: 235, partner: 190 }); // difference 45 against 30: 15 ms
  assert.equal(same.inStep, true);
  assert.equal(same.store, stored);
  const moved = recheck(stored, { mine: 260, partner: 185 }); // difference 75: 45 ms
  assert.equal(moved.inStep, false);
  assert.deepEqual(moved.store, { mine: 260, partner: 185, fineTune: null });
  assert.equal(recheck({ mine: 40 }, { mine: 65 }).inStep, true); // one phone: its own result
  assert.equal(recheck(null, { mine: 65 }).inStep, false);
});

test("results are kept per output", () => {
  const memory = { items: {}, getItem: (k) => memory.items[k] ?? null, setItem: (k, v) => (memory.items[k] = v) };
  const store = new TapStore(memory);
  store.set("speaker:Phone speaker", { mine: 35, spread: 12, at: 1 });
  store.set("bluetooth:Buds", { mine: 240, spread: 20, at: 2 });
  assert.equal(new TapStore(memory).get("bluetooth:Buds").mine, 240);
  assert.equal(store.get("wired:none"), null);
  assert.deepEqual(Object.keys(store.all()), ["speaker:Phone speaker", "bluetooth:Buds"]);
});