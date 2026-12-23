// Dancing together on two phones (SPEC section 11, "Two phones in sync"; P18 stage B): the
// screens and the glue. Pairing (a QR code and the line under it), the lobby (roles and swap,
// the drill both phones have, sending one, each dancer's own calls, tap along and the joiner's
// fine tune, ready and start), the paired run (the shared start, pause and resume, WHAT?, stop),
// the Learn card and the ratings, and what goes wrong in a run (a lost link, out of step, the
// sound's output changing). The logic is in DOM-free modules: paircode.js, pairlink.js,
// pairsession.js, pairdrills.js, pairclock.js, transfer.js; app.js plays the runs.
//
// In the app one phone listens on a native UDP socket (it shows the code: the host) and the
// other dials it (the joiner). A browser has no socket: it reaches only `tango sync pair` on the
// computer, over HTTP, as either role.

import { exchangeStats, tie as tieOf, verdict } from "./clocks.js?v=5b19aa4f358c";
import { Engine } from "./engine.js?v=5b19aa4f358c";
import {
  audioOutput,
  clockExchange,
  deviceNetwork,
  isApp,
  joinWifi,
  keepScreenOn,
  nativeNow,
  nativeWire,
  onOutputChange,
  onPairLink,
  onResume,
  openCamera,
  openSettings,
  startHotspot,
  stopHotspot,
} from "./native.js?v=5b19aa4f358c";
import * as packs from "./packs.js?v=5b19aa4f358c";
import {
  LINK_LOST,
  OUT_OF_STEP,
  PARTNER_ASKED_WORDS,
  RESUME_LEAD_MS,
  START_LEAD_MS,
  contextTimeFor,
  driftVerdict,
  moved,
  nextRest,
} from "./pairclock.js?v=5b19aa4f358c";
import { DEFAULT_PORT, codeAddresses, newKey, pairLink, parsePair, textLines } from "./paircode.js?v=5b19aa4f358c";
import { FROM_PARTNER, SEND_NOTICE, drillRows, inventory, sendLabel } from "./pairdrills.js?v=5b19aa4f358c";
import { HOTSPOT_MS, JOIN_WIFI_MS, POLL_MS, REACH_MS, byHand, hostStart, hotspotFailed, pairGuide } from "./pairguide.js?v=5b19aa4f358c";
import { PairLink, UPDATE_APP } from "./pairlink.js?v=5b19aa4f358c";
import { forPhone, newSession, receive } from "./pairsession.js?v=5b19aa4f358c";
import { HttpWire } from "./pairwire.js?v=5b19aa4f358c";
import { qrSvg } from "./qr.js?v=5b19aa4f358c";
import { chooseBuild, repStart } from "./session.js?v=5b19aa4f358c";
import { screenAt } from "./plan.js?v=5b19aa4f358c";
import { CLICK, INTERVAL_MS, TapStore, clickSamples, median } from "./tapalong.js?v=5b19aa4f358c";
import { DISCLAIMER, linkRefusal } from "./syncwords.js?v=5b19aa4f358c";
import { Receiver, Sender, sha256Hex } from "./transfer.js?v=5b19aa4f358c";

const $ = (id) => document.getElementById(id);
const OUT = "out/";
const taps = new TapStore();
export const FINE_MS = 60; // the joiner's fine tune, either way (SPEC 11, "Fine tune")
const EXCHANGE_MS = 10_000; // the clock exchange and drift report during a session (item 8)

let api = null; // app.js's side: see initPair
let content = null; // this app's content build id
let link = null;
let wire = null;
let self = null; // "host" | "joiner"
let peer = null; // {host, port, key} the dialer reached
let code = null; // the host's {addresses, port, key, ssid, password}
let shared = newSession();
let partnerBuilds = {};
let local = {};
let tieMs = 0; // native link clock minus page clock (the app); 0 in a browser
let ticker = 0;
let exchanger = 0;
let sender = null;
let receiver = null;
let sentNotice = false;
let run = null; // the run on this phone: {group, timeline, at, rep, anchor, partnerMoved, said}
let lastKey = "";
let notice = "";
let output = null;

// ---------- the clocks ----------

const linkNow = () => performance.now() + tieMs;
const sharedNow = () => (link ? link.sharedNow() : linkNow());

async function measureTie() {
  if (!isApp) return 0;
  const tries = [];
  for (let i = 0; i < 12; i++) {
    const before = performance.now();
    const native = await nativeNow();
    const after = performance.now();
    if (native !== null) tries.push({ before, native, after });
  }
  return tieOf(tries)?.offset ?? 0;
}

/** Page time minus context time (ms) of the sound leaving the output, as tap along reads it. */
function pageOffset(ctx) {
  const values = [];
  for (let i = 0; i < 5; i++) {
    const ts = ctx.getOutputTimestamp?.();
    if (ts && ts.contextTime > 0 && ts.performanceTime > 0) values.push(ts.performanceTime - ts.contextTime * 1000);
  }
  if (values.length) return median(values);
  const latency = (ctx.outputLatency || ctx.baseLatency || 0) * 1000;
  return performance.now() - ctx.currentTime * 1000 + latency;
}

/** This phone's delay through its output (tap along) and, on the joiner, the fine tune. */
function soundOf(out = output) {
  const kept = out ? taps.get(out.id) : null;
  return { delay: kept?.mine ?? 0, fine: self === "joiner" ? Number(kept?.fineTune || 0) : 0, kept };
}

/** The context time to schedule at so it is heard at shared instant `at` (ms). */
function contextTime(at) {
  const ctx = api.engine.context();
  const page = pageOffset(ctx);
  const { delay, fine } = soundOf();
  if (run) run.anchor = { pageOffset: page, offset: link?.offset ?? 0, tie: tieMs };
  return contextTimeFor(at, { offset: link?.offset ?? 0, tie: tieMs, pageOffset: page, delay, fine });
}

// ---------- pairing ----------

// The pairing screens draw what pairGuide says for `at`, the situation; nothing else.
let at = { state: "first" };
let sdk = null; // Android's version, for H2's permission sentence
let poll = 0; // H2 and H7 look for an address every POLL_MS
let onReturn = null; // what to do when the app comes back from Android's settings
let denial = ""; // the hotspot permission's last refusal: "denied" | "denied-always"
let noHotspotPage = false; // the hotspot settings opened the network settings instead
let joinCode = null; // the code the joiner dials (J5 and Reconnect dial it again)
let wanted = null; // the joiner's role setting before the host gave it the other (C1)

function draw(state, extra = {}) {
  at = { state, ...extra };
  const g = pairGuide({ ...at, role: api.role(), sdk, noHotspotPage });
  const show = (id, on) => ($(id).hidden = !on);
  $("pair-say").textContent = g.wait || g.say === g.roles ? "" : g.say;
  show("pair-say", !g.wait && g.say !== g.roles);
  $("pair-wait").textContent = g.wait ? g.wait.say : "";
  show("pair-wait", Boolean(g.wait));
  show("pair-code-box", g.code && Boolean(code?.addresses.length));
  if (g.code && code?.addresses.length) {
    $("pair-qr").innerHTML = qrSvg(pairLink(code), { scale: 6 });
    $("pair-lines").textContent = textLines(code).join("\n");
  } else {
    $("pair-qr").replaceChildren();
    $("pair-lines").textContent = "";
  }
  $("pair-under").textContent = g.under;
  show("pair-under", Boolean(g.under));
  $("pair-role-text").textContent = g.roles || "";
  show("pair-role", Boolean(g.roles));
  show("pair-enter", state === "J2" || state === "browser");
  $("pair-as-box").hidden = isApp;
  for (const [id, a] of [
    ["pair-primary", g.primary],
    ["pair-other", g.other],
    ["pair-secondary", g.secondary],
  ]) {
    $(id).textContent = a?.label || "";
    $(id).dataset.action = a?.action || "";
    show(id, Boolean(a));
  }
  $("pair-primary").disabled = false;
  $("pair-other-note").textContent = g.other?.note || "";
  show("pair-other-note", Boolean(g.other?.note));
  $("pair-how").textContent = extra.detail || "";
  show("pair-how", Boolean(extra.detail));
  clearInterval(poll);
  poll = 0;
  if ((state === "H2" || state === "H7") && !at.address && !at.seen) {
    // Only an address the phone did not have here counts: not the Wi-Fi that did not connect.
    const here = at;
    deviceNetwork().then((n) => (here.seen = codeAddresses(n.addresses)));
  }
  if (state === "H2" || state === "H7") poll = setInterval(lookForAddress, POLL_MS);
}

export async function openPair() {
  api.show("pair");
  $("pair-disclaimer").textContent = DISCLAIMER;
  onReturn = null;
  draw(isApp ? "first" : "browser");
  if (!isApp) $("pair-code").value = localStorage.getItem("pairCode") || "";
  output = await audioOutput();
}

/** What each primary, secondary and second button does. */
async function act(action) {
  switch (action) {
    case "host":
      return host();
    case "join":
      wanted = api.role();
      return draw("J1");
    case "camera":
      if (!(await openCamera())) draw("J2");
      return;
    case "typed":
      $("pair-code").value = localStorage.getItem("pairCode") || "";
      return draw("J2");
    case "join-typed":
      return join($("pair-code").value);
    case "scan":
      return draw(isApp ? "J1" : "browser");
    case "hotspot-offer":
      return draw("H2");
    case "hotspot":
      return hotspotGo();
    case "by-hand":
      await stopHotspot(); // the phone's own hotspot takes the place of the app's
      return draw("H7", { address: false });
    case "allow":
      if (denial === "denied-always") {
        onReturn = hotspotGo;
        if (!(await openSettings("app"))) onReturn = null;
        return;
      }
      return hotspotGo();
    case "settings-location":
      onReturn = hotspotGo;
      await openSettings("location");
      return;
    case "settings-hotspot": {
      onReturn = lookForAddress;
      const opened = await openSettings("hotspot");
      if (opened === "network") noHotspotPage = true;
      return;
    }
    case "how":
      $("pair-how").textContent = byHand(noHotspotPage);
      $("pair-how").hidden = !$("pair-how").hidden;
      return;
    case "settings-wifi":
      onReturn = () => joinCode && reach(joinCode);
      await openSettings("wifi");
      return;
    case "update":
      location.href = isApp ? STORE : "./";
      return;
  }
}

const STORE = "https://play.google.com/store/apps/details?id=app.tangosergeant";

/** "Swap" on the first screen and the code screens: the role setting, there and then. */
function swapRole() {
  api.settings.role = api.role() === "leader" ? "follower" : "leader";
  api.save();
  $("role").value = api.settings.role;
  draw(at.state, at);
}

/** Back from Android's settings or the camera: carry on without another tap. */
function returned() {
  if ($("pair").hidden || !onReturn) return;
  const go = onReturn;
  onReturn = null;
  go();
}

/** H2 and H7: when the phone gets an address, the code shows without being asked. */
async function lookForAddress() {
  if ($("pair").hidden || !code || (at.state !== "H2" && at.state !== "H7")) return;
  if (!at.seen || (at.state === "H7" && at.address)) return;
  const seen = at.seen;
  const addresses = codeAddresses((await deviceNetwork()).addresses).filter((a) => !seen.includes(a));
  if (!addresses.length) return;
  code = { ...code, addresses, ssid: null, password: null };
  // On H7 the address is the phone's own hotspot, whose name the app cannot read.
  draw(at.state === "H7" ? "H7" : "H1", { address: true });
}

async function contentId() {
  if (content) return content;
  const r = await packs.packFetch(`${OUT}figures.json`, { cache: "no-cache" });
  content = r.ok ? sha256Hex(new Uint8Array(await r.arrayBuffer())).slice(0, 16) : "none";
  return content;
}

async function myBuilds() {
  local = await packs.localIndex().catch(() => ({}));
  const builds = api.groups().flatMap((g) => [g.normal, g.half].filter(Boolean));
  return inventory(builds.map((b) => ({ id: b.id, revision: local[b.id]?.revision ?? b.revision ?? null })));
}

/** A new link over the wire already open (`send`); an earlier link is dropped. */
async function newLink(role, listener, send) {
  dropLink();
  self = role;
  shared = newSession();
  partnerBuilds = {};
  lastKey = "";
  link = new PairLink({
    role,
    listener,
    send,
    now: linkNow,
    info: { content: await contentId(), builds: await myBuilds() },
    onEvent,
  });
  ticker = setInterval(() => {
    link?.tick();
    receiver?.tick();
  }, 100);
  return link;
}

function dropLink() {
  clearInterval(ticker);
  clearInterval(exchanger);
  ticker = exchanger = 0;
  link?.close();
  link = null;
  receiver?.stop();
  sender = receiver = null;
}

function closeLink() {
  dropLink();
  wire?.stop();
  wire = null;
}

/** The host (the app only): listen, then the code on shared Wi-Fi or the hotspot offer. */
async function host() {
  $("pair-primary").disabled = true;
  closeLink();
  wanted = null;
  tieMs = await measureTie();
  const key = newKey();
  wire = nativeWire({ onPacket: (p) => link?.receive(p) });
  let port;
  try {
    port = await wire.listen({ port: DEFAULT_PORT, key });
    await newLink("host", true, (p) => wire.send(p));
  } catch (err) {
    console.warn("pair listen:", err);
    draw("H8");
    return;
  }
  const net = await deviceNetwork();
  sdk = net.sdk;
  code = { addresses: codeAddresses(net.addresses), port, key };
  draw(hostStart(code.addresses));
}

/** H3: open the app's hotspot; Android's answer picks the next state. */
async function hotspotGo() {
  draw("H3");
  const asked = performance.now();
  const late = setTimeout(() => at.state === "H3" && draw("H7", { address: false }), HOTSPOT_MS);
  try {
    const h = await startHotspot();
    const end = performance.now() + 3000; // its address comes up
    let addresses = [];
    while (!addresses.length && performance.now() < end) {
      await new Promise((r) => setTimeout(r, 400));
      addresses = codeAddresses((await deviceNetwork()).addresses);
    }
    clearTimeout(late);
    if (at.state !== "H3" && !(at.state === "H7" && !at.address)) return; // moved on meanwhile
    code = { ...code, addresses, ssid: h.ssid, password: h.password };
    draw(addresses.length ? "H4" : "H7", { address: false });
  } catch (err) {
    clearTimeout(late);
    denial = err?.code || "";
    console.warn("hotspot:", err?.code, err?.message, Math.round(performance.now() - asked), "ms");
    if (at.state === "H3" || at.state === "H7") draw(hotspotFailed(err));
  }
}

/** The joiner (or a browser): join the code's hotspot if it names one, then reach the partner. */
async function join(text) {
  let c;
  try {
    c = parsePair(text);
  } catch {
    draw("J7");
    return;
  }
  localStorage.setItem("pairCode", text.trim());
  joinCode = c;
  if (c.ssid && isApp) {
    draw("J3");
    try {
      await Promise.race([
        joinWifi({ ssid: c.ssid, password: c.password }),
        new Promise((_, no) => setTimeout(() => no(new Error("timed out")), JOIN_WIFI_MS)),
      ]);
    } catch (err) {
      console.warn("join Wi-Fi:", err?.code, err?.message);
      onReturn = () => reach(c);
      draw("J5", { ssid: c.ssid, password: c.password });
      return;
    }
  }
  await reach(c);
}

/** J4: dial the code's addresses in turn, measure the clock, go. */
async function reach(c) {
  draw("J4");
  try {
    tieMs = await measureTie();
    const role = isApp ? "joiner" : $("pair-as").value;
    for (const host of c.addresses) {
      closeLink();
      const target = { host, port: c.port, key: c.key };
      if (isApp) {
        wire = nativeWire({ onPacket: (p) => link?.receive(p) });
        await wire.dial(target);
      } else {
        wire = new HttpWire({ ...target, onPacket: (p) => link?.receive(p) });
      }
      await newLink(role, false, (p) => wire.send(p));
      wire.start();
      link.start();
      const up = await waitFor(() => link.state !== "connecting", REACH_MS);
      if (up && link.state === "up") {
        peer = target;
        await exchange(40);
        return;
      }
      if (link?.state === "refused") return; // onEvent drew it
    }
  } catch (err) {
    console.warn("pair reach:", err);
  }
  closeLink();
  draw("J6");
}

const waitFor = (cond, ms) =>
  new Promise((resolve) => {
    const end = performance.now() + ms;
    const check = () => (cond() ? resolve(true) : performance.now() > end ? resolve(false) : setTimeout(check, 50));
    check();
  });

/** The dialer's clock exchange (40 round trips at pairing, 10 each time after). */
async function exchange(count) {
  if (!peer || !link || link.listener) return true;
  const r = await clockExchange({ ...peer, count, gapMs: 20 });
  const stats = exchangeStats(r.samples);
  const why = verdict(stats);
  if (count >= 40 && why) {
    closeLink();
    api.show("pair");
    draw("J6", { detail: linkRefusal(stats) });
    return false;
  }
  if (!why) link?.setClock(stats);
  return true;
}

function onEvent(e) {
  switch (e.type) {
    case "up":
      if (link.listener) startSession();
      else waitFor(() => link?.clock, 8000).then((ok) => ok && startSession());
      break;
    case "refused":
      closeLink();
      api.show("pair");
      draw(e.why === UPDATE_APP ? "J8" : "J6");
      break;
    case "lost":
      linkLost();
      break;
    case "back":
      setNotice("");
      if (!$("pair").hidden && self === "host") openLobby(); // after the host's Reconnect
      if (!$("lobby").hidden) drawLobby();
      break;
    case "closed":
      setNotice("Your partner left the session.");
      if (run) stopHere();
      break;
    case "partner":
      partnerBuilds = e.partner.builds || {};
      drawLobby();
      break;
    case "message":
      take(e.m);
      break;
    case "control":
      control(e.c);
      break;
    case "transfer":
      if (e.packet.type === "get") sender?.onPacket(e.packet);
      else receiver?.onPacket(e.packet);
      break;
  }
}

async function startSession() {
  partnerBuilds = link.partner?.builds || {};
  sender = new Sender({ send: (p) => link?.transfer(p), read: (f) => packs.readPackFile(f.sha256) });
  receiver = new Receiver({
    store: packs.supported() ? packs.partnerStore() : refusingStore(),
    send: (p) => link?.transfer(p),
    tell: (c) => link?.tell(c),
    now: linkNow,
    onEvent: onTransfer,
  });
  clearInterval(exchanger);
  exchanger = setInterval(tenSeconds, EXCHANGE_MS);
  if (self === "host") post("role", { role: api.role() });
  await openLobby();
}

/** A browser without a private file system keeps no drills: every offer fails, said so. */
function refusingStore() {
  return {
    has: () => false,
    put: () => {},
    begin: () => {
      throw new Error("This browser cannot keep drills.");
    },
    commit: () => {},
    abort: () => {},
  };
}

// ---------- the shared session ----------

function post(type, fields = {}) {
  if (!link) return;
  take(link.post(type, fields));
}

function take(m) {
  const before = shared.state;
  shared = receive(shared, m);
  if (shared.state !== before) react(before, shared.state);
}

const group = () => api.groups().find((g) => g.id === shared.state.drill?.drill) || null;

function react(prev, s) {
  // The roles: this phone's calls are its dancer's.
  const mine = s.roles[self];
  if (mine && api.settings.role !== mine) {
    api.settings.role = mine;
    api.save();
    $("role").value = mine;
  }
  const key = `${s.phase}|${s.runs}|${s.at}|${s.what?.figure || ""}|${s.rep}`;
  if (key !== lastKey) {
    const was = lastKey.split("|")[0];
    lastKey = key;
    if (s.phase === "running") {
      runAt(prev, s).catch((err) => {
        setNotice(`The run could not start here: ${err?.message || err}`);
        console.warn("paired run:", err);
      });
    }
    else if (s.phase === "paused") pausedHere(s);
    else if (s.phase === "rating" && was !== "rating") stopHere();
    else if (s.phase === "setup" && was === "rating") backToLobby();
  }
  const why = forPhone(s, self, sharedNow()).notice;
  setNotice(why || kept);
  if (!$("drill").hidden && why) note(why);
  if (!$("lobby").hidden) drawLobby();
  if (!$("rate").hidden) $("rate-wait").textContent = why;
  $("rate-wait").hidden = $("rate").hidden || !why;
}

let kept = ""; // a notice of this phone's own (a transfer), shown when the pair has none

function setNotice(text) {
  notice = text;
  $("lobby-notice").textContent = text;
}

/**
 * A paired run's keys, two at a time as on a run alone: running, Pocket lock and Pause (the
 * headset's press does the same); paused, Resume and Stop. Null: a run alone (Pocket lock, Stop).
 */
function keys(state) {
  const paired = state !== null;
  $("pause").hidden = !paired;
  $("pause").textContent = state === "paused" ? "Resume" : "Pause";
  $("lock").hidden = state === "paused";
  $("stop").hidden = state === "running";
}

function note(text) {
  $("pair-note").textContent = text;
  $("pair-note").hidden = !text;
}

// ---------- the lobby ----------

async function openLobby() {
  api.show("lobby");
  keepScreenOn(false);
  output = await audioOutput();
  local = await packs.localIndex().catch(() => ({}));
  drawLobby();
}

function drawLobby() {
  if (!link) return;
  const s = shared.state;
  $("lobby-link").textContent =
    link.state === "up"
      ? `Paired${link.clock ? ` · clocks within ${(link.clock.agree ?? 0).toFixed(1)} ms` : ""}${self === "host" ? " · you host" : ""}`
      : link.state === "lost"
        ? "Link lost: waiting for your partner's phone…"
        : link.why || link.state;
  // C1: the same words on both phones, each from its own side.
  $("lobby-roles").textContent = s.roles[self]
    ? pairGuide({ state: "C1", role: s.roles[self], wanted: self === "joiner" ? wanted : null }).say
    : "Roles: waiting…";
  $("lobby-swap").disabled = s.phase !== "setup" || !s.roles.host;
  drawDrills();
  drawCalls();
  drawSound();
  const g = group();
  const row = g ? drillRows([g], partnerBuilds, local, { host: self === "host" })[0] : null;
  const ready = s.ready[self];
  $("lobby-ready").textContent = ready ? "Ready · waiting for your partner" : "Ready";
  $("lobby-ready").disabled = !g || !row?.both || ready || s.phase !== "setup";
  const both = s.ready.host && s.ready.joiner && !s.learning.host && !s.learning.joiner;
  $("lobby-start").hidden = !both || s.phase !== "setup";
  $("lobby-notice").textContent = notice;
  const c = lobbyGuide();
  $("lobby-act").hidden = !c;
  if (c) {
    $("lobby-notice").textContent = c.say;
    $("lobby-act").textContent = c.primary.label;
    $("lobby-act").dataset.action = c.primary.action;
  }
}

let sendFailed = false; // the drill could not be sent (C4) until another is picked
let bothOnly = false; // the drill list shows only the drills both phones have

/** The lobby's guided states: C5 link lost, C3 receiving, C4 cannot be sent; else null. */
function lobbyGuide() {
  if (link?.state === "lost") return pairGuide({ state: "C5" });
  const job = receiver?.job;
  if (job) {
    const progress = job.total ? `${packs.mb(job.done)} of ${packs.mb(job.total)}` : "";
    return pairGuide({ state: "C3", drill: job.title, progress });
  }
  if (sendFailed) return pairGuide({ state: "C4" });
  return null;
}

async function lobbyAct(action) {
  if (action === "reconnect") return reconnect();
  if (action === "cancel") {
    receiver?.fail("Cancelled on your partner's phone.");
  } else if (action === "both") {
    bothOnly = true;
    sendFailed = false;
  }
  drawLobby();
}

/**
 * C5 "Reconnect": the joiner dials the same code again on the same link (and its hotspot, if the
 * code names one); the host shows its code again, and goes back to the lobby when the link is.
 */
async function reconnect() {
  if (self === "joiner" && peer && wire) {
    if (isApp && joinCode?.ssid) await joinWifi({ ssid: joinCode.ssid, password: joinCode.password }).catch(() => {});
    try {
      if (isApp) await wire.dial(peer);
    } catch (err) {
      console.warn("pair redial:", err);
    }
    link?.start();
  } else if (self === "host" && code) {
    api.show("pair");
    draw(code.ssid ? "H4" : code.addresses.length ? "H1" : "H7", { address: Boolean(code.addresses.length) });
  }
}

function drawDrills() {
  const s = shared.state;
  const box = $("lobby-drills");
  box.replaceChildren();
  const rows = drillRows(api.groups(), partnerBuilds, local, { host: self === "host" }).filter((r) => !bothOnly || r.both);
  const fd = api.figureData();
  for (const r of rows) {
    const g = r.group;
    const name = fd.sequences?.[g.sequence]?.name || g.sequence;
    const chosen = s.drill?.drill === g.id;
    const row = api.el("div", "", { class: `pair-row${chosen ? " chosen" : ""}${r.both ? "" : " lacking"}` });
    const pick = api.el("button", `${name} · ${g.title || g.track}`, { class: "pick" });
    pick.disabled = self !== "host" || !r.both || s.phase !== "setup";
    pick.addEventListener("click", () => chooseDrill(g));
    row.append(pick);
    const from = [g.normal, g.half].some((b) => b && local[b.id]?.from === "partner");
    if (from) row.append(api.el("span", FROM_PARTNER, { class: "hint from" }));
    if (!r.both) row.append(api.el("span", r.why, { class: "hint" }));
    if (r.send) {
      const b = api.el("button", sendLabel(r.size), { class: "small" });
      b.addEventListener("click", () => send(r));
      row.append(b);
    }
    box.append(row);
  }
  if (!rows.length) box.append(api.el("p", "No drills on this phone yet.", { class: "hint" }));
}

function stageOf(g) {
  if (!g) return "normal";
  const figures = api.figureData().sequences?.[g.sequence]?.figures || [];
  const b = chooseBuild(g, api.settings.speed || "auto", api.progress.stage(g.sequence, figures));
  return b?.half_time ? "half" : "normal";
}

function chooseDrill(g) {
  sendFailed = bothOnly = false;
  post("drill", { drill: g.id, track: g.track, reps: null });
  post("speed", { stage: stageOf(g) });
}

function drawCalls() {
  const g = group();
  const names = g ? [...new Set([...(g.normal?.personas || []), ...(g.half?.personas || [])])] : [];
  const sel = $("lobby-persona");
  const keep = api.settings.persona;
  sel.replaceChildren(...names.map((p) => api.option(p, p[0].toUpperCase() + p.slice(1))));
  if (names.includes(keep)) sel.value = keep;
  sel.closest("label").hidden = !names.length; // a voice is the drill's
  $("lobby-level").value = api.settings.level || "mine";
  $("lobby-calls").value = api.settings.calls || "auto";
  const s = shared.state;
  const words = { normal: "normal speed", half: "half time" };
  const partner = s.stages[self === "host" ? "joiner" : "host"];
  const pair = s.stages.host === "half" || s.stages.joiner === "half" ? "half" : "normal";
  $("lobby-speed").textContent = g
    ? `Speed: ${words[pair]}${pair === "half" && s.stages[self] !== "half" ? ` (your partner needs ${words[partner]})` : ""}. Each of you hears your own calls.`
    : "";
}

function drawSound() {
  const { kept: k } = soundOf();
  $("lobby-tap").textContent = k
    ? `Sound goes to ${output?.name}: your delay ${Math.round(k.mine)} ms.`
    : `Sound goes to ${output?.name || "this phone"}. Tap along on it once before you dance.`;
  $("lobby-tap-go").textContent = k ? "Tap along again" : "Tap along";
  $("lobby-fine-box").hidden = self !== "joiner" || !k;
  const fine = Number(k?.fineTune || 0);
  $("lobby-fine").value = String(fine);
  $("lobby-fine-out").textContent = `${fine > 0 ? "+" : ""}${fine} ms`;
}

function setFine(v) {
  const k = soundOf().kept;
  if (!k) return;
  const fine = Math.max(-FINE_MS, Math.min(FINE_MS, Number(v)));
  taps.set(output.id, { ...k, fineTune: fine, at: k.at });
  $("lobby-fine-out").textContent = `${fine > 0 ? "+" : ""}${fine} ms`;
}

/** Fine tune: both phones click 8 times on the shared clock, the host low, the joiner high. */
function askClicks() {
  const at = Math.round(sharedNow() + 1500);
  link?.tell({ kind: "clicks", at });
  playClicks(at);
}

async function playClicks(at) {
  const ctx = api.engine.context();
  await ctx.resume();
  const samples = clickSamples(ctx.sampleRate, self === "host" ? CLICK.hz : CLICK.partnerHz);
  const buf = ctx.createBuffer(1, samples.length, ctx.sampleRate);
  buf.copyToChannel(samples, 0);
  const t0 = contextTime(at);
  for (let i = 0; i < 8; i++) {
    const s = ctx.createBufferSource();
    s.buffer = buf;
    s.connect(ctx.destination);
    s.start(Math.max(ctx.currentTime + 0.02, t0 + (i * INTERVAL_MS) / 1000));
  }
}

// ---------- sending a drill (the host) and receiving it (the joiner) ----------

async function send(row) {
  if (!sentNotice) {
    $("lobby-send-text").textContent = SEND_NOTICE;
    $("lobby-send-ask").hidden = false;
    const ok = await new Promise((resolve) => {
      $("lobby-send-yes").onclick = () => resolve(true);
      $("lobby-send-no").onclick = () => resolve(false);
    });
    $("lobby-send-ask").hidden = true;
    if (!ok) return;
    sentNotice = true;
  }
  const entries = await packs.packEntries(row.lacks.map((b) => b.id));
  const name = api.figureData().sequences?.[row.group.sequence]?.name || row.group.sequence;
  const t = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`;
  link.tell(sender.offer(t, entries, name));
  kept = `Sending ${name}…`;
  setNotice(kept);
}

function onTransfer(e) {
  if (e.type === "progress") kept = `Receiving ${e.title}: ${packs.mb(e.done)} of ${packs.mb(e.total)}`;
  else if (e.type === "refused") kept = "A file arrived damaged: asking for it again…";
  else if (e.type === "failed") {
    kept = e.why;
    sendFailed = true;
  }
  else if (e.type === "done") {
    kept = `${e.title} arrived: ${FROM_PARTNER.toLowerCase()}.`;
    arrived();
  }
  setNotice(kept);
  if (!$("lobby").hidden) drawLobby();
}

async function arrived() {
  await api.reloadLibrary();
  local = await packs.localIndex().catch(() => ({}));
  link?.setBuilds(await myBuilds());
  drawLobby();
}

function control(c) {
  if (c.kind === "offer") receiver?.onOffer(c);
  else if (c.kind === "done") {
    kept = c.ok ? "Your partner has the drill now." : `The drill did not arrive: ${c.why || "try again"}`;
    sendFailed = !c.ok;
    setNotice(kept);
    if (!$("lobby").hidden) drawLobby();
  } else if (c.kind === "clicks" && Number.isFinite(c.at)) playClicks(c.at);
  else if (c.kind === "drift" && run) {
    run.partnerMoved = c.moved;
    checkDrift();
  }
}

// ---------- ready, Learn cards and the run ----------

/** A handle app.js calls back on: the shared controls of a paired run. */
function handle() {
  return {
    ending: false,
    toggle: () => (shared.state.phase === "running" ? post("pause", { rep: repNow() }) : shared.state.phase === "paused" && resume()),
    what: (figure, rep, seconds) => post("what", { figure, rep, at: Math.round(sharedNow() + Math.max(RESUME_LEAD_MS, seconds * 1000 + 2000)) }),
    stop: () => post("stop"),
    ended: () => post("stop"),
    learned: () => {
      post("learning", { learning: false });
      loadAndReady();
    },
    rated: () => {
      post("rated");
      if (shared.state.phase === "rating") {
        api.show("rate");
        $("rate-choices").hidden = true;
        $("lost").hidden = true;
        $("rate-wait").textContent = forPhone(shared.state, self).notice;
        $("rate-wait").hidden = false;
      }
    },
  };
}

function repNow() {
  const t = api.engine.songTime(Number(api.settings.calibration || 0));
  const s = api.session();
  return t === null || !s ? 0 : (screenAt(s.timeline, t).rep ?? 0);
}

function resume() {
  post("resume", { at: Math.round(sharedNow() + RESUME_LEAD_MS) });
}

async function ready() {
  const g = group();
  if (!g) return;
  if (!soundOf().kept) {
    setNotice("Tap along first, with the earphones you dance with.");
    return;
  }
  Object.assign(api.settings, {
    persona: $("lobby-persona").value || api.settings.persona,
    level: $("lobby-level").value,
    calls: $("lobby-calls").value,
  });
  api.save();
  $("lobby-ready").disabled = true;
  try {
    api.engine.context(); // inside the tap, so the sound may start
    const first = g.normal || g.half;
    const s = api.makeSession(g, first, await api.fetchJSON(first.timeline), { pair: handle() });
    api.setSession(s);
    post("speed", { stage: stageOf(g) });
    if (s.learn.length) {
      post("learning", { learning: true });
      api.nextLearnCard(); // the cards, then handle().learned()
      return;
    }
    await loadAndReady();
  } catch (err) {
    setNotice(`Could not get ready: ${err.message}`);
    drawLobby();
  }
}

/** Decode both speeds' audio before saying ready, so the start costs nothing. */
async function loadAndReady() {
  const s = api.session();
  if (!s) return;
  if ($("lobby").hidden) await openLobby();
  setNotice("Loading…");
  for (const b of [s.group.normal, s.group.half].filter(Boolean)) {
    const timeline = b === s.build ? s.timeline : await api.fetchJSON(b.timeline);
    const persona = timeline.personas.includes(api.settings.persona) ? api.settings.persona : timeline.personas[0];
    const layer = api.layerFor(s.group.sequence, s.figures, Boolean(b.half_time));
    await api.engine.load(b, timeline, persona, s.levels(), OUT, () => {}, api.role(), layer);
  }
  setNotice(kept);
  post("ready", { ready: true });
}

function start() {
  post("start", { at: Math.round(sharedNow() + START_LEAD_MS) });
}

/** The run starts or restarts at the shared instant `s.at`. */
async function runAt(prev, s) {
  const session = api.session();
  const g = group();
  if (!session || !g) return;
  const half = s.speed === "half";
  const build = (half ? g.half : g.normal) || g.normal || g.half;
  const timeline = build === session.build ? session.timeline : await api.fetchJSON(build.timeline);
  const restart = prev.phase !== "setup";
  const from = restart ? repStart(timeline, s.rep) : null;
  if (s.what && s.what.by !== self) {
    // The partner asked WHAT?: this phone stops and waits for the restart.
    api.stopPlayback();
    api.show("drill");
    api.setCommand("WAIT", "rest");
    note(PARTNER_ASKED_WORDS);
    sayNow(PARTNER_ASKED_WORDS);
  } else if (s.what && s.what.by === self) {
    session.pending = session.pending || { figure: s.what.figure, start: { rep: s.rep }, presses: 1 };
    api.explainWhat(); // its card, spoken here; the restart below takes over
  } else if (restart) {
    note("");
    await sayNow("From the top.");
  }
  run = { group: g, timeline, at: s.at, rep: s.rep, anchor: null, partnerMoved: null, said: {} };
  session.timeline = timeline;
  session.build = build;
  if (!restart) api.claimRun(api.figureData().sequences?.[g.sequence]?.name || g.sequence);
  // The audio is decoded already (ready): play() waits for nothing, then schedules at `at`.
  await waitUntil(s.at - 900);
  if (shared.state.at !== s.at || shared.state.phase !== "running") return; // moved on meanwhile
  session.pending = null;
  await api.play(build, from, { outline: false, when: () => contextTime(s.at) });
  keys("running");
  note(api.engine.late > 0.05 ? `Joined ${api.engine.late.toFixed(1)} s late.` : "");
}

const waitUntil = (sharedMs) =>
  new Promise((resolve) => setTimeout(resolve, Math.max(0, sharedMs - sharedNow())));

async function sayNow(text) {
  const url = api.clipUrl("announce", text);
  if (url) await api.engine.playClips([url], 0);
}

async function pausedHere() {
  api.stopPlayback();
  api.setCommand("PAUSED", "rest");
  keys("paused");
  await sayNow("Paused.");
}

/** The run ends on this phone: rate it (or it was counted at WHAT?). */
function stopHere() {
  const s = api.session();
  keys(null);
  note("");
  run = null;
  if (!s) return;
  s.pair.ending = true;
  api.finishRun();
}

function backToLobby() {
  api.setSession(null);
  run = null;
  openLobby();
}

// ---------- what goes wrong in a run ----------

/** Say `text` in the next rest of the run (never inside a figure); on screen at once. */
function inNextRest(text, kind) {
  if (!run || run.said[kind]) return;
  run.said[kind] = true;
  note(text);
  setTimeout(() => $("pair-note").textContent === text && note(""), 8000);
  const t = api.engine.songTime(0);
  const at = t === null ? null : nextRest(run.timeline, t);
  const url = api.clipUrl("announce", text);
  if (at !== null && url) api.engine.clipAt(url, at);
}

function linkLost() {
  if (run && api.engine.playing) inNextRest(LINK_LOST, "lost");
  else setNotice("Link lost: waiting for your partner's phone…");
  drawLobby();
}

/** Every 10 s: the clock exchange (the dialer), and in a run how far this phone has moved. */
async function tenSeconds() {
  if (!link || link.state !== "up") return;
  if (!link.listener) await exchange(10);
  if (isApp) tieMs = await measureTie();
  if (!run?.anchor || !api.engine.playing) return;
  const ctx = api.engine.context();
  const mine = moved(run.anchor, { pageOffset: pageOffset(ctx), offset: link.offset, tie: tieMs });
  run.myMoved = mine;
  link.tell({ kind: "drift", moved: mine });
  checkDrift();
}

function checkDrift() {
  if (!run || run.myMoved === undefined || run.partnerMoved === null) return;
  if (driftVerdict(run.myMoved, run.partnerMoved) === "out") inNextRest(OUT_OF_STEP, "out");
}

// ---------- wiring ----------

/** Called once by app.js with what the paired run plays through. */
export function initPair(appApi) {
  api = appApi;
  $("sync-pair").addEventListener("click", () => openPair());
  for (const id of ["pair-primary", "pair-other", "pair-secondary"]) {
    $(id).addEventListener("click", (ev) => act(ev.currentTarget.dataset.action));
  }
  $("pair-swap").addEventListener("click", () => swapRole());
  $("lobby-act").addEventListener("click", (ev) => lobbyAct(ev.currentTarget.dataset.action));
  onResume(() => returned());
  $("pair-back").addEventListener("click", () => leave());
  $("lobby-swap").addEventListener("click", () => {
    wanted = null; // C1's "for now" is said once
    post("swap");
  });
  $("lobby-ready").addEventListener("click", () => ready());
  $("lobby-start").addEventListener("click", () => start());
  $("lobby-leave").addEventListener("click", () => leave());
  $("lobby-tap-go").addEventListener("click", async () => {
    const { openSync } = await import("./syncui.js?v=5b19aa4f358c");
    await openSync("tap");
    tapReturn = true;
  });
  $("lobby-fine").addEventListener("input", (ev) => setFine(ev.target.value));
  $("lobby-clicks").addEventListener("click", () => askClicks());
  $("lobby-persona").addEventListener("change", (ev) => {
    api.settings.persona = ev.target.value;
    api.save();
  });
  for (const [id, key] of [
    ["lobby-level", "level"],
    ["lobby-calls", "calls"],
  ]) {
    $(id).addEventListener("change", (ev) => {
      api.settings[key] = ev.target.value;
      api.save();
      $(key).value = ev.target.value;
      if (group()) post("speed", { stage: stageOf(group()) });
      drawLobby();
    });
  }
  $("pause").addEventListener("click", () => api.session()?.pair?.toggle());
  $("tap-back").addEventListener("click", () => {
    if (tapReturn && link) {
      tapReturn = false;
      setTimeout(() => openLobby(), 0); // after syncui's own Back
    }
  });
  onOutputChange((out) => {
    output = out;
    if (run) note(`The sound moved to ${out.name}. Tap along on it, then resume.`);
    if (!$("lobby").hidden) drawLobby();
  });
  onPairLink((url) => {
    openPair();
    wanted = api.role();
    $("pair-code").value = url;
    join(url);
  });
}

let tapReturn = false;

/** Where the pair stands, for a diagnosis (the walk under `tango serve`, a bug report). */
export function pairState() {
  const s = shared.state;
  return { self, link: link?.state ?? null, phase: s.phase, runs: s.runs, at: s.at, now: Math.round(sharedNow()), ready: s.ready, learning: s.learning, drill: s.drill?.drill ?? null, run: Boolean(run), session: Boolean(api?.session()), playing: Boolean(api?.engine.playing), log: shared.log.length };
}

function leave() {
  clearInterval(poll);
  poll = 0;
  onReturn = null;
  sendFailed = bothOnly = false;
  keys(null);
  note("");
  closeLink();
  stopHotspot();
  run = null;
  self = null;
  api.setSession(null);
  api.show("setup");
}

/** The back button on these screens: true when handled. */
export function pairBack() {
  if (!$("pair").hidden) {
    leave();
    return true;
  }
  if (!$("lobby").hidden) {
    leave();
    return true;
  }
  if (!$("tap").hidden && tapReturn && link) {
    $("tap-back").click(); // stops the clicks, then back to the lobby
    return true;
  }
  return false;
}
