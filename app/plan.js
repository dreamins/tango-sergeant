// Pure timing logic shared by the app and the tests (no DOM, no Web Audio).
// planCues mirrors src/tango_sergeant/mix.py `plan`; tests/test_app_plan.py keeps them in step.

// New information first: call ahead > rhythm preview > word on the count > announcement >
// repeated call (IN after IN) > count-in word > line.
export const PRIORITY = { call: 7, preview: 6, chant: 5, announce: 4, repeat: 3, count: 2, line: 1 };
export const COUNT_IN = ["FIVE", "SIX", "SEVEN", "EIGHT"];
export const GAP = 0.05;
export const FREE_LINE_ROOM = 4.0;

const byText = (a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);

export const LEVELS = ["L0", "L1", "L2", "L3"];

/**
 * Every clip to play for one persona and role, timed and with overlaps resolved by priority.
 * `level` is one level for all figures, or an object figure id -> level (missing: L1).
 * L0 figures are drilled like L1; padding steps follow the figure before them. Each step
 * position of a figure keeps one wording for the whole drill (the first variant that fits all
 * its occurrences). "ahead" calls end at call_end; "chant" calls start on the count.
 * Announcements may slide later, up to `until`.
 */
export function planCues(timeline, persona, level, seed = 0, role = "leader") {
  if (!timeline.personas.includes(persona)) {
    throw new Error(`persona ${persona} is not in this timeline`);
  }
  if (role !== "leader" && role !== "follower") throw new Error("role must be leader or follower");
  const levels = typeof level === "object" && level !== null ? level : {};
  const fallback = typeof level === "string" ? level : "L1";
  if (!LEVELS.includes(fallback) || Object.values(levels).some((v) => !LEVELS.includes(v))) {
    throw new Error("levels must be L0, L1, L2 or L3");
  }
  const levelOf = (figure) => {
    const lv = figure ? (levels[figure] ?? fallback) : fallback;
    return lv === "L0" ? "L1" : lv;
  };
  const clips = timeline.clips[persona];
  const clip = (kind, text) => clips[`${kind}|${text}`];

  // One wording per step position. Timing comes first: the first variant that fits every
  // occurrence at the normal lead; else at the shortest lead; else on the count. Failing all,
  // the variant that fits the most occurrences (the rest stay silent).
  const byKey = new Map();
  for (const e of timeline.events) {
    if (e.type !== "step") continue;
    if (!byKey.has(e.key)) byKey.set(e.key, []);
    byKey.get(e.key).push(e);
  }
  const timingFor = (e, key, depth = 99) =>
    e.timings.slice(0, depth + 1).find((x) => clips[key].duration <= x.slot) ?? null;
  const wording = {};
  for (const [k, occurrences] of byKey) {
    const variants = occurrences[0].calls[role].filter((v) => clips[v]);
    const depths = Math.max(...occurrences.map((e) => e.timings.length));
    let chosen = null;
    for (let depth = 0; depth < depths && chosen === null; depth++) {
      chosen = variants.find((v) => occurrences.every((e) => timingFor(e, v, depth) !== null)) ?? null;
    }
    if (chosen === null) {
      const fits = variants.map((v) => occurrences.filter((e) => timingFor(e, v) !== null).length);
      const best = Math.max(0, ...fits);
      chosen = best ? variants[fits.indexOf(best)] : null;
    }
    wording[k] = chosen;
  }
  const wanted = [];
  const linesUsed = new Set();
  const cue = (start, c, kind, text, latest = null, priority = PRIORITY[kind], tag = "") => ({
    start,
    duration: c.duration,
    priority,
    kind,
    text,
    file: c.file,
    latest,
    fallbacks: [],
    tag,
  });
  const place = (...args) => wanted.push(cue(...args));

  let current = levelOf(null);
  let previousText = null;
  for (const e of timeline.events) {
    if (e.type === "step") {
      if (e.figure) current = levelOf(e.figure);
      const key = wording[e.key] ?? null;
      if (current !== "L1" || key === null) {
        previousText = null;
        continue;
      }
      const c = clips[key];
      const text = key.slice(key.indexOf("|") + 1);
      const timing = timingFor(e, key);
      if (timing === null) {
        // this occurrence has no room even on its count
        previousText = text;
        continue;
      }
      const chant = timing.mode === "chant";
      const start = chant ? timing.call_start : timing.call_end - c.duration;
      const kind = text === previousText ? "repeat" : chant ? "chant" : "call";
      previousText = text;
      place(start, c, "call", text, null, PRIORITY[kind], `step:${e.rep ?? 0}/${e.index ?? e.key}`);
    } else if (e.type === "count") {
      const keys = e.variants || [`count|${e.text}`];
      const slot = e.slot ?? 1e9;
      const fit = keys.map((k) => clips[k]).find((c) => c && c.duration <= slot);
      const c = fit || clip("count", e.text);
      if (c) place(e.at, c, "count", e.text, null, PRIORITY.count, `count:${e.rep ?? 0}/${COUNT_IN.indexOf(e.text)}`);
    } else if (e.type === "announce") {
      const a = e[levelOf(e.figure)];
      const prio = PRIORITY[a.preview ? "preview" : "announce"];
      let options = role in a ? a[role] : [a.text];
      if (typeof options === "string") options = [options];
      if (!options.length) continue; // a self-naming figure: its calls say what it is
      if (!("at" in a)) {
        // L3: ends just before the figure
        const c = clip("announce", options[0]);
        if (c) place(a.end - c.duration, c, "announce", options[0], null, prio);
        continue;
      }
      const earliest = Math.max(a.at, "after" in a ? a.after : a.at);
      const candidates = [];
      for (const text of options) {
        const c = clip("announce", text);
        if (!c) continue;
        const latest = "until" in a ? a.until - c.duration : earliest;
        if (latest < earliest) continue; // too long for the room before the figure
        candidates.push(
          cue(earliest, c, "announce", text, latest, text === options[0] ? prio : PRIORITY.announce),
        );
      }
      if (candidates.length) wanted.push({ ...candidates[0], fallbacks: candidates.slice(1) });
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
  for (const first of ranked) {
    for (const p of [first, ...first.fallbacks]) {
      const starts = [p.start];
      if (p.latest !== null) {
        const later = accepted
          .map((q) => q.start + q.duration + GAP / 2)
          .filter((s) => p.start < s && s <= p.latest)
          .sort((a, b) => a - b);
        starts.push(...later);
      }
      const s = starts.find((x) => clear(x, p.duration));
      if (s !== undefined) {
        const { fallbacks, ...placed } = p;
        accepted.push({ ...placed, start: s });
        break;
      }
    }
  }
  return dropStrayCounts(accepted).sort((a, b) => a.start - b.start);
}

/**
 * A count word is kept only if the next one is kept too: a lone "SEVEN" means nothing. The
 * last word ("EIGHT") may stand alone only when the first step has no call.
 */
function dropStrayCounts(accepted) {
  const tags = new Set(accepted.map((p) => p.tag));
  const last = COUNT_IN.length - 1;
  const drop = new Set();
  for (const p of accepted) {
    if (!p.tag.startsWith("count:")) continue;
    const [rep, js] = p.tag.slice(6).split("/");
    const j = Number(js);
    if (j < 0) continue;
    let chain = true;
    for (let i = j; i <= last; i++) chain = chain && tags.has(`count:${rep}/${i}`);
    if (j < last && !chain) drop.add(p.tag);
    else if (j === last && !tags.has(`count:${rep}/${last - 1}`) && tags.has(`step:${rep}/0`)) drop.add(p.tag);
  }
  return accepted.filter((p) => !drop.has(p.tag));
}

// Step tick (SPEC section 10, rule 8) and panning (rule 9); mirrors mix.py.
export const TICK = { freq: 420, decay: 0.012, length: 0.06, level: 0.22 };
export const PAN = 0.7;

/** -PAN for a left-foot step ("LF fwd"), +PAN for the right, 0 otherwise. */
export function panOfFoot(description) {
  if (description.startsWith("LF")) return -PAN;
  if (description.startsWith("RF")) return PAN;
  return 0;
}

/** Calls that name one foot ("Left, in", "Right back") are panned towards it. */
export function panOfCall(text) {
  const first = text.split(" ", 1)[0].replace(/[,.!]/g, "").toLowerCase();
  return first === "left" ? -PAN : first === "right" ? PAN : 0;
}

/**
 * [time, pan] of every tick: each step landing of `role` and each count-in count, for figures
 * at L0-L2 (off at L3). Padding follows the figure before it; a count-in follows the first
 * figure of its repetition.
 */
export function tickTimes(timeline, level, role = "leader") {
  const levels = typeof level === "object" && level !== null ? level : {};
  const fallback = typeof level === "string" ? level : "L1";
  const on = (figure) => (figure ? (levels[figure] ?? fallback) : fallback) !== "L3";
  const firstFigure = new Map();
  for (const e of timeline.events) {
    if (e.type === "step" && e.figure && !firstFigure.has(e.rep ?? 0)) firstFigure.set(e.rep ?? 0, e.figure);
  }
  const out = [];
  let current = null;
  for (const e of timeline.events) {
    if (e.type === "step") {
      if (e.figure) current = e.figure;
      if (on(current) && "time" in e) out.push([e.time, panOfFoot(e[role] || "")]);
    } else if (e.type === "count" && on(firstFigure.get(e.rep ?? 0) ?? null)) {
      out.push([e.at, 0]);
    }
  }
  return out.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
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