// Pure timing logic shared by the app and the tests (no DOM, no Web Audio).
// planCues mirrors src/tango_sergeant/mix.py `plan`; tests/test_app_plan.py keeps them in step.

// New information first: call ahead > rhythm preview > word on the count > announcement >
// repeated call (IN after IN) > count-in word > line.
export const PRIORITY = { call: 7, preview: 6, chant: 5, announce: 4, repeat: 3, count: 2, line: 1 };
export const COUNT_IN = ["FIVE", "SIX", "SEVEN", "EIGHT"];
export const GAP = 0.05;
export const BREATH = 0.25; // silence after an announcement before the next step call (rule 11)
export const FREE_LINE_ROOM = 4.0;

const byText = (a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0);

export const LEVELS = ["L0", "L1", "L2", "L3"];

/**
 * Every clip to play for one persona and role, timed and with overlaps resolved by priority
 * (SPEC section 10, cue rules). `level` is one level for all figures, or an object figure id ->
 * level (missing: L1). L0 figures are drilled like L1; padding steps follow the figure before
 * them. Each step position keeps one wording for the whole drill, timing first (rule 2); the
 * first step of an announced figure may carry its name (rule 4); announcements keep a breath
 * before the next call (rule 11) and are the same in every repetition (rule 12). `layer`
 * "torso" speaks each step's torso cue where it fits ahead and the foot forms elsewhere (rule 13).
 */
export function planCues(timeline, persona, level, seed = 0, role = "leader", layer = "steps") {
  if (!timeline.personas.includes(persona)) {
    throw new Error(`persona ${persona} is not in this timeline`);
  }
  if (role !== "leader" && role !== "follower") throw new Error("role must be leader or follower");
  if (layer !== "steps" && layer !== "torso") throw new Error("layer must be steps or torso");
  const levels = typeof level === "object" && level !== null ? level : {};
  const fallback = typeof level === "string" ? level : "L1";
  if (!LEVELS.includes(fallback) || Object.values(levels).some((v) => !LEVELS.includes(v))) {
    throw new Error("levels must be L0, L1, L2 or L3");
  }
  const levelOf = (figure) => {
    const lv = figure ? (levels[figure] ?? fallback) : fallback;
    return lv === "L0" ? "L1" : lv;
  };
  // Rule 12: an announcement form is used only if it is placed in every repetition. Plan, then
  // drop forms some repetition could not take, until every place is consistent.
  const skip = new Map(); // place -> number of leading options ruled out
  let placed = [];
  let options = new Map();
  for (let pass = 0; pass < 5; pass++) {
    [placed, options] = planOnce(timeline, persona, levelOf, seed, role, skip, layer);
    const unsettled = inconsistent(placed, options);
    if (!unsettled.size) return placed;
    for (const [place, worst] of unsettled) skip.set(place, Math.max((skip.get(place) ?? 0) + 1, worst));
  }
  // still inconsistent after the passes: leave those places unannounced
  const unsettled = inconsistent(placed, options);
  return placed.filter((p) => !(p.tag.startsWith("ann:") && unsettled.has(Number(p.tag.split(":")[1]))));
}

/** Places whose announcement differs between repetitions, with the latest-ranked form used. */
function inconsistent(placed, options) {
  const out = new Map();
  for (const [place, [opts, reps]] of options) {
    const got = new Map();
    for (const p of placed) if (p.tag.startsWith(`ann:${place}:`)) got.set(Number(p.tag.split(":")[2]), p.text);
    const index = reps.map((r) => (got.has(r) && opts.includes(got.get(r)) ? opts.indexOf(got.get(r)) : opts.length));
    if (new Set(index).size > 1) out.set(place, Math.max(...index));
  }
  return out;
}

function planOnce(timeline, persona, levelOf, seed, role, skip, layer = "steps") {
  const clips = timeline.clips[persona];
  const torso = layer === "torso";
  const callsOf = (e) => (torso && e.torso ? e.torso : e.calls)[role];
  const namedOf = (e) => (torso && e.torso_named ? e.torso_named : e.named);
  // torso cues are said ahead or not at all (rule 13)
  const aheadOnly = (e) => (torso && e.torso_cue ? e.torso_cue[role] : []);
  const clip = (kind, text) => clips[`${kind}|${text}`];
  const steps = timeline.events.filter((e) => e.type === "step");

  // One wording per step position. Timing comes first: the first variant that fits every
  // occurrence at the normal lead; else at the shortest lead (or, for a quick step, in the
  // gap); else on the count. Failing all, the variant that fits the most occurrences.
  const byKey = new Map();
  for (const e of steps) {
    if (!byKey.has(e.key)) byKey.set(e.key, []);
    byKey.get(e.key).push(e);
  }
  // a quick call takes only the short form (rule 3); a torso cue only the ahead mode (rule 13)
  const allowed = (e, x, key) =>
    !(aheadOnly(e).includes(key) && x.mode !== "ahead") && (!x.only || x.only[role].includes(key));
  const fits = (e, key, depth = 99) =>
    e.timings.slice(0, depth + 1).some((x) => clips[key].duration <= x.slot && allowed(e, x, key));
  const wording = {};
  for (const [k, occurrences] of byKey) {
    const variants = callsOf(occurrences[0]).filter((v) => clips[v]);
    const depths = Math.max(...occurrences.map((e) => e.timings.length));
    let chosen = null;
    for (let depth = 0; depth < depths && chosen === null; depth++) {
      chosen = variants.find((v) => occurrences.every((e) => fits(e, v, depth))) ?? null;
    }
    if (chosen === null) {
      const counts = variants.map((v) => occurrences.filter((e) => fits(e, v)).length);
      const best = Math.max(0, ...counts);
      chosen = best ? variants[counts.indexOf(best)] : null;
    }
    wording[k] = chosen;
  }

  // Rule 4: the named form of a figure's first step, chosen once per place in the sequence.
  const byPlace = new Map();
  for (const e of steps) {
    if (namedOf(e) && namedOf(e)[role] && namedOf(e)[role].length) {
      if (!byPlace.has(e.place)) byPlace.set(e.place, []);
      byPlace.get(e.place).push(e);
    }
  }
  const named = new Map();
  for (const [place, occurrences] of byPlace) {
    if (levelOf(occurrences[0].figure) !== "L1") continue;
    const variants = namedOf(occurrences[0])[role].filter((v) => clips[v]);
    const chosen = variants.find((v) => occurrences.every((e) => clips[v].duration <= e.named_slot));
    if (chosen !== undefined) named.set(place, chosen);
  }

  const wanted = [];
  const cue = (start, c, kind, text, latest = null, priority = PRIORITY[kind], tag = "", mode = "", pan = 0) => ({
    start,
    duration: c.duration,
    priority,
    kind,
    text,
    file: c.file,
    latest,
    fallbacks: [],
    tag,
    mode,
    pan,
  });

  // Start of clip k as e's quick call when the previous call ends at `after`; null if it cannot
  // end before e's landing.
  const quickFit = (e, x, k, after) => {
    const d = clips[k].duration;
    if (d > x.slot || !allowed(e, x, k)) return null;
    const s = Math.max(x.call_end - d, x.earliest, after + GAP);
    return s + d <= e.time + 1e-9 ? s : null;
  };

  // Rule 3: whether the step after steps[i] can still be called as a quick call, in some
  // rendering, when steps[i]'s call ends at `end`. True when that step has no quick call.
  const nextQuickFits = (i, end, level) => {
    if (i + 1 >= steps.length) return true;
    const n = steps[i + 1];
    if (n.figure) level = levelOf(n.figure);
    const namedNext = Boolean(namedOf(n)?.[role]?.length) && (named.get(n.place) ?? null) !== null;
    if (level !== "L1" || namedNext || (wording[n.key] ?? null) === null) return true;
    const quick = n.timings.filter((x) => x.mode === "quick");
    return (
      !quick.length ||
      quick.some((x) => x.only[role].some((k) => clips[k] && quickFit(n, x, k, end) !== null))
    );
  };

  const modes = new Map(); // "rep/index" -> how the step is called (null: not at all)
  let current = levelOf(null);
  let previousText = null;
  let lastEnd = -1e9;
  for (const [i, e] of steps.entries()) {
    if (e.figure) current = levelOf(e.figure);
    const rep = e.rep ?? 0;
    const index = e.index ?? e.key;
    let key = namedOf(e) && namedOf(e)[role] && namedOf(e)[role].length ? (named.get(e.place) ?? null) : null;
    const isNamed = key !== null;
    key = key ?? wording[e.key] ?? null;
    if (current !== "L1" || key === null) {
      previousText = null;
      modes.set(`${rep}/${index}`, null);
      continue;
    }
    let text = key.slice(key.indexOf("|") + 1);
    // the chosen clip first, then faster renderings of the same words (timing first)
    const same = [key, ...callsOf(e).filter((v) => clips[v] && v !== key && v.slice(v.indexOf("|") + 1) === text)];
    let start = null;
    let mode = null;
    if (isNamed) {
      start = e.named_end - clips[key].duration;
      mode = "named";
    } else {
      outer: for (const x of e.timings) {
        const keys = x.only ? x.only[role].filter((v) => clips[v]) : same;
        if (x.mode === "quick") {
          // Rule 3: the relaxed rendering only if the next quick call still fits after it;
          // otherwise the fastest rendering that fits.
          const fitting = keys.map((k) => [k, quickFit(e, x, k, lastEnd)]).filter(([, s]) => s !== null);
          if (!fitting.length) continue;
          const pick =
            fitting.find(([k, s]) => nextQuickFits(i, s + clips[k].duration, current)) ??
            fitting.reduce((a, b) => (clips[b[0]].duration < clips[a[0]].duration ? b : a));
          [key, start] = pick;
          mode = "quick";
          break;
        }
        for (const k of keys) {
          const dk = clips[k].duration;
          if (dk > x.slot || !allowed(e, x, k)) continue;
          start = x.mode === "chant" ? x.call_start : x.call_end - dk;
          mode = x.mode;
          key = k;
          break outer;
        }
      }
    }
    const c = clips[key];
    const d = c.duration;
    text = key.slice(key.indexOf("|") + 1);
    modes.set(`${rep}/${index}`, mode);
    if (start === null) {
      // no room even on its count
      previousText = text;
      continue;
    }
    // Rule 6: a repeat is the same word again in a self-naming figure (IN after IN); in any other
    // figure the same word is a new step (the cadencia's change, change).
    const again = text === previousText && (e.self_naming?.[role] ?? true);
    const kind = again ? "repeat" : mode === "chant" ? "chant" : "call";
    previousText = text;
    lastEnd = start + d;
    wanted.push(cue(start, c, "call", text, null, PRIORITY[kind], `step:${rep}/${index}`, mode, panOfFoot(e[role] || "")));
  }

  // Rule 5: the rhythm preview only where a step of the figure is said on its count or not at
  // all, decided per place so every repetition hears the same form (rule 12).
  const previewPlaces = new Map();
  for (const e of timeline.events) {
    if (e.type === "announce" && e.place !== undefined && e.place !== null) {
      const rep = e.rep ?? 0;
      const weak = (e.steps || []).some((i) => {
        const k = `${rep}/${i}`;
        return !modes.has(k) || modes.get(k) === null || modes.get(k) === "chant";
      });
      previewPlaces.set(e.place, (previewPlaces.get(e.place) ?? false) || weak);
    }
  }

  const linesUsed = new Set();
  const optionsByPlace = new Map();
  for (const e of timeline.events) {
    if (e.type === "count") {
      const keys = e.variants || [`count|${e.text}`];
      const slot = e.slot ?? 1e9;
      const fit = keys.map((k) => clips[k]).find((c) => c && c.duration <= slot);
      const c = fit || clip("count", e.text);
      if (c) wanted.push(cue(e.at, c, "count", e.text, null, PRIORITY.count, `count:${e.rep ?? 0}/${COUNT_IN.indexOf(e.text)}`));
    } else if (e.type === "announce") {
      const lv = levelOf(e.figure);
      const a = e[lv];
      const place = e.place ?? null;
      if (lv === "L1" && place !== null && named.has(place)) continue; // the name rides on the call
      let options = role in a ? a[role] : [a.text];
      if (typeof options === "string") options = [options];
      let preview = lv === "L1" && Boolean(a.preview) && options.length > 0;
      if (preview && !(previewPlaces.get(place) ?? true)) {
        options = options.slice(1);
        preview = false;
      }
      if (place !== null) {
        if (!optionsByPlace.has(place)) optionsByPlace.set(place, [[...options], []]);
        optionsByPlace.get(place)[1].push(e.rep ?? 0);
        const cut = skip.get(place) ?? 0;
        options = options.slice(cut);
        preview = preview && cut === 0;
      }
      if (!options.length) continue; // a self-naming figure, or nothing fits in every repetition
      const tag = place !== null ? `ann:${place}:${e.rep ?? 0}` : "";
      const firstPrio = PRIORITY[preview ? "preview" : "announce"];
      if (!("at" in a)) {
        // L3: ends just before the figure
        const c = clip("announce", options[0]);
        if (c) wanted.push(cue(a.end - c.duration, c, "announce", options[0], null, PRIORITY.announce, tag));
        continue;
      }
      const earliest = Math.max(a.at, "after" in a ? a.after : a.at);
      const candidates = [];
      for (const text of options) {
        const c = clip("announce", text);
        if (!c) continue;
        const latest = "until" in a ? a.until - c.duration : earliest;
        if (latest < earliest) continue; // too long for the room before the figure
        candidates.push(cue(earliest, c, "announce", text, latest, text === options[0] ? firstPrio : PRIORITY.announce, tag));
      }
      if (candidates.length) wanted.push({ ...candidates[0], fallbacks: candidates.slice(1) });
    } else if (e.type === "line" || e.type === "free") {
      const room = e.type === "line" ? e.until - e.from : FREE_LINE_ROOM;
      let bank = ((timeline.lines || {})[persona] || {})[e.category || ""];
      if (!bank) bank = Object.keys(clips).filter((k) => k.startsWith("line|")).map((k) => k.slice(5));
      const choices = bank
        .filter((text) => clips[`line|${text}`] && clips[`line|${text}`].duration <= room)
        .map((text) => [text, clips[`line|${text}`]]);
      let fresh = choices.filter((o) => !linesUsed.has(o[0]));
      if (!fresh.length) fresh = choices;
      if (fresh.length) {
        fresh.sort(byText);
        const [text, c] = fresh[(seed + linesUsed.size) % fresh.length];
        linesUsed.add(text);
        wanted.push(cue(e.from, c, "line", text, e.from + room - c.duration));
      }
    }
  }

  const gap = (a, b) => (a.kind === "announce" && b.kind === "call" ? BREATH : GAP / 2);
  const accepted = [];
  const clear = (p, s) =>
    accepted.every((q) => s + p.duration + gap(p, q) <= q.start || q.start + q.duration + gap(q, p) <= s);
  const ranked = [...wanted].sort((a, b) => b.priority - a.priority || a.start - b.start);
  for (const first of ranked) {
    for (const p of [first, ...first.fallbacks]) {
      const starts = [p.start];
      if (p.latest !== null) {
        const around = [
          ...accepted.map((q) => q.start + q.duration + gap(q, p)),
          ...accepted.map((q) => q.start - gap(p, q) - p.duration),
        ];
        starts.push(...around.filter((x) => p.start < x && x <= p.latest).sort((a, b) => a - b));
      }
      const s = starts.find((x) => clear(p, x));
      if (s !== undefined) {
        const { fallbacks, ...kept } = p;
        accepted.push({ ...kept, start: s });
        break;
      }
    }
  }
  const kept = dropEchoes(dropStrayCounts(accepted));
  return [kept.sort((a, b) => a.start - b.start), optionsByPlace];
}

/**
 * A word on the count is not spoken when the next spoken call is the same word: "Back" on a
 * landing followed by "Back" ahead made the dancer step back twice (rule 3).
 */
function dropEchoes(accepted) {
  const calls = accepted.filter((p) => p.kind === "call").sort((a, b) => a.start - b.start);
  const echo = new Set();
  for (let i = 0; i + 1 < calls.length; i++) {
    if (calls[i].mode === "chant" && calls[i].text.toLowerCase() === calls[i + 1].text.toLowerCase()) echo.add(calls[i]);
  }
  return accepted.filter((p) => !echo.has(p));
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