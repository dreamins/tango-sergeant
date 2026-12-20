import assert from "node:assert/strict";
import { test } from "node:test";

// The Android app's WebView as Capacitor's native bridge leaves it: no @capacitor/core, so no
// `registerPlugin`; the installed plugins on `Capacitor.Plugins`, each method a promise.
const calls = [];
globalThis.document = { addEventListener() {} };
globalThis.Capacitor = {
  isNativePlatform: () => true,
  Plugins: {
    TangoNative: {
      keepScreenOn: async (opts) => calls.push(["keepScreenOn", opts]),
      addListener: () => ({ remove: async () => {} }),
      startRun: async () => {},
      endRun: async () => {},
    },
    App: {
      getInfo: async () => ({ version: "1.0", build: "42" }),
      addListener: () => ({ remove: async () => {} }),
    },
  },
};

const native = await import("../../app/native.js");

test("the app's bridge without registerPlugin still loads the module", () => {
  assert.equal(native.isApp, true);
});

test("the plugins on Capacitor.Plugins are used", async () => {
  await native.keepScreenOn(true);
  assert.deepEqual(calls.at(-1), ["keepScreenOn", { on: true }]);
  assert.equal(await native.appVersion(), "1.0 (42)");
});

test("two phones: a native side from before P18 falls back; a new one is used", async () => {
  assert.equal((await native.audioOutput()).id, "default");
  assert.equal(await native.nativeNow(), null);
  assert.deepEqual(await native.deviceNetwork(), { addresses: [], sdk: null });
  const tango = globalThis.Capacitor.Plugins.TangoNative;
  tango.audioOutput = async () => ({ id: "bluetooth:Buds", kind: "bluetooth", name: "Buds" });
  tango.clockExchange = async (opts) => ({ samples: [], lost: opts.count, bad: 0 });
  tango.now = async () => ({ us: 123 });
  assert.equal((await native.audioOutput()).name, "Buds");
  assert.deepEqual(await native.clockExchange({ count: 2 }), { via: "socket", samples: [], lost: 2, bad: 0 });
  assert.equal(await native.nativeNow(), 123);
});
test("pairing: openSettings and openCamera fall back on an older native side, and are used on a new one", async () => {
  assert.equal(await native.openSettings("hotspot"), null);
  assert.equal(await native.openCamera(), false);
  const tango = globalThis.Capacitor.Plugins.TangoNative;
  tango.openSettings = async ({ which }) => (calls.push(["openSettings", which]), { opened: which === "hotspot" ? "network" : which });
  tango.openCamera = async () => calls.push(["openCamera"]);
  for (const which of ["wifi", "location", "app"]) assert.equal(await native.openSettings(which), which);
  assert.equal(await native.openSettings("hotspot"), "network", "a phone without a hotspot page");
  assert.equal(await native.openCamera(), true);
  assert.deepEqual(calls.at(-1), ["openCamera"]);
});