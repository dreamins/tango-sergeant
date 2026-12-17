// Clock arithmetic for two phones in sync (SPEC 11, "Clock"; P18 items 1 and 3a). DOM-free.
// Mirrors src/tango_sergeant/syncpeer.py (exchange_stats, verdict, drift); the tests hold both
// to the same numbers.
//
// A round trip's four stamps, in microseconds: t1 this phone sends, t2 the other end receives,
// t3 it answers, t4 this phone receives. Its round trip is (t4 - t1) - (t3 - t2) and its offset
// ((t2 - t1) + (t3 - t4)) / 2, the other end's clock minus this one's.

export const BEST = 8;
export const MAX_LEAST_RTT_MS = 30;
export const MAX_AGREE_MS = 5;
export const AUDIO_SCATTER_MS = 3; // item 1's gate for getOutputTimestamp()

export function median(values) {
  const s = [...values].sort((a, b) => a - b);
  const n = s.length;
  if (!n) return NaN;
  return n % 2 ? s[(n - 1) / 2] : (s[n / 2 - 1] + s[n / 2]) / 2;
}

const mean = (v) => v.reduce((a, b) => a + b, 0) / v.length;

export const rttMs = (s) => (s.t4 - s.t1 - (s.t3 - s.t2)) / 1000;
export const offsetMs = (s) => (s.t2 - s.t1 + (s.t3 - s.t4)) / 2000;

function percentile(sorted, q) {
  const i = Math.min(sorted.length - 1, Math.max(0, Math.round(q * (sorted.length - 1))));
  return sorted[i];
}

/** Round trips (least, median, 95th percentile, ms) and the offset from the `best` shortest. */
export function exchangeStats(samples, best = BEST) {
  if (!samples.length) return { n: 0 };
  const byRtt = [...samples].sort((a, b) => rttMs(a) - rttMs(b));
  const top = byRtt.slice(0, best);
  const rtts = byRtt.map(rttMs);
  const offsets = top.map(offsetMs);
  return {
    n: samples.length,
    least: rtts[0],
    median: median(rtts),
    p95: percentile(rtts, 0.95),
    offset: median(offsets),
    agree: Math.max(...offsets) - Math.min(...offsets),
    best: top.length,
    at: mean(top.map((s) => s.t1)) / 1000, // this phone's clock, ms
  };
}

/** "" when pairing would go ahead, else why not, in the peer's words. */
export function verdict(stats) {
  if ((stats.n || 0) < BEST) return `only ${stats.n || 0} answers of the ${BEST} needed`;
  if (stats.least > MAX_LEAST_RTT_MS) {
    return `least round trip ${stats.least.toFixed(1)} ms, over ${MAX_LEAST_RTT_MS}`;
  }
  if (stats.agree > MAX_AGREE_MS) {
    return `the ${BEST} best disagree by ${stats.agree.toFixed(1)} ms, over ${MAX_AGREE_MS}`;
  }
  return "";
}

/** The least-squares line y = slope * x + intercept, and the spread of y around it. */
export function fitLine(xs, ys) {
  const mx = mean(xs);
  const my = mean(ys);
  let sxx = 0;
  let sxy = 0;
  for (let i = 0; i < xs.length; i++) {
    sxx += (xs[i] - mx) ** 2;
    sxy += (xs[i] - mx) * (ys[i] - my);
  }
  const slope = sxx ? sxy / sxx : 0;
  const intercept = my - slope * mx;
  const residual = ys.map((y, i) => y - (intercept + slope * xs[i]));
  return { slope, intercept, sd: Math.sqrt(mean(residual.map((r) => r * r))) };
}

/**
 * Runs' [time ms, offset ms]: the rate difference between the two clocks (parts per million),
 * the offsets' scatter around that line (ms), and how far the offset moved.
 */
export function drift(points) {
  if (points.length < 2) return { runs: points.length };
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const { slope, sd } = fitLine(xs, ys);
  return {
    runs: points.length,
    spanS: (Math.max(...xs) - Math.min(...xs)) / 1000,
    ratePpm: slope * 1e6,
    scatter: sd,
    moved: ys[ys.length - 1] - ys[0],
  };
}

/**
 * The audio clock against the page's clock (item 1): readings of getOutputTimestamp() as
 * {contextTime (s), performanceTime (ms)}. Returns the audio clock's rate against the page's
 * clock in parts per million (positive: the audio clock runs fast) and the scatter of the
 * readings around that line (ms). Readings while the output had not started (zeros) are left out.
 */
export function audioClock(readings) {
  const ok = readings.filter((r) => r.contextTime > 0 && r.performanceTime > 0);
  if (ok.length < 10) return { n: ok.length };
  const xs = ok.map((r) => r.performanceTime);
  const ys = ok.map((r) => r.contextTime * 1000);
  const { slope, sd } = fitLine(xs, ys);
  return {
    n: ok.length,
    spanS: (xs[xs.length - 1] - xs[0]) / 1000,
    ratePpm: (slope - 1) * 1e6,
    scatter: sd,
  };
}

/**
 * The page's clock tied to the native monotonic clock by bracketed calls: each try is
 * {before, native, after} with performance.now() around a native call returning microseconds.
 * The narrowest bracket gives native ms minus page ms, give or take half its width.
 */
export function tie(tries) {
  const best = [...tries].sort((a, b) => a.after - a.before - (b.after - b.before))[0];
  if (!best) return null;
  return {
    offset: best.native / 1000 - (best.before + best.after) / 2,
    width: best.after - best.before,
    medianWidth: median(tries.map((t) => t.after - t.before)),
  };
}
