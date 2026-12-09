import assert from "node:assert/strict";
import { test } from "node:test";
import { buildStates, cleanAddress, mismatch } from "../../app/packs.js";

const file = (sha, size = 10) => ({ path: `out/${sha}`, size, sha256: sha });
const build = (id, revision, files = [file("a")]) => ({
  id,
  revision,
  sequence: "seq2",
  entry: { id, sequence: "seq2" },
  files,
});

test("each build is on this device, has an update, is not downloaded, or has gone from the pack", () => {
  const manifest = { builds: [build("one", "r1"), build("two", "r2"), build("three", "r3")] };
  const state = {
    builds: {
      one: { revision: "r1", entry: { id: "one" }, files: [file("a")] },
      two: { revision: "old", entry: { id: "two" }, files: [file("a")] },
      four: { revision: "r4", entry: { id: "four", title: "Old" }, files: [file("b", 5), file("c", 7)] },
    },
  };
  const rows = Object.fromEntries(buildStates(manifest, state).map((r) => [r.build.id, r]));
  assert.equal(rows.one.state, "ready");
  assert.equal(rows.two.state, "update");
  assert.equal(rows.three.state, "missing");
  assert.equal(rows.four.state, "gone"); // stays playable until deleted
  assert.equal(rows.four.build.size, 12);
});

test("a drill made from another version of its sequence is refused", () => {
  const sequences = { seq2: { fingerprint: "f1" } };
  assert.equal(mismatch({ sequence: "seq2", fingerprint: "f1" }, sequences), "");
  assert.equal(mismatch({ sequence: "seq2", fingerprint: null }, sequences), ""); // packs before fingerprints
  assert.match(mismatch({ sequence: "seq2", fingerprint: "f0" }, sequences), /different version of the app/);
  assert.match(mismatch({ sequence: "seq9", fingerprint: "f1" }, sequences), /different version of the app/);
  assert.equal(mismatch({ entry: { sequence: "seq2" }, fingerprint: "f1" }, sequences), "");
});

test("a pack address is https or this device", () => {
  assert.equal(cleanAddress(" https://box.example.ts.net/pack/ "), "https://box.example.ts.net");
  assert.equal(cleanAddress("http://localhost:8765"), "http://localhost:8765");
  assert.throws(() => cleanAddress("http://192.168.1.5:8765"), /https/);
});
