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
 * The build to play. speed is "auto", "normal" or "half". Auto plays half time while any figure
 * of the drill is weak (L0 or L1), because a beginner needs room to hear each call and move.
 * Falls back to whichever build exists.
 */
export function chooseBuild(group, speed, levels) {
  let half;
  if (speed === "half") half = true;
  else if (speed === "normal") half = false;
  else half = Object.values(levels).some(isWeak);
  return (half ? group.half : group.normal) || group.normal || group.half || null;
}

/** Levels for the planner: "mine" uses progress per figure; L1/L2/L3 apply to every figure. */
export function levelsFor(choice, figures, progress) {
  if (choice === "mine") return progress.levelsFor(figures);
  return Object.fromEntries(figures.map((f) => [f, choice]));
}

const steps = (timeline) => timeline.events.filter((e) => e.type === "step");

/**
 * The figure a WHAT? press at song time t refers to: the figure being danced, or, in a rest,
 * count-in or padding, the next figure (the one about to be needed). Null after the last step.
 * Returns the figure id and the step that starts its occurrence.
 */
export function figureAt(timeline, t) {
  const all = steps(timeline);
  let current = null;
  for (const e of all) {
    if (e.time > t + 1e-6) break;
    current = e;
  }
  if (current && current.figure) {
    const start = all.findLast(
      (e) => e.figure === current.figure && e.rep === current.rep && e.time <= current.time &&
        e.key.endsWith("/0"),
    );
    return { figure: current.figure, start: start || current };
  }
  const next = all.find((e) => e.time > t + 1e-6 && e.figure);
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
 * Where to resume in `timeline` for the figure occurrence `start` (a step event, possibly from
 * the other speed's timeline): the same repetition and step index. Falls back to the first
 * occurrence of the figure, then to the beginning. Returns a song time.
 */
export function resumeTime(timeline, start) {
  const all = steps(timeline);
  const same = all.find((e) => e.rep === start.rep && e.index === start.index);
  if (same && same.figure === start.figure) return same.time;
  const first = all.find((e) => e.figure === start.figure && e.key.endsWith("/0"));
  return first ? first.time : null;
}

/** A Lost run demotes only the figure the dancer names; Clean and Sloppy apply to all. */
export function ratingFigures(rating, figures, lostIn) {
  if (rating !== "Lost") return figures;
  return lostIn ? [lostIn] : figures;
}
