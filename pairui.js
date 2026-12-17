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

import { exchangeStats, tie as tieOf, verdict } from "./clocks.js?v=7c32153677e9";
import { Engine } from "./engine.js?v=7c32153677e9";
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
  startHotspot,
  stopHotspot,
} from "./native.js?v=7c32153677e9";
import * as packs from "./packs.js?v=7c32153677e9";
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
} from "./pairclock.js?v=7c32153677e9";
import { DEFAULT_PORT, codeAddresses, newKey, pairLink, parsePair, textLines } from "./paircode.js?v=7c32153677e9";
import { FROM_PARTNER, SEND_NOTICE, drillRows, inventory, sendLabel } from "./pairdrills.js?v=7c32153677e9";
import { PairLink } from "./pairlink.js?v=7c32153677e9";
import { forPhone, newSession, receive } from "./pairsession.js?v=7c32153677e9";
import { HttpWire } from "./pairwire.js?v=7c32153677e9";
import { qrSvg } from "./qr.js?v=7c32153677e9";
import { chooseBuild, repStart } from "./session.js?v=7c32153677e9";
import { screenAt } from "./plan.js?v=7c32153677e9";
import { CLICK, INTERVAL_MS, TapStore, clickSamples, median } from "./tapalong.js?v=7c32153677e9";
import { DISCLAIMER, HOTSPOT_BEFORE, HOTSPOT_BY_HAND, HOTSPOT_LOCATION_OFF, HOTSPOT_REFUSED, linkRefusal } from "./syncwords.js?v=7c32153677e9";
import { Receiver, Sender, sha256Hex } from "./transfer.js?v=7c32153677e9";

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

function setStatus(text) {
  $("pair-status").textContent = text;
}

export async function openPair() {
  api.show("pair");
  $("pair-disclaimer").textContent = DISCLAIMER;
  $("pair-choose").hidden = false;
  $("pair-show").hidden = $("pair-enter").hidden = true;
  $("pair-host").hidden = !isApp;
  $("pair-host-note").hidden = !isApp;
  $("pair-join").textContent = isApp ? "Join your partner" : "Pair with the computer";
  setStatus("");
  output = await audioOutput();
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

/** The host (the app only): listen, and show the code. */
async function host() {
  tieMs = await measureTie();
  const key = newKey();
  wire = nativeWire({ onPacket: (p) => link?.receive(p) });
  try {
    const port = await wire.listen({ port: DEFAULT_PORT, key });
    await newLink("host", true, (p) => wire.send(p));
    code = { addresses: codeAddresses((await deviceNetwork()).addresses), port, key };
  } catch (err) {
    setStatus(`The phone could not listen: ${err?.message || err}`);
    return;
  }
  showCode();
}

function showCode() {
  $("pair-choose").hidden = true;
  $("pair-show").hidden = false;
  if (!code.addresses.length) {
    $("pair-qr").replaceChildren();
    $("pair-lines").textContent = "";
    setStatus("This phone is on no Wi-Fi. Join one both phones can reach, or open a hotspot.");
    return;
  }
  $("pair-qr").innerHTML = qrSvg(pairLink(code), { scale: 6 });
  $("pair-lines").textContent = textLines(code).join("\n");
  setStatus("Waiting for your partner…");
}

async function hotspotAsk() {
  const net = await deviceNetwork();
  $("pair-hotspot-text").textContent = net.sdk && net.sdk >= 33 ? HOTSPOT_BEFORE.nearby : HOTSPOT_BEFORE.location;
  $("pair-hotspot-text").hidden = $("pair-hotspot-ask").hidden = false;
}

async function hotspotGo() {
  $("pair-hotspot-ask").hidden = true;
  setStatus("Opening a hotspot…");
  try {
    const h = await startHotspot();
    await new Promise((r) => setTimeout(r, 800)); // its address comes up
    code = { ...code, addresses: codeAddresses((await deviceNetwork()).addresses), ssid: h.ssid, password: h.password };
    $("pair-hotspot-text").textContent = `Hotspot ${h.ssid}, password ${h.password}. Your partner's phone joins it from the code.`;
    showCode();
  } catch (err) {
    const why = err?.code === "location-off" ? HOTSPOT_LOCATION_OFF : err?.code === "denied" ? HOTSPOT_REFUSED : `${err?.message || err}`;
    $("pair-hotspot-text").textContent = [why, "By hand:", ...HOTSPOT_BY_HAND.map((s, i) => `${i + 1}. ${s}`)].join(" ");
    setStatus("");
  }
}

function enterCode() {
  $("pair-choose").hidden = true;
  $("pair-enter").hidden = false;
  $("pair-as-box").hidden = isApp;
  $("pair-enter-how").textContent = isApp
    ? "Scan your partner's code with this phone's camera app: it opens here. Or type the line under the code."
    : "In a browser the app pairs only with your computer. Run tango sync pair there and type the line it shows.";
  $("pair-code").value = localStorage.getItem("pairCode") || "";
}

/** The joiner (or a browser): dial the code's addresses in turn, measure the clock, go. */
async function join(text = $("pair-code").value) {
  let c;
  try {
    c = parsePair(text);
  } catch (err) {
    setStatus(err.message);
    return;
  }
  localStorage.setItem("pairCode", text.trim());
  $("pair-connect").disabled = true;
  try {
    if (c.ssid && isApp) {
      setStatus(`Joining the Wi-Fi ${c.ssid}…`);
      await joinWifi({ ssid: c.ssid, password: c.password }).catch((err) => {
        throw new Error(`The phone did not join ${c.ssid} (${err?.message || err}). Join it in Android's Wi-Fi settings, password ${c.password}, then Join again.`);
      });
    }
    tieMs = await measureTie();
    const role = isApp ? "joiner" : $("pair-as").value;
    for (const host of c.addresses) {
      setStatus(`Reaching ${host}…`);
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
      const up = await waitFor(() => link.state !== "connecting", 4000);
      if (up && link.state === "up") {
        peer = target;
        await exchange(40);
        return;
      }
      if (link?.state === "refused") return;
    }
    setStatus("Your partner's phone did not answer. Both phones on the same Wi-Fi? Try the code again.");
    closeLink();
  } catch (err) {
    setStatus(err.message);
  } finally {
    $("pair-connect").disabled = false;
  }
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
    setStatus(linkRefusal(stats));
    closeLink();
    api.show("pair");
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
      setStatus(e.why);
      api.show("pair");
      closeLink();
      break;
    case "lost":
      linkLost();
      break;
    case "back":
      setNotice("");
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
  const partner = s.roles[self] ? (s.roles[self] === "leader" ? "follows" : "leads") : "";
  $("lobby-link").textContent =
    link.state === "up"
      ? `Paired${link.clock ? ` · clocks within ${(link.clock.agree ?? 0).toFixed(1)} ms` : ""}${self === "host" ? " · you host" : ""}`
      : link.state === "lost"
        ? "Link lost: waiting for your partner's phone…"
        : link.why || link.state;
  $("lobby-roles").textContent = s.roles[self] ? `You ${s.roles[self] === "leader" ? "lead" : "follow"}, your partner ${partner}.` : "Roles: waiting…";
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
}

function drawDrills() {
  const s = shared.state;
  const box = $("lobby-drills");
  box.replaceChildren();
  const rows = drillRows(api.groups(), partnerBuilds, local, { host: self === "host" });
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
  else if (e.type === "failed") kept = e.why;
  else if (e.type === "done") {
    kept = `${e.title} arrived: ${FROM_PARTNER.toLowerCase()}.`;
    arrived();
  }
  setNotice(kept);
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
    setNotice(kept);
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
  $("pair-host").addEventListener("click", () => host());
  $("pair-join").addEventListener("click", () => enterCode());
  $("pair-connect").addEventListener("click", () => join());
  $("pair-hotspot").addEventListener("click", () => hotspotAsk());
  $("pair-hotspot-go").addEventListener("click", () => hotspotGo());
  $("pair-hotspot-cancel").addEventListener("click", () => ($("pair-hotspot-ask").hidden = $("pair-hotspot-text").hidden = true));
  $("pair-back").addEventListener("click", () => leave());
  $("lobby-swap").addEventListener("click", () => post("swap"));
  $("lobby-ready").addEventListener("click", () => ready());
  $("lobby-start").addEventListener("click", () => start());
  $("lobby-leave").addEventListener("click", () => leave());
  $("lobby-tap-go").addEventListener("click", async () => {
    const { openSync } = await import("./syncui.js?v=7c32153677e9");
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
    enterCode();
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
