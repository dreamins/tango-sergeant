import assert from "node:assert/strict";
import { test } from "node:test";
import {
  chooseBuild,
  drillFigures,
  figureAt,
  groupBuilds,
  levelsFor,
  pauseAt,
  repStart,
} from "../../app/session.js";

// One count per second (beat i at i s). Two reps of: walk (2 steps), close (2 steps), a padding
// wait; rep 0 starts at count 10, rep 1 at count 20, each after a count-in.
function timeline(scale = 1) {
  const events = [];
  const figs = [
    ["walk", 0],
    ["walk", 1],
    ["close", 0],
    ["close", 1],
    [null, 0],
  ];
  for (let rep = 0; rep < 2; rep++) {
    const k = 10 + rep * 10;
    for (let j = 0; j < 4; j++) {
      events.push({ type: "count", rep, text: "FIVE", at: (k - 4 + j) * scale });
    }
    figs.forEach(([figure, i], index) => {
      events.push({
        type: "step",
        rep,
        index,
        figure,
        key: figure ? `${figure}/${i}` : "wait",
        count: k + index,
        time: (k + index) * scale,
      });
    });
  }
  const beats = Array.from({ length: 40 }, (_, i) => i * scale);
  return { events, grid: { beats, phrases: [0, 8, 16, 24, 32].map((x) => x * scale) } };
}

test("figures in order of appearance, padding excluded", () => {
  assert.deepEqual(drillFigures(timeline()), ["walk", "close"]);
});

test("builds are grouped by track and sequence", () => {
  const builds = [
    { track: "t", sequence: "s", half_time: false, id: "n" },
    { track: "t", sequence: "s", half_time: true, id: "h" },
    { track: "t", sequence: "x", half_time: true, id: "xh" },
  ];
  const [s, x] = groupBuilds(builds);
  assert.equal(s.normal.id, "n");
  assert.equal(s.half.id, "h");
  assert.equal(x.normal, undefined);
  assert.equal(x.half.id, "xh");
});

test("auto speed follows the sequence's speed stage", () => {
  const g = { normal: { id: "n" }, half: { id: "h" } };
  assert.equal(chooseBuild(g, "auto", "slow").id, "h");
  assert.equal(chooseBuild(g, "auto", "normal").id, "n");
  assert.equal(chooseBuild(g, "normal", "slow").id, "n");
  assert.equal(chooseBuild(g, "half", "normal").id, "h");
  assert.equal(chooseBuild({ normal: { id: "n" } }, "half", "slow").id, "n"); // only what exists
  assert.equal(chooseBuild({}, "auto", "slow"), null);
});

test("level choice: mine uses progress, otherwise one level for all", () => {
  const progress = { levelsFor: (fs) => Object.fromEntries(fs.map((f) => [f, "L0"])) };
  assert.deepEqual(levelsFor("mine", ["a"], progress), { a: "L0" });
  assert.deepEqual(levelsFor("L3", ["a", "b"], progress), { a: "L3", b: "L3" });
});

test("WHAT? refers to the figure being danced, from its first step", () => {
  const tl = timeline();
  const w = figureAt(tl, 11.5); // second walk step of rep 0
  assert.equal(w.figure, "walk");
  assert.equal(w.start.time, 10);
});

test("a press in the first two counts of a figure means the figure before", () => {
  const tl = timeline();
  const late = figureAt(tl, 12.5); // close started at 12: the dancer is reacting to the walk
  assert.equal(late.figure, "walk");
  assert.equal(late.start.time, 10);
  assert.equal(figureAt(tl, 10.5).figure, "walk"); // the first figure has nothing before it
});

test("WHAT? in a count-in, rest or padding refers to the next figure", () => {
  const tl = timeline();
  assert.equal(figureAt(tl, 7.5).figure, "walk"); // count-in
  const pad = figureAt(tl, 14.5); // padding at the end of rep 0
  assert.equal(pad.figure, "walk");
  assert.equal(pad.start.rep, 1);
  assert.equal(figureAt(tl, 30), null); // after the last step
});

test("pause on the next phrase start, never right on top of the press", () => {
  const tl = timeline();
  assert.equal(pauseAt(tl, 10), 16);
  assert.equal(pauseAt(tl, 15.9), 24);
  assert.equal(pauseAt(tl, 33), null);
});

test("restart from the repetition's count-in, also in the other speed's build", () => {
  assert.equal(repStart(timeline(1), 1), 16);
  assert.equal(repStart(timeline(2), 1), 32);
  assert.equal(repStart(timeline(1), 5), 6); // that repetition does not exist: the first
  assert.equal(repStart({ events: [] }, 0), null);
});
