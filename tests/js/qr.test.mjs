import assert from "node:assert/strict";
import fs from "node:fs";
import { test } from "node:test";
import { qrMatrix, qrSvg } from "../../app/qr.js";

// Made by Project Nayuki's qrcodegen (the reference implementation the encoder follows).
const REF = JSON.parse(fs.readFileSync(new URL("./qr_reference.json", import.meta.url), "utf8"));
const rows = (m) => m.map((r) => r.map((c) => (c ? "1" : "0")).join(""));

test("every mask gives the reference's code, module for module", () => {
  const forced = REF.cases.filter((c) => c.mask !== null);
  assert.equal(forced.length, 16);
  for (const c of forced) assert.deepEqual(rows(qrMatrix(c.text, { mask: c.mask })), c.rows, `${c.text} mask ${c.mask}`);
});

test("the mask chosen by penalty is the reference's for pairing links", () => {
  for (const c of REF.cases.filter((x) => x.mask === null)) assert.deepEqual(rows(qrMatrix(c.text)), c.rows, c.text);
});

test("a pairing link with a hotspot fits, and an over-long text is refused", () => {
  const link = `tangosergeant://pair?a=192.168.1.20,10.12.0.7,172.20.10.2&p=47100&k=abcd2345wxyz&s=${"W".repeat(32)}&w=${"p".repeat(63)}`;
  assert.ok(qrMatrix(link).length <= 57);
  assert.throws(() => qrMatrix("x".repeat(300)), /Too long/);
});

test("the SVG has a white quiet zone and one dark path", () => {
  const svg = qrSvg("hello");
  assert.match(svg, /^<svg /);
  assert.match(svg, /viewBox="0 0 29 29"/); // 21 modules and 4 on each side
  assert.equal(svg.match(/<path /g).length, 1);
});
