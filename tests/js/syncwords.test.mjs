import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { DISCLAIMER, HOTSPOT_BEFORE, linkRefusal, readout } from "../../app/syncwords.js";

const spec = readFileSync(new URL("../../docs/SPEC.md", import.meta.url), "utf8").replace(/\s+/g, " ");

test("the disclaimer is the SPEC's line, word for word", () => {
  assert.ok(spec.includes(`"${DISCLAIMER}"`), DISCLAIMER);
});

test("the text before the hotspot's permission says no location is read", () => {
  for (const text of Object.values(HOTSPOT_BEFORE)) assert.match(text, /reads no location/);
  assert.match(HOTSPOT_BEFORE.nearby, /nearby devices/);
  assert.match(HOTSPOT_BEFORE.location, /Location switched on/);
});

test("a link that would not pair says why, plainly", () => {
  assert.match(linkRefusal({ n: 0 }), /did not answer/);
  assert.match(linkRefusal({ n: 40, least: 34.2, agree: 1 }), /too slow \(round trip 34 ms\)/);
  assert.match(linkRefusal({ n: 40, least: 3, agree: 6.25 }), /disagree by 6\.3 ms/);
});

test("Settings' readout: each output's tap result and spread, and the link", () => {
  const taps = {
    "speaker:Phone speaker": { mine: 34.6, spread: 12.2, name: "Phone speaker", at: 1 },
    "bluetooth:Buds": { mine: 241, spread: 19, name: "Buds", at: 2 },
  };
  assert.equal(
    readout(taps, { least: 2.34, ratePpm: 11.96 }),
    "Tap along · Buds: 241 ms (spread 19 ms) · Phone speaker: 35 ms (spread 12 ms)\nLink · round trip 2.3 ms · rate difference 12.0 ppm",
  );
  assert.equal(readout({}, null), "");
});
