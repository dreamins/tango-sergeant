// The sequence card (SPEC 11, "The sequence card"): which figure and step are being danced at
// a moment of the sequence's own bake, the chips along the way, the step list and the copied
// note. Pure functions, tested in tests/js/sequence.test.mjs; app.js draws them.

const quick = (count) => (count === "Q" ? "quick" : "slow");

/**
 * One chip per item of the sequence, in order, with the indexes (into the bake's `steps`) of
 * its first and last step. The items say how many steps each is (`tango export`), and the bake's
 * steps of kind "content" are the sequence's own steps in the same order.
 */
export function sequenceChips(seq, steps) {
  const content = [];
  steps.forEach((s, i) => s.kind === "content" && content.push(i));
  const chips = [];
  let k = 0;
  for (const item of seq?.items || []) {
    const mine = content.slice(k, k + item.steps);
    k += item.steps;
    chips.push({ ...item, first: mine.length ? mine[0] : -1, last: mine.length ? mine[mine.length - 1] : -1 });
  }
  return chips;
}

/** The chip a step of the bake belongs to, or -1 (the rest, a closing step). */
export function chipOf(chips, index) {
  return chips.findIndex((c) => c.first >= 0 && index >= c.first && index <= c.last);
}

/**
 * The step being danced at `u`: a step is current from the moment its lead begins (or it lands,
 * if it has no lead window) until the next one's lead begins. Before the first step, the first.
 */
export function stepAt(steps, u) {
  let at = 0;
  steps.forEach((s, i) => {
    const begins = Math.min(s.u, s.lead?.from ?? s.u);
    if (begins <= u + 1e-6) at = i;
  });
  return at;
}

/** A label for a chip: the figure's name, "x2" for a repeated item. */
export function chipLabel(chip, figureName) {
  if (chip.figure) return `${figureName(chip.figure)}${chip.reps > 1 ? ` x${chip.reps}` : ""}`;
  if (chip.hold) return `Stand still, ${chip.hold} count${chip.hold > 1 ? "s" : ""}`;
  return "Own steps";
}

/**
 * The line for one step for `role`: its count and its L1 line ("quick · Left, rock"); a hold
 * "Stand still"; the solver's own steps (the rest, a closing step) "rest".
 */
export function stepLine(step, figures, role) {
  if (step.kind !== "content") return "rest";
  const fs = step.figure ? figures[step.figure]?.steps?.[step.step] : null;
  if (!fs) return "Stand still";
  return `${quick(fs.count)} · ${fs.l1?.[role] || fs[role]}`;
}

/**
 * The sequence as a list for `role`: one row per step the couple dances, grouped under the
 * chips (figure names). Rows carry the bake's step index, to jump there.
 */
export function stepRows(chips, steps, figures, role, figureName) {
  return chips.map((chip) => ({
    title: chipLabel(chip, figureName),
    verified: chip.figure ? figures[chip.figure]?.verified !== false : true,
    rows:
      chip.first < 0
        ? []
        : steps
            .slice(chip.first, chip.last + 1)
            .map((s, k) => ({ index: chip.first + k, text: stepLine(s, figures, role) }))
            .filter((r) => steps[r.index].kind === "content"),
  }));
}

/** What the card says above the viewer: the figure's name (none in a rest) and the step line. */
export function headline(chips, steps, index, figures, role, figureName) {
  const s = steps[index];
  const chip = chipOf(chips, index);
  if (!s || chip < 0 || s.kind !== "content") return { figure: "", step: "rest" };
  return { figure: chipLabel(chips[chip], figureName), step: stepLine(s, figures, role) };
}

/**
 * The line "Copy a note" copies (SPEC 11, "Feedback"): where the reader is, for example
 * "seq2, step 7 of 21: Cadencia (left foot), step 3, Left, in (leader). Build 2026-12-07."
 */
export function noteLine({ where, steps, index, figures, role, figureName, build }) {
  const content = steps.filter((s) => s.kind === "content");
  const s = steps[index];
  const tail = ` Build ${build || "local"}.`;
  if (!s || s.kind !== "content") {
    const before = steps.slice(0, index + 1).filter((x) => x.kind === "content").length;
    if (!before) return `${where}, the way in, before step 1 of ${content.length}.${tail}`;
    return `${where}, the rest after step ${before} of ${content.length}.${tail}`;
  }
  const n = content.indexOf(s) + 1;
  const fs = s.figure ? figures[s.figure]?.steps?.[s.step] : null;
  const what = s.figure
    ? `${figureName(s.figure)}, step ${s.step + 1}, ${fs?.l1?.[role] || fs?.[role] || ""}`
    : "Stand still";
  return `${where}, step ${n} of ${content.length}: ${what} (${role}).${tail}`;
}
