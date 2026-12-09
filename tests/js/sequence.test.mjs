import assert from "node:assert/strict";
import { test } from "node:test";
import {
  chipLabel,
  chipOf,
  headline,
  noteLine,
  sequenceChips,
  stepAt,
  stepRows,
} from "../../app/sequence.js";

// A walk (2 steps), a figure danced twice (2 steps each), a hold of 1 count, then the rest.
const figures = {
  walk: {
    verified: false,
    steps: [
      { count: "S", leader: "LF fwd", follower: "RF back", l1: { leader: "Left, in", follower: "Right, back" } },
      { count: "S", leader: "RF fwd", follower: "LF back", l1: { leader: "Right, in", follower: "Left, back" } },
    ],
  },
  rock: {
    verified: true,
    steps: [
      { count: "Q", leader: "LF fwd", follower: "RF back", l1: { leader: "Left, rock", follower: "Right, back" } },
      { count: "Q", leader: "RF change", follower: "LF change", l1: { leader: "Right, change", follower: "Left, change" } },
    ],
  },
};
const seq = {
  items: [
    { figure: "walk", reps: 1, steps: 2, note: "two walks" },
    { figure: "rock", reps: 2, steps: 4, note: "rocks" },
    { hold: 1, steps: 1, note: "" },
  ],
};
const step = (u, kind, figure, s, from = u - 0.4) => ({ u, kind, figure, step: s, lead: { from } });
const steps = [
  step(0, "content", "walk", 0),
  step(2, "content", "walk", 1),
  step(4, "content", "rock", 0),
  step(5, "content", "rock", 1),
  step(6, "content", "rock", 0),
  step(7, "content", "rock", 1),
  step(8, "content", null, 0),
  step(9, "rest", null, 0),
];
const name = (id) => ({ walk: "Walk", rock: "Rock" })[id] || id;

test("each item is one chip over its own steps; the rest belongs to none", () => {
  const chips = sequenceChips(seq, steps);
  assert.deepEqual(
    chips.map((c) => [c.first, c.last]),
    [
      [0, 1],
      [2, 5],
      [6, 6],
    ],
  );
  assert.equal(chipOf(chips, 3), 1);
  assert.equal(chipOf(chips, 7), -1);
  assert.equal(chipLabel(chips[1], name), "Rock x2");
  assert.equal(chipLabel(chips[2], name), "Stand still, 1 count");
});

test("a step is current from the start of its lead until the next one's lead starts", () => {
  assert.equal(stepAt(steps, -1), 0);
  assert.equal(stepAt(steps, 1.5), 0);
  assert.equal(stepAt(steps, 1.6), 1); // the second walk's lead begins at 1.6
  assert.equal(stepAt(steps, 2), 1); // landing
  assert.equal(stepAt(steps, 9.5), 7);
});

test("the headline names the figure and the role's L1 line, and says rest in the rest", () => {
  const chips = sequenceChips(seq, steps);
  assert.deepEqual(headline(chips, steps, 2, figures, "leader", name), { figure: "Rock x2", step: "quick · Left, rock" });
  assert.deepEqual(headline(chips, steps, 2, figures, "follower", name).step, "quick · Right, back");
  assert.deepEqual(headline(chips, steps, 7, figures, "leader", name), { figure: "", step: "rest" });
});

test("the step list is grouped under the chips, with the unverified figures marked", () => {
  const groups = stepRows(sequenceChips(seq, steps), steps, figures, "leader", name);
  assert.deepEqual(
    groups.map((g) => [g.title, g.verified, g.rows.length]),
    [
      ["Walk", false, 2],
      ["Rock x2", true, 4],
      ["Stand still, 1 count", true, 1],
    ],
  );
  assert.deepEqual(groups[0].rows[1], { index: 1, text: "slow · Right, in" });
});

test("a copied note says where the reader is", () => {
  const args = { where: "seq9", steps, figures, role: "leader", figureName: name, build: "abc" };
  assert.equal(noteLine({ ...args, index: 3 }), "seq9, step 4 of 7: Rock, step 2, Right, change (leader). Build abc.");
  assert.equal(noteLine({ ...args, index: 7 }), "seq9, the rest after step 7 of 7. Build abc.");
  assert.equal(noteLine({ ...args, index: 6, build: null }), "seq9, step 7 of 7: Stand still (leader). Build local.");
});
