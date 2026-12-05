// Pure timing logic shared by the app and the tests (no DOM, no Web Audio).
// planCues mirrors src/tango_sergeant/mix.py `plan`; tests/test_app_plan.py keeps them in step.

export const PRIORITY = { call: 4, announce: 3, count: 2, line: 1 };
export const GAP = 0.05;
export const FREE_LINE_ROOM = 4.0;

const byText = (a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);

export const LEVELS = ["L0", "L1", "L2", "L3"];

/**
 * Every clip to play for one persona, timed and with overlaps resolved by priority.
 * `level` is one level for all figures, or an object figure id -> level (missing: L1).
 * L0 figures are drilled like L1; padding steps follow the figure before them.
 */
export function planCues(timeline, persona, level, seed = 0) {
  if (!timeline.personas.includes(persona)) {
    throw new Error(`persona ${persona} is not in this timeline`);
  }
  const levels = typeof level === "object" && level !== null ? level : {};
  const fallback = typeof level === "string" ? level : "L1";
  if (!LEVELS.includes(fallback) || Object.values(levels).some((v) => !LEVELS.includes(v))) {
    throw new Error("levels must be L0, L1, L2 or L3");
  }
  const levelOf = (figure) => {
    const lv = figure ? (levels[figure] ?? fallback) : fallback;
    return lv === "L0" ? "L1" : lv;
  };
  let current = levelOf(null);
  const clips = timeline.clips[persona];
  const clip = (kind, text) => clips[`${kind}|${text}`];
  const wanted = [];
  const linesUsed = new Set();
  const place = (start, c, kind, text, latest = null) =>
    wanted.push({ start, duration: c.duration, priority: PRIORITY[kind], kind, text, file: c.file, latest });

  for (const e of timeline.events) {
    if (e.type === "step") {
      if (e.figure) current = levelOf(e.figure);
      if (current !== "L1") continue;
      for (const key of e.calls) {
        const c = clips[key];
        if (c && c.duration <= e.call_slot) {
          place(e.call_end - c.duration, c, "call", key.slice(key.indexOf("|") + 1));
          break;
        }
      }
    } else if (e.type === "count") {
      const keys = e.variants || [`count|${e.text}`];
      const slot = e.slot ?? Infinity;
      const fit = keys.map((k) => clips[k]).find((c) => c && c.duration <= slot);
      const c = fit || clip("count", e.text);
      if (c) place(e.at, c, "count", e.text);
    } else if (e.type === "announce") {
      const a = e[levelOf(e.figure)];
      const c = clip("announce", a.text);
      if (c) place("at" in a ? a.at : a.end - c.duration, c, "announce", a.text);
    } else if (e.type === "line" || e.type === "free") {
      const room = e.type === "line" ? e.until - e.from : FREE_LINE_ROOM;
      let bank = ((timeline.lines || {})[persona] || {})[e.category || ""];
      if (!bank) bank = Object.keys(clips).filter((k) => k.startsWith("line|")).map((k) => k.slice(5));
      const options = bank
        .filter((text) => clips[`line|${text}`] && clips[`line|${text}`].duration <= room)
        .map((text) => [text, clips[`line|${text}`]]);
      let fresh = options.filter((o) => !linesUsed.has(o[0]));
      if (!fresh.length) fresh = options;
      if (fresh.length) {
        fresh.sort(byText);
        const [text, c] = fresh[(seed + linesUsed.size) % fresh.length];
        linesUsed.add(text);
        place(e.from, c, "line", text, e.from + room - c.duration);
      }
    }
  }

  const accepted = [];
  const ranked = [...wanted].sort((a, b) => b.priority - a.priority || a.start - b.start);
  const clear = (start, duration) =>
    accepted.every((q) => start + duration + GAP / 2 <= q.start || q.start + q.duration + GAP / 2 <= start);
  for (const p of ranked) {
    const starts = [p.start];
    if (p.latest !== null) {
      const later = accepted
        .map((q) => q.start + q.duration + GAP / 2)
        .filter((s) => p.start < s && s <= p.latest)
        .sort((a, b) => a - b);
      starts.push(...later);
    }
    const s = starts.find((x) => clear(x, p.duration));
    if (s !== undefined) accepted.push({ ...p, start: s });
  }
  return accepted.sort((a, b) => a.start - b.start);
}

/** Index of the last element of a sorted array that is <= t, or -1. */
export function lastAtOrBefore(sorted, t, key = (x) => x) {
  let lo = 0;
  let hi = sorted.length - 1;
  let found = -1;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (key(sorted[mid]) <= t) {
      found = mid;
      lo = mid + 1;
    } else {
      hi = mid - 1;
    }
  }
  return found;
}

/**
 * What the screen shows at song time t.
 *
 * mode: "count" (count-in word), "step" (a step is being danced), "rest" (between repetitions),
 * "free" (free span), "idle" (before the first count-in) or "done" (after the last step).
 * dot: the count's position within its phrase (0-7), or -1 before the first phrase.
 */
export function screenAt(timeline, t) {
  const { beats, phrases, free } = timeline.grid;
  const mult = timeline.drill.half_time ? 2 : 1;
  const steps = timeline.events.filter((e) => e.type === "step");
  const counts = timeline.events.filter((e) => e.type === "count");

  const b = lastAtOrBefore(beats, t);
  const p = lastAtOrBefore(phrases, t);
  let dot = -1;
  if (b >= 0 && p >= 0) {
    const phraseBeat = lastAtOrBefore(beats, phrases[p] + 1e-6);
    dot = (((b - phraseBeat) % 8) + 8) % 8;
  }

  const s = lastAtOrBefore(steps, t, (e) => e.time);
  const c = lastAtOrBefore(counts, t, (e) => e.at);
  const step = s >= 0 ? steps[s] : null;
  const next = steps[s + 1] || null;
  const count = c >= 0 ? counts[c] : null;
  const endIdx = step ? step.count + step.counts * mult : -1;
  const stepEnd = step ? (beats[endIdx] ?? step.time + 0.5 * step.counts * mult) : -Infinity;

  let mode;
  if (free.some(([a, z]) => a <= t && t < z)) mode = "free";
  else if (count && count.at > (step ? step.time : -Infinity)) mode = "count";
  else if (step && t < stepEnd) mode = "step";
  else if (step && next) mode = "rest";
  else if (step) mode = "done";
  else mode = "idle";

  return {
    mode,
    step: mode === "step" ? step : null,
    next,
    count: mode === "count" ? count : null,
    dot,
    beatTime: b >= 0 ? beats[b] : null,
    rep: mode === "step" ? step.rep : next ? next.rep : step ? step.rep : 0,
  };
}