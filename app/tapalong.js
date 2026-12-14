// Tap along: each phone's delay from "scheduled" to "heard and tapped" (SPEC section 11, "Two
// phones in sync", "The earphones' delay: tap along"; P18 item 5).
//
// The phone plays a plain click every 600 ms, 20 of them, through the output the dancer will
// dance with, and the dancer taps the screen on each. The first four taps are dropped. Each of
// the rest is compared with the instant its click was scheduled, using the touch event's own
// time stamp, and the result is the median of those differences. The run is refused when fewer
// than 12 taps land within 200 ms of their click or their spread is over 60 ms.
//
// DOM-free: the caller passes the click instants and the taps' time stamps, both in
// milliseconds on one clock (the page ties the audio clock to performance.now()).
//
// "Within 200 ms of a click" is read as within 200 ms of where the click is heard. A Bluetooth
// set is 150 to 370 ms late [SPEC S5], more than half the way to the next click, so a tap is
// matched to the click that is heard nearest to it: the delay is first found from where the
// taps fall between the clicks (a circular median), taken to lie between -100 and 500 ms.

export const CLICKS = 20;
export const INTERVAL_MS = 600;
export const DROP = 4;
export const MIN_GOOD = 12;
export const WINDOW_MS = 200;
export const MAX_SPREAD_MS = 60;
export const EARLIEST_MS = -100; // the delays told apart run from here to here + INTERVAL_MS
export const AGAIN = "Tap once more, on every click";

/** The instants of a tap-along run's clicks, from the first one's. */
export function clickTimes(first, count = CLICKS, interval = INTERVAL_MS) {
  return Array.from({ length: count }, (_, i) => first + i * interval);
}

export function median(values) {
  const s = [...values].sort((a, b) => a - b);
  const n = s.length;
  if (!n) return NaN;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

function sd(values) {
  const m = values.reduce((a, b) => a + b, 0) / values.length;
  return Math.sqrt(values.reduce((a, b) => a + (b - m) ** 2, 0) / values.length);
}

// Where x falls in [low, low + period).
function wrap(x, low, period) {
  return ((((x - low) % period) + period) % period) + low;
}

// The phase about which the taps' phases have the least summed circular distance.
function circularMedian(phases, period) {
  let best = phases[0];
  let bestCost = Infinity;
  for (const c of phases) {
    let cost = 0;
    for (const p of phases) cost += Math.abs(wrap(p - c, -period / 2, period));
    if (cost < bestCost) [best, bestCost] = [c, cost];
  }
  return best;
}

/**
 * The phone's delay from a tap-along run.
 *
 * clicks: the instants the clicks were scheduled (ms). taps: the touch events' time stamps (ms),
 * in any order. Returns { ok, delay, spread, good, used, message }: delay is the median of the
 * good taps' differences from their clicks and spread their standard deviation (ms); good is
 * how many landed within WINDOW_MS of where their click is heard, used how many were judged
 * after the first DROP. When ok is false, delay is null and message says what to do.
 */
export function estimate(clicks, taps, opts = {}) {
  const drop = opts.drop ?? DROP;
  const minGood = opts.minGood ?? MIN_GOOD;
  const window = opts.window ?? WINDOW_MS;
  const maxSpread = opts.maxSpread ?? MAX_SPREAD_MS;
  const earliest = opts.earliest ?? EARLIEST_MS;
  const sorted = [...clicks].sort((a, b) => a - b);
  const used = [...taps].sort((a, b) => a - b).slice(drop);
  const refuse = (good, spread) => ({
    ok: false,
    delay: null,
    spread,
    good,
    used: used.length,
    message: AGAIN,
  });
  if (sorted.length < 2 || used.length === 0) return refuse(0, null);
  const period = median(sorted.slice(1).map((c, i) => c - sorted[i]));

  // Each tap against the click heard nearest to it: first roughly, from the phases.
  const phases = used.map((t) => wrap(t - sorted[0], 0, period));
  const rough = wrap(circularMedian(phases, period), earliest, period);
  const nearest = (t, d) => {
    let k = 0;
    for (let i = 1; i < sorted.length; i++) {
      if (Math.abs(t - d - sorted[i]) < Math.abs(t - d - sorted[k])) k = i;
    }
    return k;
  };
  // One tap per click: of two on one click the one nearer to where it is heard counts.
  const byClick = new Map();
  for (const t of used) {
    const k = nearest(t, rough);
    const diff = t - sorted[k];
    if (Math.abs(diff - rough) >= window) continue;
    const kept = byClick.get(k);
    if (kept === undefined || Math.abs(diff - rough) < Math.abs(kept - rough)) {
      byClick.set(k, diff);
    }
  }
  const diffs = [...byClick.values()];
  if (diffs.length < minGood) return refuse(diffs.length, diffs.length ? sd(diffs) : null);
  const spread = sd(diffs);
  if (spread > maxSpread) return refuse(diffs.length, spread);
  return {
    ok: true,
    delay: median(diffs),
    spread,
    good: diffs.length,
    used: used.length,
    message: "",
  };
}
