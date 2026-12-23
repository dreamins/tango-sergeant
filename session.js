// Drill session decisions with no DOM or audio, so they can be tested in Node (SPEC section 7):
// which build to play, which figure WHAT? refers to, where to pause and where to resume.

/** Figure ids drilled in a timeline, in order of first appearance (padding excluded). */
export function drillFigures(timeline) {
  const seen = [];
  for (const e of timeline.events) {
    if (e.type === "step" && e.figure && !seen.includes(e.figure)) seen.push(e.figure);
  }
  return seen;
}

/** One entry per track + sequence, with its normal and half-time builds (either may be missing). */
export function groupBuilds(builds) {
  const groups = new Map();
  for (const b of builds) {
    const id = `${b.track}/${b.sequence}`;
    if (!groups.has(id)) {
      groups.set(id, { id, track: b.track, sequence: b.sequence, title: b.title, tempo: b.tempo });
    }
    groups.get(id)[b.half_time ? "half" : "normal"] = b;
  }
  return [...groups.values()];
}

/** A level that needs every step called and room to hear it. */
export const isWeak = (level) => level === "L0" || level === "L1";

/**
 * The build to play. speed is "auto", "normal" or "half"; auto follows the sequence's speed
 * stage ("slow" plays half time, SPEC section 7). Falls back to whichever build exists.
 */
export function chooseBuild(group, speed, stage) {
  const half = speed === "half" || (speed === "auto" && stage === "slow");
  return (half ? group.half : group.normal) || group.normal || group.half || null;
}

/** Levels for the planner: "mine" uses progress per figure; L1/L2/L3 apply to every figure. */
export function levelsFor(choice, figures, progress) {
  if (choice === "mine") return progress.levelsFor(figures);
  return Object.fromEntries(figures.map((f) => [f, choice]));
}

const steps = (timeline) => timeline.events.filter((e) => e.type === "step");

/** Song time `n` counts after count index `count` (the grid's beats), or Infinity. */
function countsAfter(timeline, count, n) {
  const beats = timeline.grid.beats;
  return count + n < beats.length ? beats[count + n] : Infinity;
}

/**
 * The figure a WHAT? press at song time t refers to: the figure being danced, or, in a rest,
 * count-in or padding, the next figure (the one about to be needed). A press within the first
 * two counts of a figure means the figure before it (the dancer reacts late). Null after the
 * last step. Returns the figure id and the step that starts that occurrence.
 */
export function figureAt(timeline, t) {
  const all = steps(timeline);
  const starts = all.filter((e) => e.figure && e.key.endsWith("/0"));
  let i = -1;
  for (let k = 0; k < all.length && all[k].time <= t + 1e-6; k++) i = k;
  const current = i >= 0 ? all[i] : null;
  if (current && current.figure) {
    let start = starts.findLast((e) => e.rep === current.rep && e.time <= current.time) || current;
    if (t < countsAfter(timeline, start.count, 2)) {
      const before = starts.findLast((e) => e.rep === start.rep && e.time < start.time);
      if (before) start = before;
    }
    return { figure: start.figure, start };
  }
  const next = starts.find((e) => e.time > t + 1e-6);
  return next ? { figure: next.figure, start: next } : null;
}

/**
 * When to pause after WHAT? at t: the end of the current phrase (the next phrase start after t,
 * so the music stops on a phrase boundary). At least `min` seconds away so a press just before
 * a boundary does not cut the next word; null past the last phrase.
 */
export function pauseAt(timeline, t, min = 0.3) {
  const p = timeline.grid.phrases.find((x) => x > t + min);
  return p ?? null;
}

/**
 * Where to restart after WHAT?: the count-in of the same repetition (the couple starts the
 * sequence again from its first step, on a known foot), in `timeline`, which may be the other
 * speed's build. Falls back to the first repetition. Returns a song time or null.
 */
export function repStart(timeline, rep) {
  const at = (r) => {
    const count = timeline.events.find((e) => e.type === "count" && (e.rep ?? 0) === r);
    if (count) return count.at;
    const step = steps(timeline).find((e) => e.rep === r);
    return step ? step.time : null;
  };
  return at(rep) ?? at(0);
}
