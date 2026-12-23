// Familiarity levels and run history, kept in the browser (SPEC section 7).

export const LEVELS = ["L0", "L1", "L2", "L3"];
export const RATINGS = ["Clean", "Sloppy", "Lost"];
const KEY = "progress";
const PROMOTE_AFTER = 3; // Clean runs at normal speed before a figure goes up one level
const STAGE_RUNS = 2; // Clean runs at half time to move to normal speed, Lost runs to go back

// "Asleep" starts at L2 with two Clean runs already counted: one more and it is L3.
export const QUIZ_ANSWERS = [
  { label: "No", level: "L0", clean: 0 },
  { label: "Sort of", level: "L1", clean: 0 },
  { label: "Yes", level: "L2", clean: 0 },
  { label: "Asleep", level: "L2", clean: 2 },
];

function empty() {
  return { version: 1, levels: {}, clean: {}, stages: {}, runs: [], quizDone: false };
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

  setLevel(figure, level, clean = 0) {
    if (!LEVELS.includes(level)) throw new Error(`bad level ${level}`);
    this.data.levels[figure] = level;
    this.data.clean[figure] = clean;
    this.save();
  }

  /**
   * Speed stage of a sequence: "slow" (half time) or "normal". New sequences start slow while
   * any of their figures is L0 or L1 (SPEC section 7, speed stages).
   */
  stage(sequence, figures = []) {
    const s = this.data.stages[sequence];
    if (s) return s.stage;
    return figures.some((f) => ["L0", "L1"].includes(this.level(f))) ? "slow" : "normal";
  }

  /**
   * Which calls a half-time run of the sequence speaks: "steps" (foot words) or "torso" (the chest
   * cues). After one Clean half-time run in the steps layer the next is a torso run (SPEC 7, speed
   * stages). `hasTorso`: the sequence has torso cues for the played role.
   */
  layer(sequence, hasTorso) {
    const s = this.data.stages[sequence];
    return hasTorso && s?.stage === "slow" && s.layer === "torso" ? "torso" : "steps";
  }

  /** Back to half time and the steps layer: after WHAT?, or when a figure drops to L0. */
  slowDown(sequence) {
    this.data.stages[sequence] = { stage: "slow", clean: 0, lost: 0, layer: "steps" };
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
   * Record a run's self-rating (SPEC section 7) and apply it:
   * - Clean at normal speed: +1 Clean for every figure, 3 in a row -> one level up. Clean at
   *   half time feeds only the speed stage (L1 -> L2 needs normal speed).
   * - Sloppy: no change.
   * - Lost at `lostIn`: that figure one level down. Lost with no figure ("Not sure"): no level
   *   changes, the drill's Clean counts restart.
   * - Speed stage: 2 Clean in a row at half time -> normal; 2 Lost in a row at normal -> slow;
   *   a figure reaching L0 -> slow. Sloppy neither counts nor breaks a row. With torso cues
   *   (`torso`), the first Clean half-time run moves the next ones to the torso layer; Lost (or
   *   WHAT?) starts the count again in the steps layer. A forced layer (`forced`) changes no
   *   half-time stage.
   * `demote: false` records a Lost run whose level was already lowered (by WHAT?).
   * Returns the level changes and the new stage.
   */
  rate({
    sequence,
    track,
    tempo,
    figures,
    rating,
    lostIn = null,
    half = false,
    demote = true,
    layer = "steps",
    torso = false,
    forced = false,
  }) {
    if (!RATINGS.includes(rating)) throw new Error(`bad rating ${rating}`);
    this.data.runs.push({
      sequence,
      track,
      tempo,
      rating,
      half,
      layer,
      lostIn,
      at: new Date().toISOString(),
    });
    const changes = [];
    const move = (f, by) => {
      const from = this.level(f);
      const i = Math.min(LEVELS.length - 1, Math.max(0, LEVELS.indexOf(from) + by));
      this.data.levels[f] = LEVELS[i];
      if (LEVELS[i] !== from) changes.push({ figure: f, from, to: LEVELS[i] });
    };
    const unique = [...new Set(figures)];
    if (rating === "Clean" && !half) {
      for (const f of unique) {
        const clean = (this.data.clean[f] ?? 0) + 1;
        if (clean >= PROMOTE_AFTER) {
          move(f, +1);
          this.data.clean[f] = 0;
        } else {
          this.data.clean[f] = clean;
        }
      }
    } else if (rating === "Lost") {
      if (lostIn) {
        if (demote) move(lostIn, -1);
        this.data.clean[lostIn] = 0;
      } else {
        for (const f of unique) this.data.clean[f] = 0;
      }
    }

    const st = this.data.stages[sequence] ?? { stage: this.stage(sequence, unique), clean: 0, lost: 0 };
    st.layer ??= "steps";
    if ((half && forced) || rating === "Sloppy") {
      // a forced layer changes no stage; Sloppy neither counts nor breaks a row (SPEC 7)
    } else if (half && rating === "Clean") {
      st.clean += 1;
      st.lost = 0;
      if (st.clean >= STAGE_RUNS) Object.assign(st, { stage: "normal", clean: 0, layer: "steps" });
      else if (torso) st.layer = "torso";
    } else if (!half && rating === "Lost") {
      st.lost += 1;
      st.clean = 0;
      if (st.lost >= STAGE_RUNS) Object.assign(st, { stage: "slow", lost: 0, layer: "steps" });
    } else {
      st.clean = 0;
      st.lost = 0;
      if (half) st.layer = "steps";
    }
    if (unique.some((f) => this.level(f) === "L0")) Object.assign(st, { stage: "slow", clean: 0, lost: 0, layer: "steps" });
    this.data.stages[sequence] = st;
    this.save();
    return { changes, stage: st.stage };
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
    this.data.stages ??= {};
    this.save();
  }
}
