// Two phones in sync, the screens of stage A (SPEC section 11; P18): "Two phones" (each phone's
// delay through its earphones, the re-check), "Tap along", and the Sync lab, which measures what
// item 1 asks of one phone (latency figures, the audio clock, tap runs) and the link to
// `tango sync peer` (item 3a). Pairing two phones comes with stage B. The arithmetic is in
// DOM-free modules: tapalong.js, clocks.js, clocklink.js, syncwords.js.

import { AUDIO_SCATTER_MS, audioClock, drift, exchangeStats, tie, verdict } from "./clocks.js?v=5b19aa4f358c";
import { parsePeer } from "./clocklink.js?v=5b19aa4f358c";
import {
  audioOutput,
  clockExchange,
  deviceNetwork,
  exportFile,
  hasSocket,
  isApp,
  keepScreenOn,
  nativeNow,
  startHotspot,
  stopHotspot,
} from "./native.js?v=5b19aa4f358c";
import {
  DISCLAIMER,
  HOTSPOT_BEFORE,
  HOTSPOT_BY_HAND,
  HOTSPOT_LOCATION_OFF,
  HOTSPOT_REFUSED,
  linkRefusal,
  readout,
} from "./syncwords.js?v=5b19aa4f358c";
import {
  AGAIN,
  CLICKS,
  IN_STEP,
  INTERVAL_MS,
  RECHECK,
  RECHECK_CLICKS,
  TapStore,
  clickSamples,
  estimate,
  median,
  recheck,
} from "./tapalong.js?v=5b19aa4f358c";

const $ = (id) => document.getElementById(id);
const store = new TapStore();
const LAB = "syncLab";
const KEEP = 60; // entries of each kind the lab keeps

let app = null; // { context, show }
let tapMode = "first"; // first | recheck | lab
let tapRun = null;
let driftRun = null;

const ms = (v, digits = 0) => `${v.toFixed(digits)} ms`;

// ---------- the lab's log, kept on this phone ----------

function lab() {
  try {
    return { taps: [], audio: [], links: [], ...JSON.parse(localStorage.getItem(LAB) || "{}") };
  } catch {
    return { taps: [], audio: [], links: [] };
  }
}

function labAdd(kind, entry) {
  const log = lab();
  log[kind] = [...log[kind], { ...entry, when: new Date().toISOString() }].slice(-KEEP);
  localStorage.setItem(LAB, JSON.stringify(log));
  return log;
}

// ---------- Two phones ----------

async function showTwoPhones() {
  const out = await audioOutput();
  const kept = store.get(out.id);
  $("sync-output").textContent = `Sound goes to: ${out.name}`;
  $("sync-kept").textContent = kept
    ? `Your delay here: ${ms(kept.mine)} (spread ${ms(kept.spread)}), from ${new Date(kept.at).toLocaleDateString()}.`
    : "No tap result for this output yet.";
  $("sync-recheck").disabled = !kept;
  refreshReadout();
}

/** Settings' readout line, shown when there is anything to show. */
export function refreshReadout() {
  const links = lab().links;
  const last = links[links.length - 1];
  const text = readout(store.all(), last ? { least: last.least, ratePpm: last.ratePpm } : null);
  $("sync-readout").textContent = text;
  $("sync-readout").hidden = !text || $("open-sync").hidden; // not on the public preview
}

export async function openSync(screen = "sync") {
  if (screen === "synclab") return openLab();
  if (screen === "tap") return openTap("first");
  app.show("sync");
  await showTwoPhones();
}

// ---------- Tap along ----------

function tapWords(mode) {
  const n = mode === "recheck" ? RECHECK_CLICKS : CLICKS;
  return `Put on the earphones you dance with. A click comes every ${INTERVAL_MS / 1000} s, ${n} of them: tap the pad on every click, by ear. The first four taps are not counted.`;
}

async function openTap(mode) {
  tapMode = mode;
  stopTap();
  app.show("tap");
  $("tap-title").textContent = mode === "recheck" ? "Tap along again" : "Tap along";
  $("tap-how").textContent = tapWords(mode);
  $("tap-result").textContent = "";
  $("tap-count").textContent = "";
  $("tap-start").hidden = false;
  $("tap-start").textContent = "Start";
  $("tap-pad").disabled = true;
  const out = await audioOutput();
  $("tap-output").textContent = `Sound goes to: ${out.name}`;
}

// Page time (performance.now()) minus context time (ms) of the sound leaving the output, from
// getOutputTimestamp() (stamped: true); where the output does not report it, from currentTime
// and the reported latency.
function pageOffset(ctx) {
  if (ctx.getOutputTimestamp) {
    const ts = ctx.getOutputTimestamp();
    if (ts.contextTime > 0 && ts.performanceTime > 0) {
      return { stamped: true, value: ts.performanceTime - ts.contextTime * 1000 };
    }
  }
  const latency = (ctx.outputLatency || ctx.baseLatency || 0) * 1000;
  return { stamped: false, value: performance.now() - ctx.currentTime * 1000 + latency };
}

/** The run's mapping: the median of the stamped readings, else of the others. */
function runOffset(readings) {
  const stamped = readings.filter((r) => r.stamped);
  return median((stamped.length >= 5 ? stamped : readings).map((r) => r.value));
}

function clickBuffer(ctx) {
  const samples = clickSamples(ctx.sampleRate);
  const buf = ctx.createBuffer(1, samples.length, ctx.sampleRate);
  buf.copyToChannel(samples, 0);
  return buf;
}

async function startTap() {
  const ctx = app.context();
  await ctx.resume();
  stopTap();
  const output = await audioOutput();
  const count = tapMode === "recheck" ? RECHECK_CLICKS : CLICKS;
  const buf = clickBuffer(ctx);
  const t0 = ctx.currentTime + 1.5;
  const times = Array.from({ length: count }, (_, i) => t0 + (i * INTERVAL_MS) / 1000);
  const sources = times.map((t) => {
    const s = ctx.createBufferSource();
    s.buffer = buf;
    s.connect(ctx.destination);
    s.start(t);
    return s;
  });
  tapRun = { output, times, sources, taps: [], offsets: [], timer: null, end: null };
  // The counter shows taps, never the clicks: the clicks are to be heard, not seen.
  tapRun.timer = setInterval(() => tapRun?.offsets.push(pageOffset(ctx)), 50);
  tapRun.end = setTimeout(finishTap, (t0 - ctx.currentTime + (count * INTERVAL_MS) / 1000 + 0.6) * 1000);
  $("tap-start").hidden = true;
  $("tap-pad").disabled = false;
  $("tap-result").textContent = "";
  $("tap-count").textContent = "Listen, and tap on every click.";
  keepScreenOn(true);
}

function stopTap() {
  if (!tapRun) return;
  clearInterval(tapRun.timer);
  clearTimeout(tapRun.end);
  for (const s of tapRun.sources) {
    try {
      s.stop();
    } catch {
      /* already over */
    }
  }
  tapRun = null;
  keepScreenOn(false);
  $("tap-pad").disabled = true;
}

function onTap(ev) {
  if (!tapRun) return;
  ev.preventDefault();
  tapRun.taps.push(ev.timeStamp); // the touch's own time, not when the page handled it
  $("tap-count").textContent = `${tapRun.taps.length} taps`;
  const pad = $("tap-pad");
  pad.classList.remove("hit");
  void pad.offsetWidth; // restart the flash
  pad.classList.add("hit");
}

function finishTap() {
  if (!tapRun) return;
  const run = tapRun;
  const offset = runOffset(run.offsets.length ? run.offsets : [pageOffset(app.context())]);
  stopTap();
  const clicks = run.times.map((t) => t * 1000 + offset);
  const r = estimate(clicks, run.taps, tapMode === "recheck" ? RECHECK : {});
  const { output } = run;
  labAdd("taps", {
    mode: tapMode,
    output: output.id,
    name: output.name,
    ok: r.ok,
    delay: r.delay,
    spread: r.spread,
    good: r.good,
    used: r.used,
  });
  $("tap-start").hidden = false;
  $("tap-start").textContent = "Tap again";
  if (!r.ok) {
    const why = r.spread === null ? `${r.good} taps on the beat` : `${r.good} taps on the beat, spread ${ms(r.spread)}`;
    $("tap-result").textContent = `${AGAIN}. (${why}.)`;
    return;
  }
  const entry = { mine: r.delay, spread: r.spread, good: r.good, name: output.name, kind: output.kind };
  if (tapMode === "recheck") {
    const old = store.get(output.id);
    const next = recheck(old, { mine: r.delay });
    if (next.inStep) {
      $("tap-result").textContent = `${IN_STEP}. (${ms(r.delay)} now, ${ms(old.mine)} kept: nothing changed.)`;
    } else {
      store.set(output.id, { ...entry, ...next.store, at: Date.now() });
      $("tap-result").textContent = `Updated for ${output.name}: ${ms(r.delay)} (was ${old ? ms(old.mine) : "none"}).`;
    }
  } else {
    store.set(output.id, { ...entry, fineTune: null, at: Date.now() });
    $("tap-result").textContent = `Your delay on ${output.name}: ${ms(r.delay)} (spread ${ms(r.spread)}, ${r.good} of ${r.used} taps). Kept for this output.`;
  }
  refreshReadout();
}

function tapBack() {
  stopTap();
  if (tapMode === "lab") openLab();
  else openSync();
}

// ---------- the Sync lab ----------

async function openLab() {
  stopTap();
  app.show("synclab");
  $("lab-hotspot-box").hidden = !isApp;
  $("lab-peer").value = localStorage.getItem("syncPeer") || "";
  await showAudio();
  showTaps();
  showLinks();
}

async function showAudio() {
  const ctx = app.context();
  const out = await audioOutput();
  const net = await deviceNetwork();
  const lines = [
    `Output: ${out.name} (${out.kind})`,
    `Sample rate ${ctx.sampleRate} Hz; baseLatency ${ms((ctx.baseLatency || 0) * 1000, 1)}; outputLatency ${
      ctx.outputLatency === undefined ? "not given" : ms(ctx.outputLatency * 1000, 1)
    } (while sound plays)`,
    `Link: ${hasSocket ? "native socket" : "this browser, over HTTP"}`,
  ];
  if (net.sdk) lines.push(`Android API ${net.sdk}; addresses: ${net.addresses.join(", ") || "none"}`);
  const audio = lab().audio.filter((a) => a.output === out.id);
  for (const a of audio.slice(-3)) {
    lines.push(
      `Audio clock ${a.when.slice(11, 16)}: scatter ${ms(a.scatter, 2)} (${a.scatter < AUDIO_SCATTER_MS ? "under" : "OVER"} ${AUDIO_SCATTER_MS} ms), rate ${a.ratePpm.toFixed(1)} ppm, ${a.n} readings` +
        (a.tie ? `; native clock tie within ${ms(a.tie.width / 2, 2)}` : ""),
    );
  }
  $("lab-audio").textContent = lines.join("\n");
}

async function measureClock() {
  const ctx = app.context();
  await ctx.resume();
  const button = $("lab-clock");
  button.disabled = true;
  keepScreenOn(true);
  // A silent loop keeps the output running while the clock is read.
  const silent = ctx.createBufferSource();
  silent.buffer = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
  silent.loop = true;
  silent.connect(ctx.destination);
  silent.start();
  const readings = [];
  const latencies = [];
  const started = performance.now();
  await new Promise((resolve) => {
    const timer = setInterval(() => {
      const ts = ctx.getOutputTimestamp ? ctx.getOutputTimestamp() : { contextTime: 0, performanceTime: 0 };
      readings.push({ contextTime: ts.contextTime, performanceTime: ts.performanceTime });
      if (ctx.outputLatency !== undefined) latencies.push(ctx.outputLatency * 1000);
      const left = Math.ceil(60 - (performance.now() - started) / 1000);
      button.textContent = `Measuring: ${left} s`;
      if (left <= 0) {
        clearInterval(timer);
        resolve();
      }
    }, 100);
  });
  silent.stop();
  let tied = null;
  if (isApp) {
    const tries = [];
    for (let i = 0; i < 20; i++) {
      const before = performance.now();
      const native = await nativeNow();
      const after = performance.now();
      if (native !== null) tries.push({ before, native, after });
    }
    tied = tie(tries);
  }
  const a = audioClock(readings);
  const out = await audioOutput();
  if (a.n >= 10) {
    labAdd("audio", {
      output: out.id,
      name: out.name,
      ...a,
      outputLatency: latencies.length ? median(latencies) : null,
      baseLatency: (ctx.baseLatency || 0) * 1000,
      tie: tied,
    });
  } else {
    $("lab-audio").textContent += "\nThe audio clock gave no readings (getOutputTimestamp).";
  }
  button.textContent = "Measure the audio clock (60 s)";
  button.disabled = false;
  keepScreenOn(false);
  await showAudio();
}

function showTaps() {
  const runs = lab().taps.filter((t) => t.mode !== "recheck");
  const byOutput = new Map();
  for (const t of runs) byOutput.set(t.output, [...(byOutput.get(t.output) || []), t]);
  const lines = [];
  const lastOf = {};
  for (const [, list] of byOutput) {
    const name = list[0].name;
    lines.push(`${name}:`);
    for (const t of list.slice(-6)) {
      lines.push(
        t.ok
          ? `  ${t.when.slice(11, 16)}  ${ms(t.delay)}  spread ${ms(t.spread)}  ${t.good}/${t.used}`
          : `  ${t.when.slice(11, 16)}  refused (${t.good} good${t.spread === null ? "" : `, spread ${ms(t.spread)}`})`,
      );
    }
    const good = list.filter((t) => t.ok).slice(-3);
    if (good.length === 3) {
      const ds = good.map((t) => t.delay);
      const span = Math.max(...ds) - Math.min(...ds);
      lines.push(`  last three agree within ${ms(span)}: ${span <= 15 ? "pass" : "FAIL"} (gate 15 ms)`);
    }
    if (good.length) lastOf[list[0].output.split(":")[0]] = good[good.length - 1].delay;
  }
  if (lastOf.bluetooth !== undefined && lastOf.speaker !== undefined) {
    lines.push(`Bluetooth minus speaker: ${ms(lastOf.bluetooth - lastOf.speaker)}`);
  }
  $("lab-taps").textContent = lines.join("\n") || "No runs yet.";
}

function describeLink(s, via) {
  const why = verdict(s);
  return (
    `${via}: ${s.n} round trips; least ${ms(s.least, 1)}, median ${ms(s.median, 1)}, 95th ${ms(s.p95, 1)}; ` +
    `${s.best} best agree within ${ms(s.agree, 2)}: ${why ? `would not pair (${why})` : "pass"}`
  );
}

function showLinks(extra = "") {
  const links = lab().links.slice(-5);
  const lines = links.map((l) => `${l.when.slice(11, 19)} ${describeLink(l, l.via)}` + (l.lost ? `; ${l.lost} lost` : ""));
  const last = links[links.length - 1];
  if (last?.ratePpm !== undefined) {
    lines.push(`Over ${(last.spanS / 60).toFixed(1)} min: rate difference ${last.ratePpm.toFixed(1)} ppm, offset scatter ${ms(last.scatter, 2)}, moved ${ms(last.moved, 2)}`);
  }
  if (extra) lines.push(extra);
  $("lab-link-out").textContent = lines.join("\n") || "No runs yet.";
}

async function oneLinkRun(peer) {
  const r = await clockExchange({ ...peer, count: 40 });
  const s = exchangeStats(r.samples);
  return { r, s };
}

function readPeer() {
  const text = $("lab-peer").value;
  const peer = parsePeer(text);
  localStorage.setItem("syncPeer", text.trim());
  return peer;
}

async function measureLink() {
  let peer;
  try {
    peer = readPeer();
  } catch (err) {
    showLinks(err.message);
    return;
  }
  $("lab-link").disabled = true;
  showLinks("Measuring…");
  try {
    const { r, s } = await oneLinkRun(peer);
    if (!s.n) {
      showLinks(linkRefusal(s));
      return;
    }
    labAdd("links", { via: r.via, lost: r.lost, bad: r.bad, ...s });
    showLinks(verdict(s) ? linkRefusal(s) : "");
    refreshReadout();
  } catch (err) {
    showLinks(`The link failed: ${err?.message || err}`);
  } finally {
    $("lab-link").disabled = false;
  }
}

async function measureDrift() {
  if (driftRun) {
    driftRun.stop = true;
    return;
  }
  let peer;
  try {
    peer = readPeer();
  } catch (err) {
    showLinks(err.message);
    return;
  }
  driftRun = { stop: false };
  $("lab-drift").textContent = "Stop";
  keepScreenOn(true);
  const points = [];
  let last = null;
  try {
    for (let i = 0; i < 30 && !driftRun.stop; i++) {
      const started = performance.now();
      const { r, s } = await oneLinkRun(peer);
      if (s.n) {
        points.push([s.at, s.offset]);
        last = { via: r.via, lost: r.lost, bad: r.bad, ...s, ...(points.length > 1 ? drift(points) : {}) };
      }
      showLinks(`Run ${i + 1} of 30${last?.ratePpm !== undefined ? `: ${last.ratePpm.toFixed(1)} ppm so far` : ""}`);
      const wait = 10_000 - (performance.now() - started);
      for (let t = 0; t < wait && !driftRun.stop; t += 250) await new Promise((res) => setTimeout(res, 250));
    }
    if (last) labAdd("links", last);
    showLinks();
    refreshReadout();
  } catch (err) {
    showLinks(`The link failed: ${err?.message || err}`);
  } finally {
    driftRun = null;
    keepScreenOn(false);
    $("lab-drift").textContent = "5 minutes";
  }
}

async function hotspotBefore() {
  const net = await deviceNetwork();
  $("lab-hotspot-text").textContent = net.sdk && net.sdk >= 33 ? HOTSPOT_BEFORE.nearby : HOTSPOT_BEFORE.location;
  $("lab-hotspot-before").hidden = false;
}

async function hotspotGo() {
  $("lab-hotspot-before").hidden = true;
  const out = $("lab-hotspot-out");
  out.hidden = false;
  out.textContent = "Opening…";
  try {
    const h = await startHotspot();
    out.textContent = [
      `Wi-Fi name: ${h.ssid}`,
      `Password: ${h.password}`,
      "Join it from the computer, run tango sync peer there, and type the address it shows for this Wi-Fi.",
    ].join("\n");
    $("lab-hotspot-close").hidden = false;
    labAdd("links", { via: "hotspot", n: 0, note: "hotspot opened" });
  } catch (err) {
    const code = err?.code || "";
    const first = code === "location-off" ? HOTSPOT_LOCATION_OFF : code === "denied" ? HOTSPOT_REFUSED : `The hotspot did not start: ${err?.message || err}`;
    out.textContent = [first, "", "By hand:", ...HOTSPOT_BY_HAND.map((s, i) => `${i + 1}. ${s}`)].join("\n");
    labAdd("links", { via: "hotspot", n: 0, note: `hotspot failed: ${code} ${err?.message || err}` });
  }
}

async function hotspotClose() {
  await stopHotspot();
  $("lab-hotspot-close").hidden = true;
  $("lab-hotspot-out").textContent = "The hotspot is closed.";
}

async function resultsText() {
  const log = lab();
  const net = await deviceNetwork();
  const out = await audioOutput();
  const ctx = app.context();
  return JSON.stringify(
    {
      what: "Tango Sergeant sync lab",
      when: new Date().toISOString(),
      device: { userAgent: navigator.userAgent, sdk: net.sdk, addresses: net.addresses, socket: hasSocket },
      output: out,
      audio: { sampleRate: ctx.sampleRate, baseLatency: ctx.baseLatency, outputLatency: ctx.outputLatency },
      kept: store.all(),
      ...log,
    },
    null,
    1,
  );
}

async function copyResults() {
  const text = await resultsText();
  try {
    await navigator.clipboard.writeText(text);
    $("lab-copy").textContent = "Copied";
  } catch {
    $("lab-copy").textContent = "Could not copy: use Share";
  }
  setTimeout(() => ($("lab-copy").textContent = "Copy the results"), 2500);
}

function clearResults() {
  localStorage.removeItem(LAB);
  showTaps();
  showLinks();
  showAudio();
}

// ---------- wiring ----------

/** Called once by app.js: `context()` gives the app's AudioContext, `show(id)` changes screen. */
export function initSync({ context, show }) {
  app = { context, show };
  $("sync-disclaimer").textContent = DISCLAIMER;
  $("open-sync").addEventListener("click", () => openSync());
  $("sync-tap").addEventListener("click", () => openTap("first"));
  $("sync-recheck").addEventListener("click", () => openTap("recheck"));
  $("sync-open-lab").addEventListener("click", () => openLab());
  $("sync-back").addEventListener("click", () => {
    refreshReadout();
    app.show("setup");
  });
  $("tap-start").addEventListener("click", () => startTap());
  $("tap-pad").addEventListener("pointerdown", onTap);
  $("tap-pad").addEventListener("contextmenu", (ev) => ev.preventDefault());
  $("tap-back").addEventListener("click", tapBack);
  $("lab-clock").addEventListener("click", () => measureClock());
  $("lab-tap").addEventListener("click", () => openTap("lab"));
  $("lab-link").addEventListener("click", () => measureLink());
  $("lab-drift").addEventListener("click", () => measureDrift());
  $("lab-hotspot").addEventListener("click", () => hotspotBefore());
  $("lab-hotspot-go").addEventListener("click", () => hotspotGo());
  $("lab-hotspot-cancel").addEventListener("click", () => ($("lab-hotspot-before").hidden = true));
  $("lab-hotspot-close").addEventListener("click", () => hotspotClose());
  $("lab-copy").addEventListener("click", () => copyResults());
  $("lab-share").addEventListener("click", async () => exportFile("sync-lab.json", await resultsText()));
  $("lab-clear").addEventListener("click", clearResults);
  $("lab-back").addEventListener("click", () => {
    if (driftRun) driftRun.stop = true;
    openSync();
  });
  refreshReadout();
  const hash = location.hash.slice(1);
  if (["sync", "synclab", "tap"].includes(hash)) openSync(hash);
}

/** The back button on these screens: true when handled. */
export function syncBack() {
  if (!$("tap").hidden) {
    tapBack();
    return true;
  }
  if (!$("synclab").hidden) {
    if (driftRun) driftRun.stop = true;
    openSync();
    return true;
  }
  if (!$("sync").hidden) {
    app.show("setup");
    return true;
  }
  return false;
}
