import assert from "node:assert/strict";
import { test } from "node:test";
import { BAND, commandSize, LADDER, lettersPerLine, STEP, wrap } from "../../app/layout.js";

test("the SPEC's examples", () => {
  assert.equal(commandSize("SEVEN", "count"), 30);
  assert.equal(commandSize("FORWARD", "step"), 20);
  assert.equal(commandSize("NEXT: WALKS IN", "say"), 15);
  assert.deepEqual(wrap("NEXT: WALKS IN", 15), ["NEXT:", "WALKS IN"]);
  assert.equal(commandSize("NEXT: TRAVELLING BACK OCHOS", "say"), 11);
  assert.deepEqual(wrap("NEXT: TRAVELLING BACK OCHOS", 11), ["NEXT:", "TRAVELLING", "BACK OCHOS"]);
  assert.equal(commandSize("REST", "rest"), 30);
  assert.equal(commandSize("PAUSED", "rest"), 20);
});

test("every count word has the whole band at 30 u", () => {
  for (const w of ["ONE", "TWO", "THREE", "FOUR", "FIVE", "SIX", "SEVEN", "EIGHT"]) {
    assert.equal(commandSize(w, "count"), 30, w);
  }
});

test("a step is never larger than 20 u, and the same for every short cue", () => {
  for (const w of ["IN", "OUT", "BACK", "SIDE", "CROSS", "PIVOT", "FORWARD", "CHANGE"]) {
    assert.equal(commandSize(w, "step"), STEP, w);
  }
  assert.equal(commandSize("SEVEN", "step"), STEP);
  assert.equal(commandSize("TRAVELLING", "step"), 15); // 10 letters: one line at 15 u
});

test("a word is never broken: the size chosen has room for its longest word", () => {
  const cases = [
    ...["A", "WAIT", "LISTEN", "READY", "TRAVELLING"].flatMap((t) => [[t, "step"], [t, "rest"]]),
    ["NEXT: MOLINETE", "rest"],
    ["NEXT: BACK OCHOS. FOUR OF THEM.", "rest"],
  ];
  for (const [text, mode] of cases) {
    const size = commandSize(text, mode);
    assert.ok(LADDER.includes(size));
    const lines = wrap(text, size);
    assert.ok(lines, `${text} at ${size}`);
    assert.ok(lines.length * size <= (mode === "step" ? STEP : BAND), `${text} at ${size}: ${lines}`);
  }
});

test("what cannot fit gets the smallest size", () => {
  assert.equal(commandSize("SUPERCALIFRAGILISTIC", "count"), 11);
  assert.equal(wrap("SUPERCALIFRAGILISTIC", 11), null);
  assert.equal(lettersPerLine(11), 13);
  assert.equal(lettersPerLine(30), 5);
});
