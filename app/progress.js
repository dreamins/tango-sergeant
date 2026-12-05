// Familiarity levels and run history, kept in the browser (SPEC section 7).

export const LEVELS = ["L0", "L1", "L2", "L3"];
export const RATINGS = ["Clean", "Sloppy", "Lost"];
const KEY = "progress";
const PROMOTE_AFTER = 3; // Clean runs at a level before going up one

export const QUIZ_ANSWERS = [
  { label: "No", level: "L0" },
  { label: "Sort of", level: "L1" },
  { label: "Yes", level: "L2" },
  { label: "Asleep", level: "L3" },
];

function empty() {
  return { version: 1, levels: {}, clean: {}, runs: [], quizDone: false };
}

export class Progress {
  constructor(storage = globalThis.localStorage) {
    this.storage = storage;
    let saved = {};
    try {
      saved = JSON.parse(storage?.getItem(KEY) || "{}");
    } catch {
      saved = {};
    }
    this.data = { ...empty(), ...saved };
  }

  save() {
    this.storage?.setItem(KEY, JSON.stringify(this.data));
  }

  level(figure) {
    return this.data.levels[figure] ?? "L1";
  }

  setLevel(figure, level) {
    if (!LEVELS.includes(level)) throw new Error(`bad level ${level}`);
    this.data.levels[figure] = level;
    this.data.clean[figure] = 0;
    this.save();
  }

  levelsFor(figures) {
    return Object.fromEntries(figures.map((f) => [f, this.level(f)]));
  }

  /** Lower a figure after WHAT?: L2/L3 -> L1, L1 -> L0. Returns the new level. */
  drop(figure) {
    const now = LEVELS.indexOf(this.level(figure));
    const next = now >= 2 ? "L1" : "L0";
    this.setLevel(figure, next);
    return next;
  }

  /**
   * Record a run's self-rating and apply promotion (3 Clean at a level -> +1) and demotion
   * (1 Lost -> -1) to every figure in it. Returns the level changes.
   */
  rate({ sequence, track, tempo, figures, rating }) {
    if (!RATINGS.includes(rating)) throw new Error(`bad rating ${rating}`);
    this.data.runs.push({ sequence, track, tempo, rating, at: new Date().toISOString() });
    const changes = [];
    for (const f of new Set(figures)) {
      const from = this.level(f);
      let i = LEVELS.indexOf(from);
      let clean = this.data.clean[f] ?? 0;
      if (rating === "Clean") {
        clean += 1;
        if (clean >= PROMOTE_AFTER && i < LEVELS.length - 1) {
          i += 1;
          clean = 0;
        }
      } else if (rating === "Lost") {
        i = Math.max(0, i - 1);
        clean = 0;
      } else {
        clean = 0;
      }
      this.data.levels[f] = LEVELS[i];
      this.data.clean[f] = clean;
      if (LEVELS[i] !== from) changes.push({ figure: f, from, to: LEVELS[i] });
    }
    this.save();
    return changes;
  }

  /** Consecutive Clean runs of a sequence at a track tempo, most recent first. */
  streak(sequence, tempo) {
    let n = 0;
    for (const r of [...this.data.runs].reverse()) {
      if (r.sequence !== sequence || r.tempo !== tempo) continue;
      if (r.rating !== "Clean") break;
      n += 1;
    }
    return n;
  }

  exportJSON() {
    return JSON.stringify(this.data, null, 1);
  }

  importJSON(text) {
    const data = JSON.parse(text);
    if (data.version !== 1 || typeof data.levels !== "object") {
      throw new Error("not a Tango Sergeant progress file");
    }
    this.data = { ...empty(), ...data };
    this.save();
  }
}
