import assert from "node:assert/strict";
import { test } from "node:test";
import { Progress, QUIZ_ANSWERS } from "../../app/progress.js";

class Memory {
  constructor() {
    this.items = {};
  }
  getItem(k) {
    return this.items[k] ?? null;
  }
  setItem(k, v) {
    this.items[k] = v;
  }
}

const run = (p, rating, figures = ["a", "b"], extra = {}) =>
  p.rate({ sequence: "s", track: "t", tempo: 112, figures, rating, ...extra }).changes;

test("unknown figures start at L1", () => {
  assert.equal(new Progress(new Memory()).level("x"), "L1");
});

test("three Clean runs at normal speed promote; Sloppy changes nothing", () => {
  const p = new Progress(new Memory());
  run(p, "Clean");
  run(p, "Sloppy");
  run(p, "Clean");
  assert.equal(p.level("a"), "L1");
  const changes = run(p, "Clean");
  assert.equal(p.level("a"), "L2");
  assert.deepEqual(changes, [
    { figure: "a", from: "L1", to: "L2" },
    { figure: "b", from: "L1", to: "L2" },
  ]);
});

test("Clean at half time only moves the speed stage", () => {
  const p = new Progress(new Memory());
  assert.equal(p.stage("s", ["a"]), "slow"); // a weak figure: start at half time
  run(p, "Clean", ["a"], { half: true });
  assert.equal(p.stage("s"), "slow");
  run(p, "Clean", ["a"], { half: true });
  assert.equal(p.stage("s"), "normal");
  assert.equal(p.level("a"), "L1"); // L1 -> L2 needs Clean runs at normal speed
  assert.equal(p.data.clean.a ?? 0, 0);
});

test("with torso cues the second half-time run is by the chest", () => {
  const p = new Progress(new Memory());
  const half = (rating, extra = {}) =>
    run(p, rating, ["a"], { half: true, torso: true, layer: p.layer("s", true), ...extra });
  assert.equal(p.stage("s", ["a"]), "slow");
  assert.equal(p.layer("s", true), "steps");
  half("Clean");
  assert.equal(p.layer("s", true), "torso");
  assert.equal(p.layer("s", false), "steps"); // no cue for this role: no torso run
  half("Lost"); // Lost in a torso run: back to the steps layer
  assert.equal(p.layer("s", true), "steps");
  half("Clean");
  half("Sloppy"); // Sloppy neither counts nor breaks the row: still by the chest
  assert.equal(p.layer("s", true), "torso");
  assert.equal(p.stage("s", ["a"]), "slow");
  half("Clean"); // Clean (steps), Sloppy (chest), Clean (chest): normal speed
  assert.equal(p.stage("s", ["a"]), "normal");
  assert.equal(p.data.runs.at(-1).layer, "torso");
});

test("Sloppy at normal speed does not break a row of Lost runs", () => {
  const p = new Progress(new Memory());
  run(p, "Clean", ["a"], { half: true });
  run(p, "Clean", ["a"], { half: true });
  assert.equal(p.stage("s", ["a"]), "normal");
  run(p, "Lost", ["a"]);
  run(p, "Sloppy", ["a"]);
  run(p, "Lost", ["a"]);
  assert.equal(p.stage("s", ["a"]), "slow");
});

test("a forced layer changes no half-time stage; WHAT? goes back to steps", () => {
  const p = new Progress(new Memory());
  run(p, "Clean", ["a"], { half: true, torso: true, forced: true, layer: "torso" });
  run(p, "Clean", ["a"], { half: true, torso: true, forced: true, layer: "torso" });
  assert.equal(p.stage("s", ["a"]), "slow");
  assert.equal(p.layer("s", true), "steps");
  run(p, "Clean", ["a"], { half: true, torso: true });
  assert.equal(p.layer("s", true), "torso");
  p.slowDown("s");
  assert.equal(p.layer("s", true), "steps");
});

test("two Lost runs at normal speed go back to half time", () => {
  const p = new Progress(new Memory());
  p.setLevel("a", "L3");
  assert.equal(p.stage("s", ["a"]), "normal");
  run(p, "Lost", ["a"], { lostIn: "a" });
  assert.equal(p.stage("s", ["a"]), "normal");
  run(p, "Lost", ["a"], { lostIn: "a" });
  assert.equal(p.stage("s", ["a"]), "slow");
});

test("Lost demotes only the named figure; Not sure only restarts the Clean counts", () => {
  const p = new Progress(new Memory());
  run(p, "Clean");
  run(p, "Clean");
  assert.deepEqual(run(p, "Lost", ["a", "b"], { lostIn: "b" }), [{ figure: "b", from: "L1", to: "L0" }]);
  assert.equal(p.level("a"), "L1");
  assert.equal(p.stage("s"), "slow"); // a figure at L0
  assert.deepEqual(run(p, "Lost", ["a", "b"]), []);
  assert.equal(p.data.clean.a, 0);
});

test("never below L0, never above L3", () => {
  const p = new Progress(new Memory());
  p.setLevel("a", "L0");
  run(p, "Lost", ["a"], { lostIn: "a" });
  assert.equal(p.level("a"), "L0");
  p.setLevel("a", "L3");
  for (let i = 0; i < 3; i++) run(p, "Clean", ["a"]);
  assert.equal(p.level("a"), "L3");
});

test("a Lost run after WHAT? does not demote twice", () => {
  const p = new Progress(new Memory());
  p.setLevel("a", "L1");
  run(p, "Lost", ["a"], { lostIn: "a", demote: false });
  assert.equal(p.level("a"), "L1");
  assert.equal(p.data.runs.at(-1).lostIn, "a");
});

test("quiz: Asleep is L2 with two Clean runs counted", () => {
  const p = new Progress(new Memory());
  const asleep = QUIZ_ANSWERS.find((a) => a.label === "Asleep");
  p.setLevel("a", asleep.level, asleep.clean);
  run(p, "Clean", ["a"]);
  assert.equal(p.level("a"), "L3");
});

test("progress survives reload and export/import", () => {
  const store = new Memory();
  const p = new Progress(store);
  p.setLevel("a", "L2");
  assert.equal(new Progress(store).level("a"), "L2");
  const other = new Progress(new Memory());
  other.importJSON(p.exportJSON());
  assert.equal(other.level("a"), "L2");
  assert.throws(() => other.importJSON('{"hello": 1}'));
  // files exported before speed stages existed still import
  other.importJSON('{"version": 1, "levels": {"a": "L3"}, "clean": {}, "runs": []}');
  assert.equal(other.stage("s", ["a"]), "normal");
});

test("streak counts consecutive Clean runs per sequence and tempo", () => {
  const p = new Progress(new Memory());
  run(p, "Lost");
  run(p, "Clean");
  run(p, "Clean");
  assert.equal(p.streak("s", 112), 2);
  assert.equal(p.streak("s", 118), 0);
});