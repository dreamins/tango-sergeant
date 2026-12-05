import assert from "node:assert/strict";
import { test } from "node:test";
import { Progress } from "../../app/progress.js";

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

const run = (p, rating, figures = ["a", "b"]) =>
  p.rate({ sequence: "s", track: "t", tempo: 112, figures, rating });

test("unknown figures start at L1", () => {
  assert.equal(new Progress(new Memory()).level("x"), "L1");
});

test("three Clean runs promote, a Sloppy resets the streak", () => {
  const p = new Progress(new Memory());
  run(p, "Clean");
  run(p, "Clean");
  run(p, "Sloppy");
  run(p, "Clean");
  run(p, "Clean");
  assert.equal(p.level("a"), "L1");
  const changes = run(p, "Clean");
  assert.equal(p.level("a"), "L2");
  assert.deepEqual(changes, [
    { figure: "a", from: "L1", to: "L2" },
    { figure: "b", from: "L1", to: "L2" },
  ]);
});

test("one Lost demotes, never below L0, never above L3", () => {
  const p = new Progress(new Memory());
  p.setLevel("a", "L0");
  run(p, "Lost", ["a"]);
  assert.equal(p.level("a"), "L0");
  p.setLevel("a", "L3");
  for (let i = 0; i < 3; i++) run(p, "Clean", ["a"]);
  assert.equal(p.level("a"), "L3");
  run(p, "Lost", ["a"]);
  assert.equal(p.level("a"), "L2");
});

test("WHAT? drops to L1, then to L0", () => {
  const p = new Progress(new Memory());
  p.setLevel("a", "L3");
  assert.equal(p.drop("a"), "L1");
  assert.equal(p.drop("a"), "L0");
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
});

test("streak counts consecutive Clean runs per sequence and tempo", () => {
  const p = new Progress(new Memory());
  run(p, "Lost");
  run(p, "Clean");
  run(p, "Clean");
  assert.equal(p.streak("s", 112), 2);
  assert.equal(p.streak("s", 118), 0);
});
