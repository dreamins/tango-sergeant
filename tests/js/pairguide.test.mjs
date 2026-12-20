// Pairing guides the user (SPEC 11, "Pairing guides the user"): every state says something and
// has one next step; the role sentence is on the first screen and on every code screen.
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  HOTSPOT_MS,
  JOIN_NOTE,
  JOIN_WIFI_MS,
  REACH_MS,
  STATES,
  byHand,
  hostStart,
  hotspotFailed,
  joinerRole,
  pairGuide,
  permissionLine,
} from "../../app/pairguide.js";

const WAITS = ["H3", "J3", "J4"];
const TECHNICAL = /\b(address|port|SSID|LAN|IP)\b/i;

test("every state has a sentence and exactly one primary action, or is a wait with its limit", () => {
  for (const state of STATES) {
    for (const role of ["leader", "follower"]) {
      const g = pairGuide({ state, role, sdk: 34, ssid: "DIRECT-ab", password: "pw12", drill: "Ocho", size: "3 MB" });
      assert.equal(g.state, state);
      assert.ok(g.say.trim().length > 0, `${state} says nothing`);
      if (WAITS.includes(state)) {
        assert.equal(g.primary, null, `${state} is a short wait`);
        assert.ok(g.wait.ms > 0 && g.wait.then.length > 0, `${state} has its limit and next state`);
      } else {
        assert.ok(g.primary && g.primary.label && g.primary.action, `${state} has no primary`);
        assert.ok(!Array.isArray(g.primary), `${state} has more than one primary`);
      }
      assert.ok(g.secondary === null || (g.secondary.label && g.secondary.action), `${state}: one quiet link at most`);
      assert.doesNotMatch(g.say, TECHNICAL, `${state} uses a technical word`);
    }
  }
});

test("C3 is a wait with its next state and a Cancel", () => {
  const g = pairGuide({ state: "C3", drill: "Ocho", progress: "1.0 of 3.0 MB" });
  assert.equal(g.primary.label, "Cancel");
  assert.deepEqual(g.wait.then, ["C1", "C4"]);
  assert.match(g.say, /Getting Ocho from your partner… 1.0 of 3.0 MB/);
});

test("the waits' limits are the SPEC's", () => {
  assert.equal(pairGuide({ state: "H3" }).wait.ms, HOTSPOT_MS);
  assert.equal(HOTSPOT_MS, 15_000);
  assert.equal(pairGuide({ state: "J3" }).wait.ms, JOIN_WIFI_MS);
  assert.equal(JOIN_WIFI_MS, 20_000);
  assert.equal(pairGuide({ state: "J4" }).wait.ms, REACH_MS);
  assert.equal(REACH_MS, 4000);
});

test("the role sentence: the first screen and every code screen, both roles; Swap is the caller's", () => {
  assert.equal(pairGuide({ state: "first", role: "leader" }).roles, "You lead.");
  assert.equal(pairGuide({ state: "first", role: "follower" }).roles, "You follow.");
  for (const state of ["H1", "H4"]) {
    assert.equal(pairGuide({ state, role: "leader" }).roles, "You lead, your partner follows.");
    assert.equal(pairGuide({ state, role: "follower" }).roles, "You follow, your partner leads.");
  }
  assert.equal(pairGuide({ state: "H7", role: "follower", address: true }).roles, "You follow, your partner leads.");
  assert.equal(pairGuide({ state: "H7", role: "follower" }).roles, null, "no code, no role line");
  for (const state of ["J3", "J4"]) assert.equal(pairGuide({ state, role: "leader" }).roles, null, "the joiner's role is the host's to give");
});

test("the first screen: Show a code keeps the role, Join takes the other", () => {
  const g = pairGuide({ state: "first", role: "leader" });
  assert.equal(g.primary.label, "Show a code");
  assert.equal(g.other.label, "Join your partner");
  assert.equal(g.other.note, JOIN_NOTE);
  assert.equal(joinerRole("leader"), "follower");
  assert.equal(joinerRole("follower"), "leader");
});

test("C1 says the role on both phones, and once when the joiner was set the same as the host", () => {
  assert.equal(pairGuide({ state: "C1", role: "leader" }).say, "Connected. You lead, your partner follows.");
  assert.equal(pairGuide({ state: "C1", role: "follower" }).say, "Connected. You follow, your partner leads.");
  const same = pairGuide({ state: "C1", role: "follower", wanted: "leader" });
  assert.match(same.say, /Your partner's phone leads, so this one follows for now\.$/);
  assert.equal(pairGuide({ state: "C1", role: "follower", wanted: "follower" }).say, "Connected. You follow, your partner leads.");
});

test("the QR box exists only on H1, H4 and H7 with an address", () => {
  const coded = STATES.filter((state) => pairGuide({ state }).code);
  assert.deepEqual(coded, ["H1", "H4"]);
  const h7 = pairGuide({ state: "H7", address: true });
  assert.ok(h7.code);
  assert.equal(h7.under, "Your partner joins this phone's hotspot in their Wi-Fi settings first.");
  assert.equal(h7.secondary.label, "Show me how");
});

test("the host starts on a code with an address, else on the hotspot offer; Android's refusals pick a state", () => {
  assert.equal(hostStart(["192.168.1.5"]), "H1");
  assert.equal(hostStart([]), "H2");
  assert.equal(hotspotFailed({ code: "denied" }), "H5");
  assert.equal(hotspotFailed({ code: "denied-always" }), "H5", "Allow then opens the app's settings page");
  assert.equal(hotspotFailed({ code: "location-off" }), "H6");
  assert.equal(hotspotFailed({ code: "failed-2" }), "H7");
  assert.equal(hotspotFailed(new Error("boom")), "H7");
});

test("H2 carries the one permission sentence for the phone's Android", () => {
  assert.match(pairGuide({ state: "H2", sdk: 34 }).say, /nearby devices/);
  assert.match(pairGuide({ state: "H2", sdk: 30 }).say, /Location on/);
  assert.equal(permissionLine(33).split(". ").length, 1);
});

test("Show me how keeps the three steps, and says where the hotspot is without its page", () => {
  assert.match(byHand(), /^1\. .* 2\. .* 3\. /);
  assert.match(byHand(true), /network settings/);
});

test("an unknown state is an error, not a blank screen", () => {
  assert.throws(() => pairGuide({ state: "H9" }));
});
