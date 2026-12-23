// Everything that differs between the Android app and a browser (SPEC section 11, "The Android
// app"). In the app (Capacitor) the native side is used; in a browser, the web API, so that
// `tango serve` still previews the app on the computer. The rest of the app does not branch.

const cap = globalThis.Capacitor;

/** Running inside the Android app, not in a browser. */
export const isApp = Boolean(cap?.isNativePlatform?.());

// The app has no bundler, so @capacitor/core and its `registerPlugin` are never loaded: the native
// bridge alone puts each installed plugin on `Capacitor.Plugins`. A plugin that is not installed
// is null, and its browser path is used.
const plugin = (name) => (isApp ? (cap.registerPlugin?.(name) ?? cap.Plugins?.[name] ?? null) : null);
const Tango = plugin("TangoNative");
const App = plugin("App");
const Share = plugin("Share");
const Filesystem = plugin("Filesystem");

// ---------- the screen stays on during a run or a Learn card ----------

let wakeLock = null;
let awake = false;

export async function keepScreenOn(on) {
  awake = on;
  if (Tango) return Tango.keepScreenOn({ on });
  if (!on) {
    if (wakeLock) wakeLock.release().catch(() => {});
    wakeLock = null;
    return;
  }
  try {
    if ("wakeLock" in navigator) wakeLock = await navigator.wakeLock.request("screen");
  } catch {
    /* not granted (e.g. battery saver); the drill still runs */
  }
}

// A browser drops the wake lock when the page is hidden: take it again on return.
document.addEventListener("visibilitychange", () => {
  if (!Tango && awake && document.visibilityState === "visible") keepScreenOn(true);
});

// ---------- a run: headset buttons, audio focus, playing on with the screen off ----------

let keepAlive = null; // browser: a silent looping <audio> owns the media session
let listeners = [];

function silentWav(seconds = 1, rate = 8000) {
  const n = seconds * rate;
  const buf = new ArrayBuffer(44 + n);
  const v = new DataView(buf);
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF");
  v.setUint32(4, 36 + n, true);
  str(8, "WAVEfmt ");
  v.setUint32(16, 16, true);
  v.setUint16(20, 1, true); // PCM
  v.setUint16(22, 1, true); // mono
  v.setUint32(24, rate, true);
  v.setUint32(28, rate, true);
  v.setUint16(32, 1, true);
  v.setUint16(34, 8, true); // 8-bit
  str(36, "data");
  v.setUint32(40, n, true);
  new Uint8Array(buf, 44).fill(128); // 8-bit silence
  return URL.createObjectURL(new Blob([buf], { type: "audio/wav" }));
}

/**
 * A run starts: one headset press calls `toggle`, a double press (delivered as "next") `what`;
 * in the app a call, another player or the headset unplugged calls `interrupt`.
 */
export async function startRun(title, { toggle, what, interrupt }) {
  if (Tango) {
    // The native side replaces the run before this one itself and keeps its playback service:
    // stopping that service and starting it again at once can close the app.
    for (const l of listeners) await l.remove();
    listeners = await Promise.all([
      Tango.addListener("toggle", () => toggle()),
      Tango.addListener("what", () => what()),
      Tango.addListener("interrupt", () => interrupt()),
    ]);
    return Tango.startRun({ title });
  }
  await endRun();
  if (!keepAlive) {
    keepAlive = new Audio(silentWav());
    keepAlive.loop = true;
  }
  keepAlive.play().catch(() => {});
  if (!("mediaSession" in navigator)) return;
  try {
    navigator.mediaSession.metadata = new MediaMetadata({ title, artist: "Tango Sergeant" });
  } catch {
    /* MediaMetadata missing */
  }
  const handlers = { nexttrack: what, play: toggle, pause: toggle };
  for (const [action, fn] of Object.entries(handlers)) {
    try {
      navigator.mediaSession.setActionHandler(action, () => fn());
    } catch {
      /* action not supported */
    }
  }
}

export async function endRun() {
  for (const l of listeners) await l.remove();
  listeners = [];
  if (Tango) return Tango.endRun();
  if (keepAlive) keepAlive.pause();
}

// ---------- the back button (the app only) ----------

/** `handler()` returns true when it handled the press; otherwise the app goes to the background. */
export function onBack(handler) {
  if (!App) return;
  App.addListener("backButton", () => {
    if (!handler()) App.minimizeApp();
  });
}

// ---------- progress export ----------

/** The progress file: downloaded in a browser, through the share sheet in the app. */
export async function exportFile(name, text) {
  if (Share && Filesystem) {
    const { uri } = await Filesystem.writeFile({ path: name, data: text, directory: "CACHE", encoding: "utf8" });
    await Share.share({ title: name, files: [uri] });
    return;
  }
  const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/**
 * How the app ended last time when it crashed or lost its page (the native side keeps it, and
 * hands it over once), or null.
 */
export async function lastExit() {
  if (!Tango?.lastExit) return null;
  try {
    return (await Tango.lastExit()).text || null;
  } catch {
    return null; // a native side from before lastExit
  }
}

// ---------- two phones in sync (SPEC 11; P18 stage A) ----------

/** The native link (a UDP socket stamped natively) is there: in the app, not in a browser. */
export const hasSocket = Boolean(Tango);

/**
 * Round trips to `tango sync peer` (or, later, the partner's phone): {samples, lost, bad, via}.
 * The app uses its native socket; a browser has none and posts over HTTP.
 */
export async function clockExchange(opts) {
  if (Tango) return { via: "socket", ...(await Tango.clockExchange(opts)) };
  const { httpExchange } = await import("./clocklink.js?v=5b19aa4f358c");
  return httpExchange(opts);
}

/** The native monotonic clock in microseconds, or null in a browser. */
export async function nativeNow() {
  if (!Tango) return null;
  try {
    return (await Tango.now()).us;
  } catch {
    return null; // a native side from before P18
  }
}

/** Where the sound goes now: {id, kind, name}. A browser cannot tell; it is one output. */
export async function audioOutput() {
  if (Tango) {
    try {
      return await Tango.audioOutput();
    } catch {
      /* a native side from before P18 */
    }
  }
  return { id: "default", kind: "default", name: "This device's sound" };
}

/** {addresses, sdk}: the phone's IPv4 addresses and Android version, or nothing in a browser. */
export async function deviceNetwork() {
  if (!Tango) return { addresses: [], sdk: null };
  try {
    return await Tango.addresses();
  } catch {
    return { addresses: [], sdk: null };
  }
}

/** Open the app's local-only hotspot: {ssid, password}; throws with Android's reason (code). */
export async function startHotspot() {
  if (!Tango) throw Object.assign(new Error("Only in the Android app."), { code: "browser" });
  return Tango.startHotspot();
}

export async function stopHotspot() {
  if (Tango) await Tango.stopHotspot().catch(() => {});
}

// ---------- the pair link (SPEC 11; P18 stage B) ----------

/**
 * The native pair socket (PairLink.java): the host listens, the joiner dials; packets that
 * open under the key come to `onPacket` as objects, clock requests are answered natively.
 * Null in a browser, which reaches only `tango sync pair`, over HTTP (pairwire.js).
 */
export class NativeWire {
  constructor({ onPacket }) {
    this.onPacket = onPacket;
    this.listener = null;
  }

  async open() {
    if (!this.listener) {
      this.listener = await Tango.addListener("pairPacket", ({ json }) => {
        try {
          this.onPacket(JSON.parse(json));
        } catch {
          /* not JSON: dropped */
        }
      });
    }
  }

  /** Listen on `port` (another if it is taken): resolves the port listened on. */
  async listen({ port, key }) {
    await this.open();
    return (await Tango.pairListen({ port, key })).port;
  }

  async dial({ host, port, key }) {
    await this.open();
    await Tango.pairDial({ host, port, key });
  }

  send(packet) {
    Tango.pairSend({ json: JSON.stringify(packet) }).catch(() => {});
  }

  start() {}

  async stop() {
    await Tango.pairClose().catch(() => {});
    await this.listener?.remove();
    this.listener = null;
  }
}

export const nativeWire = (opts) => (Tango?.pairListen ? new NativeWire(opts) : null);

/** Join the partner's app hotspot through Android's own dialog (way 2 of "Pairing"). */
export async function joinWifi({ ssid, password }) {
  if (!Tango?.joinWifi) throw Object.assign(new Error("Only in the Android app."), { code: "browser" });
  return Tango.joinWifi({ ssid, password });
}

export async function leaveWifi() {
  if (Tango?.leaveWifi) await Tango.leaveWifi().catch(() => {});
}

/**
 * Open one of Android's settings pages (SPEC 11, "Pairing guides the user"): `which` is "wifi",
 * "hotspot", "location" or "app" (this app's page, for a permission Android no longer asks).
 * Resolves the page opened ("network" where a phone has no hotspot page), or null where there is
 * none: a browser, or a native side from before this.
 */
export async function openSettings(which) {
  if (!Tango?.openSettings) return null;
  try {
    return (await Tango.openSettings({ which })).opened || which;
  } catch {
    return null;
  }
}

/** Open the phone's camera app, which reads the partner's code and opens its link here. */
export async function openCamera() {
  if (!Tango?.openCamera) return false;
  try {
    await Tango.openCamera();
    return true;
  } catch {
    return false;
  }
}

/** Run `fn` each time the app comes back to the front (after Android's settings, the camera). */
export function onResume(fn) {
  if (App) {
    App.addListener("resume", () => fn());
    return;
  }
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && fn());
}

/**
 * A pairing link opened the app (the camera app scanned the partner's code): `fn(url)` now
 * for the link that started the app, and for every one after.
 */
export async function onPairLink(fn) {
  if (!App) return;
  App.addListener("appUrlOpen", ({ url }) => url?.startsWith("tangosergeant:") && fn(url));
  try {
    const launch = await App.getLaunchUrl();
    if (launch?.url?.startsWith("tangosergeant:")) fn(launch.url);
  } catch {
    /* an older App plugin */
  }
}

/** The sound's output changing during a run: `fn({id, kind, name})`. */
export function onOutputChange(fn) {
  if (Tango) {
    Tango.addListener("output", (out) => fn(out));
    return;
  }
  navigator.mediaDevices?.addEventListener?.("devicechange", async () => fn(await audioOutput()));
}

/** The app's version and build date (Settings), or null in a browser. */
export async function appVersion() {
  if (!App) return null;
  const info = await App.getInfo();
  return `${info.version} (${info.build})`;
}
