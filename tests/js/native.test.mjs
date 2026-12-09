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
