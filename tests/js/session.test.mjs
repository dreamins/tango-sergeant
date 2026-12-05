import assert from "node:assert/strict";
import { test } from "node:test";
import {
  chooseBuild,
  drillFigures,
  figureAt,
  groupBuilds,
  levelsFor,
  pauseAt,
  ratingFigures,
  resumeTime,
} from "../../app/session.js";

// Two reps of: walk (2 steps, slow), close (1 step), then a padding wait; 1 s per step.
function timeline(scale = 1) {
  const events = [];
  const figs = [
    ["walk", 0],
    ["walk", 1],
    ["close", 0],
    [null, 0],
  ];
  for (let rep = 0; rep < 2; rep++) {
    figs.forEach(([figure, i], index) => {
      events.push({
        type: "step",
        rep,
        index,
        figure,
        key: figure ? `${figure}/${i}` : "wait",
        time: (10 + rep * 8 + index) * scale,
      });
    });
  }
  events.push({ type: "count", text: "FIVE", at: 8 * scale });
  return { events, grid: { phrases: [0, 9, 13, 17, 21].map((x) => x * scale) } };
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

test("auto speed is half while any figure is weak", () => {
  const g = { normal: { id: "n" }, half: { id: "h" } };
  assert.equal(chooseBuild(g, "auto", { a: "L2", b: "L1" }).id, "h");
  assert.equal(chooseBuild(g, "auto", { a: "L2", b: "L0" }).id, "h");
  assert.equal(chooseBuild(g, "auto", { a: "L2", b: "L3" }).id, "n");
  assert.equal(chooseBuild(g, "normal", { a: "L0" }).id, "n");
  assert.equal(chooseBuild(g, "half", { a: "L3" }).id, "h");
  assert.equal(chooseBuild({ normal: { id: "n" } }, "half", {}).id, "n"); // only what exists
  assert.equal(chooseBuild({}, "auto", {}), null);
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
  assert.equal(figureAt(tl, 12.2).figure, "close");
  assert.equal(figureAt(tl, 12.2).start.time, 12);
});

test("WHAT? in a count-in, rest or padding refers to the next figure", () => {
  const tl = timeline();
  assert.equal(figureAt(tl, 8.5).figure, "walk"); // count-in
  const pad = figureAt(tl, 13.5); // padding at the end of rep 0
  assert.equal(pad.figure, "walk");
  assert.equal(pad.start.rep, 1);
  assert.equal(figureAt(tl, 30), null); // after the last step
});

test("pause on the next phrase start, never right on top of the press", () => {
  const tl = timeline();
  assert.equal(pauseAt(tl, 10), 13);
  assert.equal(pauseAt(tl, 12.9), 17);
  assert.equal(pauseAt(tl, 25), null);
});

test("resume at the same repetition and step, also in the other speed's build", () => {
  const normal = timeline(1);
  const half = timeline(2);
  const { start } = figureAt(normal, 20.4); // rep 1, close
  assert.equal(resumeTime(normal, start), 20);
  assert.equal(resumeTime(half, start), 40);
  // a build where that step is something else: first occurrence of the figure
  const other = { events: [{ type: "step", rep: 0, index: 0, figure: "close", key: "close/0", time: 5 }] };
  assert.equal(resumeTime(other, start), 5);
  assert.equal(resumeTime({ events: [] }, start), null);
});

test("a Lost run only demotes the named figure", () => {
  assert.deepEqual(ratingFigures("Lost", ["a", "b"], "b"), ["b"]);
  assert.deepEqual(ratingFigures("Lost", ["a", "b"], null), ["a", "b"]);
  assert.deepEqual(ratingFigures("Clean", ["a", "b"], "b"), ["a", "b"]);
});
