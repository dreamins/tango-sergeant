// Tango Sergeant app shell: pick a drill, play it with Web Audio, show the step on the count;
// levels per figure, first-run quiz, WHAT?, figures and explanations (SPEC sections 7 and 10).

import { Engine } from "./engine.js?v=5b19aa4f358c";
import { commandSize } from "./layout.js?v=5b19aa4f358c";
import { decodeAnim, drillU, loopU, StaleApp, stepStops } from "./motion.js?v=5b19aa4f358c";
import { appVersion, endRun, exportFile, isApp, keepScreenOn, lastExit, onBack, startRun } from "./native.js?v=5b19aa4f358c";
import * as packs from "./packs.js?v=5b19aa4f358c";
import { FROM_PARTNER } from "./pairdrills.js?v=5b19aa4f358c";
import { screenAt } from "./plan.js?v=5b19aa4f358c";
import { chipOf, headline, noteLine, sequenceChips, stepAt, stepRows, chipLabel } from "./sequence.js?v=5b19aa4f358c";
import { LEVELS, Progress, QUIZ_ANSWERS, RATINGS } from "./progress.js?v=5b19aa4f358c";
import { initPair, pairBack } from "./pairui.js?v=5b19aa4f358c";
import { initSync, syncBack } from "./syncui.js?v=5b19aa4f358c";
import {
  chooseBuild,
  drillFigures,
  figureAt,
  groupBuilds,
  isWeak,
  levelsFor,
  pauseAt,
  repStart,
} from "./session.js?v=5b19aa4f358c";

const OUT = "out/";
const $ = (id) => document.getElementById(id);
const engine = new Engine();
const progress = new Progress();
const settings = loadSettings();
let groups = [];
let figureData = { figures: {}, sequences: {} };
let frame = 0;

// The drill being played: its group, build, timeline, levels and a pending WHAT?.
let session = null;

function loadSettings() {
  try {
    return JSON.parse(localStorage.getItem("settings") || "{}");
  } catch {
    return {};
  }
}

function save() {
  localStorage.setItem("settings", JSON.stringify(settings));
}

function el(tag, text = "", attrs = {}) {
  const e = document.createElement(tag);
  if (text) e.textContent = text;
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
  return e;
}

function option(value, label) {
  const o = el("option", label);
  o.value = value;
  return o;
}

function status(text) {
  $("status").textContent = text;
}

function show(screen) {
  for (const s of document.querySelectorAll(".screen")) s.hidden = s.id !== screen;
  if (screen !== "drill" && !(screen === "explain" && explainMode !== "card")) keepScreenOn(false);
  if (screen !== "explain") {
    $("explain-video")?.pause(); // never plays behind another screen
    cancelAnimationFrame(cardLoop);
  }
  if (screen !== "sequence") cancelAnimationFrame(seqLoop);
  window.scrollTo(0, 0);
}

const role = () => settings.role || "leader"; // settings saved before roles existed
const figureName = (id) => figureData.figures[id]?.name || id;

async function fetchJSON(path) {
  const r = await packs.packFetch(`${OUT}${path}`, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${r.status} for ${path}`);
  return r.json();
}

// ---------- setup ----------

let preview = false; // the public site: figures and sequences, no music and no drills
let sitePreview = false; // served as the public site (no videos), drills downloaded or not

let refusedBuilds = []; // downloaded drills made for another version of the app (SPEC 11)

/** The drills on offer; `refresh`: again after a drill arrived (no link opened, no quiz). */
async function loadLibrary({ refresh = false } = {}) {
  let library;
  try {
    library = await fetchJSON("library.json");
  } catch {
    status("No drills found. Build one with `tango build`, then reload.");
    return;
  }
  try {
    figureData = await fetchJSON("figures.json");
  } catch {
    status("No figures.json: run `tango export`. Levels and explanations are unavailable.");
  }
  // The drills downloaded onto this device join those the server offers (SPEC 11, packs); a
  // drill made from a sequence this app does not have, or has changed, is not offered.
  const here = new Set(library.builds.map((b) => b.id));
  const local = (await packs.localBuilds().catch(() => [])).filter((b) => !here.has(b.id));
  refusedBuilds = local.filter((b) => packs.mismatch(b, figureData.sequences));
  const playable = local.filter((b) => !packs.mismatch(b, figureData.sequences));
  sitePreview = Boolean(library.preview);
  preview = sitePreview && !playable.length;
  groups = groupBuilds([...library.builds, ...playable]);
  if (refusedBuilds.length) {
    status(`${refusedBuilds.length} downloaded drill(s) were made for a different version of the app. Rebuild the pack.`);
  }
  $("build").replaceChildren(
    ...groups.map((g) => {
      const speeds = [g.normal && "normal", g.half && "half time"].filter(Boolean).join(" + ");
      const name = figureData.sequences?.[g.sequence]?.name || g.sequence;
      return option(g.id, `${name} · ${g.title || g.track} · ${g.tempo.toFixed(0)}/min · ${speeds}`);
    }),
  );
  if (preview) showPreview();
  else if (!groups.length) status("No drills built yet: run `tango build`, then reload.");
  if (groups.some((g) => g.id === settings.group)) $("build").value = settings.group;
  fillPersonas();
  if (refresh) return;
  if (openLink()) return;
  if (!preview && !progress.data.quizDone && Object.keys(figureData.figures).length) startQuiz();
}

/** The public preview (SPEC 11, "The public preview"): no drill controls, the figures. */
function showPreview() {
  for (const id of ["build", "persona", "level", "speed", "calls"]) $(id).closest("label").hidden = true;
  $("start").hidden = true;
  $("plan").hidden = true;
  // What only a drill uses (screen timing against the music, the step tick, the quiz) has nothing
  // to do here.
  for (const id of ["calib", "tick", "pan", "show-couple"]) $(id).closest("label").hidden = true;
  $("calib").closest("label").nextElementSibling.hidden = true; // its hint
  $("redo-quiz").hidden = true;
  // Two phones in sync needs the app and a drill: not on the public preview's first screen.
  $("open-sync").hidden = true;
  $("sync-readout").hidden = true;
  const tile = (title, sub) => {
    const b = el("button");
    b.append(el("span", title, { class: "tile-title" }), el("span", sub, { class: "tile-sub" }));
    return b;
  };
  const sequences = tile("Sequences", "Whole sequences in 3D, step by step");
  sequences.id = "open-sequences";
  sequences.addEventListener("click", () => showFigures("sequences"));
  const figures = $("open-figures");
  figures.replaceChildren(...tile("Figures", "Every figure, its steps and how it is led").childNodes);
  const tiles = el("div", "", { class: "tiles" });
  tiles.append(sequences, figures);
  const box = el("section", "", { id: "preview-intro" });
  box.append(
    el("p", "Every figure and sequence, in 3D, step by step. Tap a sequence to watch it; tap any step to stop there."),
    el("p", "Most of the footwork here has not been checked by a teacher yet. Each figure says whether it has."),
  );
  // Nothing to download: every figure and its motion came with the page or the app.
  const ready = el(
    "p",
    "All figures and sequences are already here; nothing to download. Drills with music and a voice " +
      "come as drill packs from your own computer (Drill packs, below).",
    { class: "ready" },
  );
  if (!packs.supported()) ready.textContent = "All figures and sequences are already here; nothing to download.";
  const licences = el("a", "Licences", { href: "assets/LICENSES.md" });
  $("status").before(el("p", "", { class: "hint" }));
  $("status").previousElementSibling.append(licences);
  $("packs").querySelector("summary").textContent = "Drill packs · music from your computer";
  // The two ways in first, under what this is; the role and system after them.
  $("setup").querySelector("h1").after(box, tiles, ready);
}

/**
 * Decode a motion file; files newer than this page's code (re-baked while it was open) reload
 * the page once, so it never draws them with the old code.
 */
function decodeOrReload(doc) {
  try {
    return decodeAnim(doc);
  } catch (err) {
    const key = "reloaded-for-motion";
    if (err instanceof StaleApp && sessionStorage.getItem(key) !== String(doc.format)) {
      sessionStorage.setItem(key, String(doc.format));
      location.reload();
    }
    throw err;
  }
}

/**
 * A link straight to a figure's card: #card=<figure>&view=behind|couple|feet|floor&role=leader|
 * follower|both&at=<count>. `at` holds the couple still at that count. For sharing a figure and
 * for the README's screenshots (`tango screenshots`). Returns whether it opened something.
 */
let link = null;
function openLink() {
  const p = new URLSearchParams(location.hash.slice(1));
  if (p.has("figures") || p.has("sequences")) {
    showFigures(p.has("sequences") ? "sequences" : "figures");
    return true;
  }
  const sid = p.get("sequence");
  if (sid && figureData.sequences?.[sid]) {
    const at = p.get("at");
    link = { view: p.get("view"), role: p.get("role") };
    showSequence(sid, { at: at === null ? null : Number(at) });
    return true;
  }
  const id = p.get("card");
  if (!id || !figureData.figures?.[id]) return false;
  const at = p.get("at");
  link = { view: p.get("view"), role: p.get("role"), at: at === null ? null : Number(at) };
  showExplain(id);
  return true;
}

function currentGroup() {
  return groups.find((g) => g.id === $("build").value) || null;
}

function fillPersonas() {
  const g = currentGroup();
  const names = g ? [...new Set([...(g.normal?.personas || []), ...(g.half?.personas || [])])] : [];
  const select = $("persona");
  select.replaceChildren(...names.map((p) => option(p, p[0].toUpperCase() + p.slice(1))));
  if (names.includes(settings.persona)) select.value = settings.persona;
  describePlan();
}

/** Figures of the selected drill, from the exported sequence list. */
function groupFigures(g) {
  return figureData.sequences?.[g.sequence]?.figures || [];
}

/** Whether any figure of the list has a torso cue for the played role (SPEC 7, torso cues). */
function hasTorso(figures) {
  const cue = role() === "leader" ? "lead" : "feel";
  return figures.some((f) => (figureData.figures?.[f]?.steps || []).some((s) => s[cue]?.short));
}

/**
 * The calls a run speaks: the torso layer only at half time, by the setting or the stage.
 * `forced`: the half-time calls setting (the saved one in a drill, the form's before Start).
 */
function layerFor(sequence, figures, half, forced = settings.calls || "auto") {
  if (!half || !hasTorso(figures)) return "steps";
  if (forced === "chest") return "torso";
  if (forced === "steps") return "steps";
  return progress.layer(sequence, true);
}

/** One line under the setup form: what Start will do. */
function describePlan() {
  const g = currentGroup();
  if (!g) return ($("plan").textContent = "");
  const figures = groupFigures(g);
  const levels = levelsFor($("level").value, figures, progress);
  const stage = progress.stage(g.sequence, figures);
  const build = chooseBuild(g, $("speed").value, stage);
  const weak = figures.filter((f) => isWeak(levels[f]));
  const learn = figures.filter((f) => levels[f] === "L0");
  let speed = build?.half_time ? "Half time" : "Normal speed";
  if (build?.half_time && layerFor(g.sequence, figures, true, $("calls").value) === "torso") speed += ", by the chest";
  if ($("speed").value === "auto" && stage === "slow") speed += " (2 Clean runs in a row to speed up)";
  const parts = [speed];
  const system = figureData.sequences?.[g.sequence]?.system_line; // SPEC section 5
  if (system) parts.unshift(system);
  if (weak.length) parts.push(`every step called in ${weak.map(figureName).join(", ")}`);
  if (learn.length) parts.push(`new to you: ${learn.map(figureName).join(", ")} (explained before the drill)`);
  $("plan").textContent = `${parts.join(" · ")}.`;
}

function restoreSettings() {
  $("level").value = settings.level && [...$("level").options].some((o) => o.value === settings.level)
    ? settings.level
    : "mine";
  $("speed").value = settings.speed || "auto";
  $("calls").value = settings.calls || "auto";
  $("role").value = role();
  $("calib").value = settings.calibration ?? 0;
  $("tick").checked = settings.tick ?? true;
  $("pan").checked = settings.pan ?? true;
  $("show-couple").checked = settings.couple ?? true;
  $("show-lead").value = settings.lead || "auto";
  applyAudioOptions();
  showCalibration();
}

function applyAudioOptions() {
  engine.options.tick = $("tick").checked;
  engine.options.pan = $("pan").checked;
}

function showCalibration() {
  const v = Number($("calib").value);
  $("calib-out").textContent = `${v > 0 ? "+" : ""}${v} ms`;
}

// ---------- a run's native side (native.js): headset, audio focus, the screen ----------

/** A run starts: the headset's presses and any lasting loss of the audio reach the drill. */
function claimRun(title) {
  startRun(title, { toggle: headsetToggle, what: headsetWhat, interrupt: interruptRun }).catch((err) =>
    console.warn("run session:", err),
  );
}

/** A call, another player or the headset unplugged: pause as one press does; never resume. */
function interruptRun() {
  if (session && !$("drill").hidden && engine.playing && !session.pending) headsetToggle();
}

/** URL of a clip of the current timeline and persona, or null. */
function clipUrl(kind, text) {
  const c = session?.timeline?.clips?.[session.persona]?.[`${kind}|${text}`];
  return c ? `${OUT}voice/${c.file}` : null;
}

async function say(text) {
  const url = clipUrl("announce", text);
  if (url) await engine.playClips([url], 0);
}

/**
 * The drill's big word, with `cls` the state it is in (count, step, rest, free...), at the
 * largest size at which it fits the Now band without breaking a word (SPEC 11).
 */
function setCommand(text, cls) {
  const c = $("command");
  c.textContent = text;
  c.className = cls;
  c.style.setProperty("--size", commandSize(text, cls));
}

/** WHAT?'s key: its word, or while it waits for the phrase to end, what it is doing. */
function setWhat(text) {
  $("what").textContent = text;
  $("what").classList.toggle("pending", text !== "WHAT?");
}

async function headsetToggle() {
  if (!session) return;
  if (session.pair) return session.pair.toggle(); // both phones pause and resume together
  if (!$("drill").hidden && engine.playing && !session.pending) {
    const t = engine.songTime(Number(settings.calibration || 0));
    session.paused = { rep: t === null ? 0 : screenAt(session.timeline, t).rep ?? 0 };
    stopPlayback();
    setCommand("PAUSED", "rest");
    await say("Paused.");
  } else if (session.paused) {
    const { rep } = session.paused;
    session.paused = null;
    await say("From the top.");
    await play(session.build, repStart(session.timeline, rep), { outline: false });
  }
}

function headsetWhat() {
  if (!$("drill").hidden) what();
  else if (!$("explain").hidden && explainMode === "resume") resume();
}

// ---------- playing ----------

/**
 * Load and start `build` for the current session, from song time `from` (null: the start).
 * A run from the start begins with the outline of the sequence, without music (SPEC 10, 10).
 */
async function play(build, from = null, { outline = from === null, when = null } = {}) {
  status("Loading…");
  const timeline = build === session.build && session.timeline ? session.timeline : await fetchJSON(build.timeline);
  let persona = settings.persona;
  if (!timeline.personas.includes(persona)) persona = timeline.personas[0];
  const loaded = await engine.load(
    build,
    timeline,
    persona,
    session.levels(),
    OUT,
    (f) => status(`Loading… ${Math.round(f * 100)}%`),
    role(),
    layerFor(session.group.sequence, session.figures, Boolean(build.half_time)),
  );
  status(persona === settings.persona ? "" : `${settings.persona} cannot keep up here: ${persona} speaks.`);
  Object.assign(session, { build, timeline, persona, pending: null, paused: null });
  const levels = Object.values(session.levels());
  // The chest's two lines are kept through a run with a figure at L0 or L1 (SPEC 11).
  $("drill").classList.toggle("torso", levels.some((l) => l === "L0" || l === "L1"));
  shown = "";
  show("drill");
  showDrillCouple(build, timeline);
  setWhat("WHAT?");
  await keepScreenOn(true);
  if (outline && timeline.outline && levels.some((l) => l !== "L3")) {
    setCommand("LISTEN", "rest");
    $("footwork").textContent = $("torso-text").textContent = "";
    const first = timeline.events.find((e) => e.type === "step" && e.cue)?.cue[role()] || "";
    $("next-cue").textContent = first;
    $("next").querySelector(".label").hidden = !first;
    const torso = layerFor(session.group.sequence, session.figures, Boolean(build.half_time)) === "torso";
    const url = clipUrl("announce", (torso && timeline.outline_torso) || timeline.outline);
    if (url && !(await engine.playClips([url], 0))) return; // stopped meanwhile
    if (session?.build !== build || $("drill").hidden) return;
  }
  engine.onEnded = finishRun;
  // `when()`: a paired run's context time to start at, worked out once the audio is loaded
  await engine.play(loaded, timeline, from, { when: when === null ? null : when() });
  cancelAnimationFrame(frame);
  frame = requestAnimationFrame(draw);
}

async function start() {
  const g = currentGroup();
  if (!g) return;
  Object.assign(settings, {
    group: g.id,
    persona: $("persona").value,
    level: $("level").value,
    speed: $("speed").value,
    calls: $("calls").value,
    role: $("role").value,
  });
  save();
  $("start").disabled = true;
  try {
    engine.context(); // create inside the tap so audio is allowed to start
    claimRun(figureData.sequences?.[g.sequence]?.name || g.sequence);
    const first = g.normal || g.half;
    session = makeSession(g, first, await fetchJSON(first.timeline));
    nextLearnCard();
  } catch (err) {
    status(`Could not start: ${err.message}`);
    show("setup");
  } finally {
    $("start").disabled = false;
  }
}

/** A run's session: its group, figures, levels, build and timeline, and a pending WHAT?. */
function makeSession(g, first, firstTimeline, extra = {}) {
  const figures = drillFigures(firstTimeline);
  return {
    group: g,
    figures,
    overrides: {}, // WHAT? changes when a fixed level is chosen for all figures
    levels() {
      return { ...levelsFor(settings.level, this.figures, progress), ...this.overrides };
    },
    stage() {
      return progress.stage(this.group.sequence, this.figures);
    },
    build: first,
    timeline: firstTimeline,
    pending: null,
    whatFigure: null, // set by WHAT?: the run then counts as Lost there
    learn: settings.level === "mine" ? figures.filter((f) => progress.level(f) === "L0") : [],
    ...extra,
  };
}

/** Before a drill with L0 figures: one Learn card each, then the drill (SPEC section 7). */
function nextLearnCard() {
  const figure = session.learn.shift();
  if (figure) {
    showExplain(figure, { why: "New to you. Learn it first:", learn: true });
    return;
  }
  if (session.pair) return session.pair.learned(); // a paired run starts on the shared clock
  play(chooseBuild(session.group, settings.speed, session.stage())).catch((err) => {
    status(`Could not start: ${err.message}`);
    show("setup");
  });
}

function stopPlayback() {
  engine.stop();
  cancelAnimationFrame(frame);
}

function finishRun() {
  $("pocket").hidden = true;
  stopPlayback();
  endRun();
  if (!session) return show("setup");
  if (session.pair && !session.pair.ending) return session.pair.ended(); // both stop
  if (session.whatFigure) {
    // WHAT? already said where it went wrong: count the run as Lost there, without asking
    const { stage } = progress.rate({
      ...runInfo(),
      rating: "Lost",
      lostIn: session.whatFigure,
      demote: false,
    });
    const pair = session.pair;
    session = null;
    status(`Counted as Lost. Next run: ${stage === "slow" ? "half time" : "normal speed"}.`);
    describePlan();
    if (pair) return pair.rated(); // "Waiting for your partner", or the lobby
    return show("setup");
  }
  showRating();
}

function runInfo() {
  return {
    sequence: session.group.sequence,
    track: session.group.track,
    tempo: session.group.tempo,
    figures: session.figures,
    half: Boolean(session.build?.half_time),
    layer: layerFor(session.group.sequence, session.figures, Boolean(session.build?.half_time)),
    torso: hasTorso(session.figures),
    forced: (settings.calls || "auto") !== "auto",
  };
}

// ---------- WHAT? ----------

function what() {
  if (!session || !engine.playing) return;
  if (session.pair) {
    // Together: the figure drops a level on this phone, both wait while it is explained here,
    // then both restart the repetition at half time on the shared clock (SPEC 11).
    if (session.pending) return;
    const t = engine.songTime(Number(settings.calibration || 0));
    const found = t === null ? null : figureAt(session.timeline, t);
    if (!found) return;
    session.pending = { figure: found.figure, start: found.start, presses: 1 };
    setWhat(`${figureName(found.figure)}: stopping both`);
    return session.pair.what(found.figure, found.start.rep ?? 0, explainSeconds(found.figure));
  }
  if (session.pending) {
    session.pending.presses += 1; // a second press: back to L0 (learn it again)
    setWhat(`${figureName(session.pending.figure)}: learn it again`);
    return;
  }
  const t = engine.songTime(Number(settings.calibration || 0));
  const found = t === null ? null : figureAt(session.timeline, t);
  if (!found) return;
  const at = pauseAt(session.timeline, t) ?? t;
  session.pending = { figure: found.figure, start: found.start, presses: 1 };
  setWhat(`${figureName(found.figure)}: pausing after this phrase`);
  engine.stopAt(at).then((stopped) => {
    if (stopped && session?.pending) explainWhat();
  });
}

/** How long WHAT?'s short explanation of `figure` takes to say, in seconds (an estimate). */
function explainSeconds(figure) {
  const fig = figureData.figures[figure];
  const fields = shortFields().filter((k) => has(fig, k));
  if (!clipUrls(fig, fields).length) return 0;
  const words = fields.map((k) => fig.explain[k]).join(" ").split(/\s+/).length;
  return words / 2.6 + 0.45 * fields.length;
}

function explainWhat() {
  stopPlayback();
  const { figure, presses } = session.pending;
  const now = progress.level(figure);
  const target = presses >= 2 ? "L0" : isWeak(now) ? now : "L1";
  progress.setLevel(figure, target);
  progress.slowDown(session.group.sequence);
  session.overrides[figure] = target;
  session.whatFigure = figure;
  showExplain(figure, {
    why: presses >= 2 ? "Back to basics:" : "You asked WHAT? on",
    resume: true,
  });
}

async function resume() {
  if (!session?.pending) return;
  engine.stop();
  const { start: occurrence } = session.pending;
  const build = chooseBuild(session.group, settings.speed, session.stage());
  try {
    const timeline = build === session.build ? session.timeline : await fetchJSON(build.timeline);
    session.timeline = timeline;
    session.build = build;
    // start the repetition again from its count-in: the couple restarts on a known foot
    const t = repStart(timeline, occurrence.rep);
    claimRun(figureData.sequences?.[session.group.sequence]?.name || session.group.sequence);
    await play(build, t);
  } catch (err) {
    status(`Could not resume: ${err.message}`);
    show("setup");
  }
}

// ---------- explanations ----------

const EXPLAIN = {
  what: "What it is",
  leader_does: "What I do",
  follower_does: "What I do",
  how_to_lead: "How to lead it",
  how_to_follow: "How to follow it",
  common_mistakes: "Common mistakes",
  how_to_remember_direction: "Remembering the direction",
};

/**
 * Paragraphs of the dancer's own card, in order; the partner's part is shown collapsed. The name's
 * meaning comes first, under the name and without a heading (SPEC section 7).
 */
function cardFields(r = role()) {
  const own = r === "leader" ? "leader_does" : "follower_does";
  const how = r === "leader" ? "how_to_lead" : "how_to_follow";
  return ["meaning", "what", own, how, "common_mistakes", "how_to_remember_direction"];
}

/** What WHAT? speaks: short, to get back on the floor (SPEC section 7, WHAT?). */
function shortFields() {
  return ["what", role() === "leader" ? "leader_does" : "follower_does", "how_to_remember_direction"];
}

const has = (fig, k) => Boolean((fig?.explain?.[k] || "").trim());

function clipUrls(fig, fields) {
  return fields
    .filter((k) => has(fig, k))
    .map((k) => fig.explain_clips?.[k])
    .filter(Boolean)
    .map((c) => `${OUT}voice/${c.file}`);
}

/**
 * One figure's card. Modes: `resume` (after WHAT?: speaks the short explanation, then carries
 * on by itself), `learn` (before a drill with an L0 figure), or plain (Figures screen).
 */
let cardRole = null; // the Figures screen's own leader/follower switch; drills use the setting

function showExplain(figure, { why = "", resume: canResume = false, learn = false } = {}) {
  const fig = figureData.figures[figure];
  // Before or inside a drill the card is the dancer's own; from the Figures screen either side.
  const plain = !(canResume || learn);
  if (plain && ["leader", "follower"].includes(link?.role)) cardRole = link.role;
  const r = plain ? (cardRole ||= role()) : role();
  $("explain-role").hidden = !plain;
  for (const b of $("explain-role").children) b.classList.toggle("on", b.dataset.role === r);
  $("explain-why").textContent = why;
  $("explain-name").textContent = figureName(figure);
  $("explain-system").textContent = fig?.system_line || ""; // SPEC section 5
  const checked = figureData.figures[figure]?.verified;
  $("explain-level").textContent = `Your level: ${progress.level(figure)}${checked === false ? " · not checked by a teacher" : ""}`;
  const text = $("explain-text");
  text.replaceChildren();
  if (!fig) text.append(el("p", "No explanation exported for this figure yet (run `tango export`)."));
  for (const k of fig ? cardFields(r).filter((f) => has(fig, f)) : []) {
    if (k === "meaning") text.append(el("p", fig.explain[k], { class: "meaning" }));
    else text.append(el("h3", EXPLAIN[k]), el("p", fig.explain[k]));
  }
  const partner = r === "leader" ? "follower_does" : "leader_does";
  if (has(fig, partner)) {
    const d = el("details");
    d.append(el("summary", "What my partner does"), el("p", fig.explain[partner]));
    text.append(d);
  }
  showCardCouple(figure, fig, learn, r);
  // Each step: the foot line, and under it the chest's part when it has one (SPEC 7, torso cues).
  const cue = r === "leader" ? "lead" : "feel";
  const stepItem = (s) => {
    const li = el("li", `${s.count === "Q" ? "quick" : "slow"} · ${s[r]}`);
    const torso = s[cue]?.long || s[cue]?.short;
    if (torso) li.append(el("div", torso));
    li.lastChild.className = torso ? "torso" : "";
    return li;
  };
  // A figure shown with the one that leads into it lists those steps first, as the way in (SOLVER 16).
  const lead = fig?.lead_in ? figureData.figures[fig.lead_in] : null;
  const wayIn = (lead?.steps || []).map((s) => {
    const li = stepItem(s);
    li.classList.add("way-in");
    return li;
  });
  if (wayIn.length) wayIn[0].prepend(el("div", `The way in: ${figureName(fig.lead_in)}`, { class: "way-in-label" }));
  $("explain-steps").replaceChildren(...wayIn, ...(fig?.steps || []).map(stepItem));
  $("explain-unverified").hidden = !fig || fig.verified;
  $("explain-go").hidden = !(canResume || learn) || (canResume && Boolean(session?.pair));
  $("explain-go").textContent = learn ? "Got it: drill" : "Resume";
  $("explain-listen").hidden = canResume || !clipUrls(fig, cardFields(r)).length;
  $("explain-back").textContent = canResume ? "Stop the drill" : learn ? "Drill it anyway" : "Back";
  explainMode = canResume ? "resume" : learn ? "learn" : "card";
  explainFigure = figure;
  show("explain");
  if (explainMode !== "card") keepScreenOn(true);
  if (canResume) {
    const urls = clipUrls(fig, shortFields());
    const done = urls.length ? engine.playClips(urls) : Promise.resolve(true);
    done.then((finished) => {
      // eyes-free: carry on by itself once the explanation has been heard
      // A paired run restarts on the shared clock instead (pairui.js).
      if (finished && explainMode === "resume" && !$("explain").hidden && !session?.pair) resume();
    });
  }
}

// ---------- the 3D couple (SPEC section 9) ----------

const stages = {}; // container id -> { view, anim, key }
let cardLoop = 0;
let drillStage = null;

/**
 * The 3D couple in container `id`, loaded with `files.anim` (a figure's or a sequence's motion),
 * or null where it cannot run: no model or motion exported, or no WebGL. three.js is loaded only
 * when the couple is first shown.
 */
async function coupleStage(id, files, verified = true, options = {}) {
  const box = $(id);
  if (!figureData.model || !files?.anim) return null;
  try {
    const { CoupleView } = await import("./couple.js?v=5b19aa4f358c");
    let st = stages[id];
    if (!st) st = stages[id] = { view: new CoupleView(box, { role: role(), ...options }), key: null };
    box.hidden = false;
    if (st.key !== files.anim) {
      st.key = null;
      const [doc, steps] = await Promise.all([fetchJSON(files.anim), fetchJSON(files.anim_steps)]);
      // Both files carry the fingerprint of the solve they came from: never play a motion with
      // another solve's steps (the dancers come apart); say so instead.
      if ((doc.source || steps.source) && doc.source !== steps.source) {
        throw new Error(`motion ${doc.source} and steps ${steps.source} are from different builds`);
      }
      st.anim = decodeOrReload(doc);
      await st.view.load(`${OUT}${figureData.model}`, st.anim, steps.steps);
      st.key = files.anim;
    }
    st.view.setBadge(!verified);
    return st;
  } catch (err) {
    console.warn("3D couple unavailable:", err);
    import("./couple.js?v=5b19aa4f358c").then((m) => m.note3d(`could not show: ${err?.message || err}`)).catch(() => {});
    box.hidden = true;
    return null;
  }
}

/**
 * Whether the lead marks show outside the Floor view (SPEC 9): the setting, and with it on
 * auto, in Learn mode and for figures at L0 and L1.
 */
function showLeadFor(beginner) {
  const pick = settings.lead || "auto";
  return pick === "on" || (pick === "auto" && beginner);
}

let cardLead = null; // re-applies the setting to the card's couple

/**
 * The figure looping on its own: half time when learning it. Tapping the picture steps through
 * it (SPEC 9, "Showing the lead"): two stops a step, the lead moment with the torso lines, then
 * the landing with the footwork; the play button carries on from there.
 */
let cardU = null; // where the figure card's couple is, for "Copy a note"
let cardSteps = null;

async function showCardCouple(figure, fig, learn, r = role()) {
  cancelAnimationFrame(cardLoop);
  cardU = cardSteps = null;
  const video = $("explain-video");
  video.pause();
  video.hidden = true;
  $("explain-3d").hidden = true;
  const st = fig ? await coupleStage("explain-3d", fig, fig.verified) : null;
  if (explainFigure !== figure || $("explain").hidden) return; // moved on meanwhile
  $("explain-3d-off").hidden = true;
  if (!st) {
    $("explain-3d").hidden = true;
    if (fig?.video && !sitePreview) {
      // The baked preview video, on the computer only: the public site has none.
      video.onerror = () => (video.hidden = true);
      video.src = `${OUT}${fig.video}`;
      video.hidden = false;
      video.play().catch(() => {}); // muted, so it may start by itself; else the controls do
    } else {
      video.removeAttribute("src");
      if (fig && figureData.model) {
        $("explain-3d-off").hidden = false;
        $("explain-3d-light").hidden = localStorage.getItem("light3d") === "1";
      }
    }
    return;
  }
  const box = $("explain-3d");
  for (const pick of [link?.view, link?.role || r].filter(Boolean)) {
    box.querySelector(`.couple-group button[data-id="${CSS.escape(pick)}"]`)?.click();
  }
  const hold = link?.at ?? null;
  link = null;
  const secondsPerCount = learn ? 1.0 : 0.6;
  cardLead = () => st.view.setShowLead(showLeadFor(learn || ["L0", "L1"].includes(progress.level(figure))));
  cardLead();
  let start = performance.now();
  let stop = null; // the step-by-step stop shown, or null while playing
  let rep0 = 0;
  const stops = stepStops(st.view.steps);
  const caption = (s) => {
    const step = st.view.steps[s.index];
    // A lead-in's steps are that figure's own (SOLVER 16).
    const owner = step.kind === "entry" ? figureData.figures[step.figure] : fig;
    const fs = owner?.steps?.[step.step];
    if (!fs) return st.view.setCaption();
    const partner = r === "leader" ? "follower" : "leader";
    const torso = (who) => {
      const c = fs[who === "leader" ? "lead" : "feel"];
      return c?.long || c?.short || "";
    };
    if (s.at === "lead") st.view.setCaption(torso(r), torso(partner));
    else st.view.setCaption(`${fs.count === "Q" ? "quick" : "slow"} \u00b7 ${fs[r]}`, fs[partner]);
  };
  st.view.renderer.domElement.onclick = () => {
    if (!stops.length) return;
    if (stop === null) {
      const now = loopU(st.anim, (performance.now() - start) / 1000, secondsPerCount);
      rep0 = now.rep;
      stop = stops.findIndex((s) => s.u > now.u);
      if (stop < 0) stop = 0;
    } else stop = (stop + 1) % stops.length;
    st.view.setPaused(true, true);
    caption(stops[stop]);
  };
  st.view.onPlay = () => {
    // Carry on from the stop: the loop's clock set so that it is there now.
    const span = st.anim.uEnd - st.anim.u0;
    const elapsed = (stops[stop].u - st.anim.u0 + rep0 * span) * secondsPerCount;
    start = performance.now() - elapsed * 1000;
    stop = null;
    st.view.setPaused(false);
  };
  st.view.setPaused(false);
  cardSteps = st.view.steps;
  const tick = (now) => {
    cardLoop = requestAnimationFrame(tick);
    if (hold !== null) return st.view.update((cardU = hold), 0);
    if (stop !== null) return st.view.update((cardU = stops[stop].u), rep0);
    const { u, rep } = loopU(st.anim, (now - start) / 1000, secondsPerCount);
    cardU = u;
    st.view.update(u, rep);
  };
  cardLoop = requestAnimationFrame(tick);
}

function showDrillCouple(build, timeline) {
  drillStage = null;
  $("drill-3d").hidden = true;
  if (!(settings.couple ?? true)) return;
  const seq = figureData.sequences[timeline.drill.sequence];
  // Two chips over the picture instead of the bar (SPEC 11): the camera is remembered for the
  // next run, the role starts each run at the one chosen on the first screen.
  const chips = { controls: "chips", view: settings.camera || "behind" };
  coupleStage("drill-3d", seq, true, chips).then((st) => {
    if (st) {
      st.view.onView = (view) => {
        settings.camera = view;
        save();
      };
      st.view.setOwnRole(role());
    }
    st?.view.setShowLead(showLeadFor(["L0", "L1"].includes(settings.level)));
    if (session?.build === build && (settings.couple ?? true)) drillStage = st;
    else $("drill-3d").hidden = true;
  });
}

let explainMode = "card";
let explainFigure = null;

function explainGo() {
  if (explainMode === "resume") return resume();
  if (explainMode === "learn") {
    engine.stop();
    progress.setLevel(explainFigure, "L1"); // learned: drilled with every step called
    nextLearnCard();
  }
}

function explainBack() {
  engine.stop();
  if (explainMode === "resume") {
    session.pending = null;
    endRun();
    if (session.pair) return session.pair.stop();
    finishRun();
  } else if (explainMode === "learn") {
    nextLearnCard(); // drilled as L1 this time, stays L0
  } else if (seqReturn) {
    // Opened from a sequence's chip: back to the same step of the sequence (SPEC 11).
    const { id, u } = seqReturn;
    seqReturn = null;
    showSequence(id, { at: u });
  } else {
    show("figures");
  }
}

// ---------- rating after a run ----------

function showRating() {
  $("lost").hidden = true;
  $("rate-result").textContent = "";
  $("rate-choices").hidden = false;
  const button = (label, lostIn) => {
    const b = el("button", label);
    b.addEventListener("click", () => rate("Lost", lostIn));
    return b;
  };
  $("lost-choices").replaceChildren(
    ...session.figures.map((f) => button(figureName(f), f)),
    button("Not sure", null),
  );
  show("rate");
}

function rate(rating, lostIn = null) {
  if (!RATINGS.includes(rating) || !session) return;
  const { changes, stage } = progress.rate({ ...runInfo(), rating, lostIn });
  const lines = changes.map((c) => `${figureName(c.figure)}: ${c.from} → ${c.to}`);
  lines.push(`Next run: ${stage === "slow" ? "half time" : "normal speed"}`);
  $("rate-result").textContent = lines.join(" · ");
  $("rate-choices").hidden = true;
  $("lost").hidden = true;
  const pair = session.pair;
  session = null;
  if (pair) return pair.rated();
  setTimeout(() => {
    describePlan();
    show("setup");
  }, 2200);
}

// ---------- first-run quiz ----------

let quiz = null;

/**
 * One question per figure name among the built drills: mirrored figures (walk inside left and
 * right) share their L2 name and get one answer.
 */
function quizQuestions() {
  const built = new Set(groups.flatMap((g) => groupFigures(g)));
  const byName = new Map();
  for (const fig of Object.values(figureData.figures)) {
    if (!built.has(fig.id)) continue;
    const name = fig.calls?.l2 || fig.name;
    if (!byName.has(name)) byName.set(name, []);
    byName.get(name).push(fig.id);
  }
  return [...byName.values()];
}

function startQuiz() {
  const questions = quizQuestions();
  if (!questions.length) return;
  quiz = { questions, i: 0 };
  show("quiz");
  quizStep();
}

function quizStep() {
  if (quiz.i >= quiz.questions.length) return endQuiz();
  const fig = figureData.figures[quiz.questions[quiz.i][0]];
  $("quiz-count").textContent = `Figure ${quiz.i + 1} of ${quiz.questions.length}`;
  $("quiz-name").textContent = fig.name;
  const meaning = (fig.explain?.meaning || "").trim();
  $("quiz-meaning").textContent = meaning;
  $("quiz-meaning").hidden = !meaning;
  const what = (fig.explain?.what || "").trim();
  $("quiz-steps").textContent = what.split(/(?<=[.!?])\s/)[0] || fig.steps.map((s) => s[role()]).join(" · ");
}

function quizAnswer({ level, clean }) {
  for (const id of quiz.questions[quiz.i]) progress.setLevel(id, level, clean);
  quiz.i += 1;
  quizStep();
}

function endQuiz() {
  progress.data.quizDone = true; // skipped figures stay L1
  progress.save();
  quiz = null;
  describePlan();
  show("setup");
}
// ---------- figures and levels ----------

let glossaryTab = "figures";

/** The Glossary's two tabs, Figures and Sequences, in every build (SPEC 11). */
function setGlossaryTab(tab) {
  glossaryTab = tab;
  for (const b of $("glossary-tabs").children) b.classList.toggle("on", b.dataset.tab === tab);
  $("figure-list").hidden = tab !== "figures";
  $("sequence-list").hidden = tab !== "sequences";
}

const NOT_CHECKED = "not checked by a teacher";

/** A sequence's row: its name, length and figures, and the badge unless all of it is checked. */
function sequenceRow(seq) {
  const li = el("li");
  const open = el("button", seq.name || seq.id);
  open.addEventListener("click", () => showSequence(seq.id));
  const figures = seq.figures?.length || 0;
  const meta = [
    seq.counts ? `${seq.counts} counts, ${seq.phrases} phrase${seq.phrases === 1 ? "" : "s"}` : "",
    `${figures} figure${figures === 1 ? "" : "s"}`,
  ].filter(Boolean);
  const line = el("p", meta.join(" · "), { class: "hint" });
  if (!seq.verified) line.append(el("span", ` · ${NOT_CHECKED}`, { class: "badge" }));
  li.append(open, line);
  return li;
}

function showFigures(tab = glossaryTab) {
  $("sequence-list").replaceChildren(
    ...Object.values(figureData.sequences || {})
      .filter((seq) => seq.anim || seq.items)
      .map(sequenceRow),
  );
  setGlossaryTab(tab);
  $("figure-list").replaceChildren(
    ...Object.values(figureData.figures).map((fig) => {
      const select = el("select", "", { "aria-label": `${fig.name} level` });
      select.append(...LEVELS.map((l) => option(l, l)));
      select.value = progress.level(fig.id);
      select.addEventListener("change", () => {
        progress.setLevel(fig.id, select.value);
        describePlan();
      });
      const learn = el("button", "Explain");
      learn.addEventListener("click", () => showExplain(fig.id));
      const li = el("li");
      li.append(el("span", fig.name), select, learn);
      return li;
    }),
  );
  show("figures");
}

// ---------- the sequence card (SPEC 11) ----------

let seqLoop = 0;
let seqCard = null; // { id, seq, steps, chips, st, start, pausedAt, rep0, index }
let seqRole = null; // the card's own leader/follower switch, like the figure card's
let seqReturn = null; // { id, u }: a figure opened from the card returns here

const seqRoleNow = () => (seqRole ||= ["leader", "follower"].includes(role()) ? role() : "leader");
const seqSecondsPerCount = () => ($("seq-half").checked ? 1.2 : 0.6);

/** Copy a note (SPEC 11, "Feedback"): the share sheet on a phone, else the clipboard. */
async function copyNote(text, out) {
  const box = $(out);
  box.hidden = false;
  box.textContent = text;
  try {
    if (navigator.share && matchMedia("(pointer: coarse)").matches) {
      await navigator.share({ text });
      return;
    }
    await navigator.clipboard.writeText(text);
    box.textContent = `Copied: ${text}`;
  } catch (err) {
    if (err?.name === "AbortError") return; // the share sheet closed
    box.textContent = `Select and copy this line: ${text}`;
  }
}

/** The figure being danced, named above the viewer, its chip lit and its line in the list. */
function seqShowStep(index) {
  const c = seqCard;
  if (!c || c.index === index) return;
  c.index = index;
  const r = seqRoleNow();
  const head = headline(c.chips, c.steps, index, figureData.figures, r, figureName);
  $("seq-figure").textContent = head.figure;
  $("seq-step").textContent = head.step;
  const chip = chipOf(c.chips, index);
  const row = $("seq-chips");
  for (const b of row.children) {
    const on = Number(b.dataset.chip) === chip;
    b.classList.toggle("on", on);
    if (on && chip !== c.chip) {
      // The row scrolls sideways to keep the chip in view; the page itself never moves.
      const [br, rr] = [b.getBoundingClientRect(), row.getBoundingClientRect()];
      row.scrollBy({ left: br.left + br.width / 2 - (rr.left + rr.width / 2), behavior: "smooth" });
    }
  }
  c.chip = chip;
  $("seq-open").disabled = chip < 0 || !c.chips[chip].figure;
  for (const li of $("seq-steps").querySelectorAll("li")) {
    li.classList.toggle("on", Number(li.dataset.index) === index);
  }
}

/** The step list for the card's role, grouped under the figures, each line a jump. */
function seqDrawLists() {
  const c = seqCard;
  const r = seqRoleNow();
  for (const b of $("seq-role").children) b.classList.toggle("on", b.dataset.role === r);
  $("seq-chips").replaceChildren(
    ...c.chips.map((chip, k) => {
      const checked = chip.figure ? figureData.figures[chip.figure]?.verified !== false : true;
      const b = el("button", `${chipLabel(chip, figureName)}${checked ? "" : " •"}`, {
        "data-chip": String(k),
        title: checked ? "" : NOT_CHECKED,
      });
      b.disabled = chip.first < 0;
      b.addEventListener("click", () => seqJump(chip.first));
      return b;
    }),
  );
  $("seq-steps").replaceChildren(
    ...stepRows(c.chips, c.steps, figureData.figures, r, figureName).map((group) => {
      const box = el("section");
      const title = el("h3", group.title);
      if (!group.verified) title.append(el("span", ` · ${NOT_CHECKED}`, { class: "badge" }));
      const list = el("ol", "", { class: "steps" });
      list.append(
        ...group.rows.map((row) => {
          const li = el("li", row.text, { "data-index": String(row.index) });
          li.addEventListener("click", () => seqJump(row.index));
          return li;
        }),
      );
      box.append(title, list);
      return box;
    }),
  );
  const at = c.index;
  c.index = null;
  if (at !== null && at !== undefined) seqShowStep(at);
}

/** The owner's lines, verbatim, and under each item how it was read (SPEC 11, "From the notes"). */
function seqDrawNotes(seq) {
  const box = $("seq-notes-text");
  box.replaceChildren();
  if (seq.notes?.length) {
    const lines = el("blockquote");
    lines.append(...seq.notes.map((n) => el("p", n)));
    box.append(el("h3", "The notes"), lines);
  }
  const read = (seq.items || []).filter((i) => (i.note || "").trim());
  if (read.length) {
    box.append(el("h3", "How each part was read"));
    const list = el("ol");
    list.append(
      ...(seq.items || []).map((item) => {
        const li = el("li");
        li.append(el("b", chipLabel(item, figureName)));
        if ((item.note || "").trim()) li.append(el("div", item.note));
        return li;
      }),
    );
    box.append(list);
  }
  $("seq-notes").hidden = !box.childElementCount;
}

/** Pause the card's couple at `u`, with the step-by-step caption there. */
function seqPauseAt(u) {
  const c = seqCard;
  if (!c) return;
  c.pausedAt = u;
  if (!c.st) return seqShowStep(stepAt(c.steps, u));
  c.st.view.setPaused(true, true);
  const index = stepAt(c.steps, u);
  const step = c.steps[index];
  const fs = step?.figure ? figureData.figures[step.figure]?.steps?.[step.step] : null;
  const r = seqRoleNow();
  const partner = r === "leader" ? "follower" : "leader";
  if (!fs || step.kind !== "content") c.st.view.setCaption(step?.kind === "content" ? "Stand still" : "rest");
  else if (step.lead && Math.abs(u - step.lead.at) < 1e-6) {
    const torso = (who) => fs[who === "leader" ? "lead" : "feel"]?.long || fs[who === "leader" ? "lead" : "feel"]?.short || "";
    c.st.view.setCaption(torso(r), torso(partner));
  } else c.st.view.setCaption(`${fs.count === "Q" ? "quick" : "slow"} · ${fs[r]}`, fs[partner]);
}

/** Tapping a chip or a line: that step's landing, paused. */
function seqJump(index) {
  const c = seqCard;
  if (!c || index < 0 || !c.steps[index]) return;
  seqPauseAt(c.steps[index].u);
}

async function showSequence(id, { at = null } = {}) {
  const seq = figureData.sequences?.[id];
  if (!seq) return;
  cancelAnimationFrame(seqLoop);
  const pick = link;
  link = null;
  $("seq-name").textContent = seq.name || id;
  const figures = seq.figures?.length || 0;
  const meta = [
    seq.system_line,
    seq.counts ? `${seq.counts} counts, ${seq.phrases} phrase${seq.phrases === 1 ? "" : "s"}` : "",
    `${figures} figure${figures === 1 ? "" : "s"}`,
    seq.verified ? "" : NOT_CHECKED,
  ].filter(Boolean);
  $("seq-meta").textContent = meta.join(" · ");
  $("seq-copied").hidden = true;
  $("seq-figure").textContent = "";
  $("seq-step").textContent = "";
  seqDrawNotes(seq);
  // "Drill this" only when this build has a drill of the sequence; in the preview it is absent.
  $("seq-drill").hidden = preview || !groups.some((g) => g.sequence === id);
  $("seq-3d-off").hidden = true;
  seqCard = { id, seq, steps: [], chips: [], st: null, start: performance.now(), pausedAt: at, rep0: 0, index: null };
  show("sequence");
  const st = await coupleStage("seq-3d", seq, seq.verified);
  if (seqCard?.id !== id || $("sequence").hidden) return; // moved on meanwhile
  let steps = st?.view.steps;
  if (!steps && seq.anim_steps) steps = (await fetchJSON(seq.anim_steps).catch(() => ({ steps: [] }))).steps;
  seqCard.steps = steps || [];
  seqCard.chips = sequenceChips(seq, seqCard.steps);
  seqCard.st = st;
  seqDrawLists();
  if (!st) {
    if (figureData.model && seq.anim) $("seq-3d-off").hidden = false;
    seqShowStep(stepAt(seqCard.steps, at ?? 0));
    return;
  }
  const box = $("seq-3d");
  for (const p of [pick?.view, pick?.role || seqRoleNow()].filter(Boolean)) {
    box.querySelector(`.couple-group button[data-id="${CSS.escape(p)}"]`)?.click();
  }
  st.view.setShowLead(showLeadFor(false));
  const stops = stepStops(st.view.steps);
  // Tapping the picture: the next of the two stops a step (SPEC 9), from where it is now.
  st.view.renderer.domElement.onclick = () => {
    const c = seqCard;
    if (!stops.length || !c) return;
    let from = c.pausedAt;
    if (from === null) {
      const now = loopU(st.anim, (performance.now() - c.start) / 1000, seqSecondsPerCount());
      c.rep0 = now.rep;
      from = now.u;
    }
    const next = stops.find((s) => s.u > from + 1e-6) || stops[0];
    seqPauseAt(next.u);
  };
  st.view.onPlay = () => {
    // Carry on from the pause: the loop's clock set so that it is there now.
    const c = seqCard;
    const span = st.anim.uEnd - st.anim.u0;
    const elapsed = (c.pausedAt - st.anim.u0 + c.rep0 * span) * seqSecondsPerCount();
    c.start = performance.now() - elapsed * 1000;
    c.pausedAt = null;
    st.view.setPaused(false);
  };
  if (at !== null) seqPauseAt(at);
  else st.view.setPaused(false);
  const tick = (now) => {
    seqLoop = requestAnimationFrame(tick);
    const c = seqCard;
    let u = c.pausedAt;
    let rep = c.rep0;
    if (u === null) ({ u, rep } = loopU(st.anim, (now - c.start) / 1000, seqSecondsPerCount()));
    st.view.update(u, rep);
    seqShowStep(stepAt(c.steps, u));
  };
  seqLoop = requestAnimationFrame(tick);
}

/** Where the sequence card is now, as a step index. */
function seqIndexNow() {
  const c = seqCard;
  if (!c) return -1;
  if (c.index !== null) return c.index;
  return stepAt(c.steps, c.pausedAt ?? 0);
}

$("seq-copy").addEventListener("click", () => {
  const c = seqCard;
  if (!c) return;
  const text = noteLine({
    where: c.id,
    steps: c.steps,
    index: seqIndexNow(),
    figures: figureData.figures,
    role: seqRoleNow(),
    figureName,
    build: pageBuild,
  });
  copyNote(text, "seq-copied");
});
$("explain-copy").addEventListener("click", () => {
  const r = cardRole || role();
  const steps = cardSteps || [];
  const where = explainFigure;
  const text =
    steps.length && cardU !== null
      ? noteLine({ where, steps, index: stepAt(steps, cardU), figures: figureData.figures, role: r, figureName, build: pageBuild })
      : `${where} (${figureName(where)}). Build ${pageBuild || "local"}.`;
  copyNote(text, "explain-copied");
});
$("seq-open").addEventListener("click", () => {
  const c = seqCard;
  if (!c) return;
  const index = seqIndexNow();
  const chip = c.chips[chipOf(c.chips, index)];
  if (!chip?.figure) return;
  seqReturn = { id: c.id, u: c.pausedAt ?? c.steps[index]?.u ?? 0 };
  showExplain(chip.figure);
});
for (const b of $("seq-role").children) {
  b.addEventListener("click", () => {
    seqRole = b.dataset.role;
    $("seq-3d").querySelector(`.couple-group button[data-id="${CSS.escape(seqRole)}"]`)?.click();
    if (seqCard) seqDrawLists();
    if (seqCard?.pausedAt !== null && seqCard?.st) seqPauseAt(seqCard.pausedAt);
  });
}
$("seq-half").addEventListener("change", () => {
  // Keep the couple where it is: the loop's clock rescaled to the new speed.
  const c = seqCard;
  if (!c?.st || c.pausedAt !== null) return;
  const old = $("seq-half").checked ? 0.6 : 1.2;
  const { u, rep } = loopU(c.st.anim, (performance.now() - c.start) / 1000, old);
  const span = c.st.anim.uEnd - c.st.anim.u0;
  c.start = performance.now() - (u - c.st.anim.u0 + rep * span) * seqSecondsPerCount() * 1000;
});
$("seq-drill").addEventListener("click", () => {
  const g = groups.find((x) => x.sequence === seqCard?.id);
  if (!g) return;
  $("build").value = g.id;
  $("build").dispatchEvent(new Event("change"));
  describePlan();
  show("setup");
});
$("seq-back").addEventListener("click", () => showFigures("sequences"));
for (const b of $("glossary-tabs").children) b.addEventListener("click", () => setGlossaryTab(b.dataset.tab));

// ---------- drawing ----------

const dots = [...document.querySelectorAll("#dots span")];
let shown = "";

function draw() {
  frame = requestAnimationFrame(draw);
  const t = engine.songTime(Number(settings.calibration || 0));
  if (t === null || !session) return;
  const timeline = session.timeline;
  const s = screenAt(timeline, t);
  const r = role();

  let command = "";
  let footwork = "";
  let torso = "";
  if (s.mode === "count") command = s.count.text;
  else if (s.mode === "step") {
    command = s.step.cue?.[r] || "";
    footwork = s.step[r];
    // At L0 and L1 the chest's part is shown under the foot words, in both layers (SPEC 7).
    if (["L0", "L1"].includes(session.levels()[s.step.figure])) torso = s.step.torso_text?.[r] || "";
  } else if (s.mode === "free") command = "FREE";
  else if (s.mode === "rest") command = "REST";
  else if (s.mode === "done") command = "DONE";
  else command = "READY";
  const next = (s.next && s.mode !== "done" && s.next.cue?.[r]) || "";
  const reps = timeline.drill.reps;

  const key = `${s.mode}|${command}|${footwork}|${torso}|${next}|${s.rep}`;
  if (key !== shown) {
    shown = key;
    setCommand(command, s.mode);
    $("footwork").textContent = footwork;
    $("torso-text").textContent = torso;
    $("next-cue").textContent = next;
    $("next").querySelector(".label").hidden = !next;
    $("rep").textContent = `rep ${Math.min(s.rep + 1, reps)} / ${reps}${timeline.drill.half_time ? " · half time" : ""}`;
    $("unverified").hidden = !(s.step && !s.step.verified);
  }

  if (drillStage && $("pocket").hidden) {
    // The picture follows the music, delayed with it by the output latency (songTime).
    const { u, rep } = drillU(timeline, t);
    drillStage.view.update(u, rep); // its own badge is not shown: #unverified says it (SPEC 11)
  }

  // The dots are the count (SPEC 11): those of the phrase passed stay filled, the current one is
  // bright from its beat until the next (its turning bright is what Screen timing is set by). A
  // free span only flashes on the beat and fills nothing.
  const free = s.mode === "free";
  const lit = !free ? s.dot : s.beatTime !== null && t - s.beatTime < 0.15 ? s.dot : -1;
  dots.forEach((d, i) => {
    d.classList.toggle("now", i === lit);
    d.classList.toggle("on", !free && i < s.dot);
  });
  $("dots").classList.toggle("free", free);
}

// ---------- wiring ----------

$("build").addEventListener("change", fillPersonas);
for (const id of ["level", "speed", "role", "calls"]) $(id).addEventListener("change", describePlan);
$("role").addEventListener("change", () => {
  settings.role = $("role").value;
  save();
});
$("calib").addEventListener("input", () => {
  settings.calibration = Number($("calib").value);
  showCalibration();
  save();
});
$("show-lead").addEventListener("change", () => {
  settings.lead = $("show-lead").value;
  save();
  if (cardLead) cardLead();
  drillStage?.view.setShowLead(showLeadFor(["L0", "L1"].includes(settings.level)));
});
$("show-couple").addEventListener("change", () => {
  settings.couple = $("show-couple").checked;
  save();
  if (!settings.couple) {
    drillStage = null;
    $("drill-3d").hidden = true;
  }
});
// ---------- drill packs (SPEC 11) ----------

const STATE_WORDS = {
  ready: "on this device",
  update: "update available",
  missing: "not downloaded",
  gone: "no longer in the pack",
};
let packManifest = null;

/**
 * Ask once more before a source is added, or before a file pack replaces the drills of another
 * pack (SPEC 11): the text and one button, in the page (no browser dialog).
 */
function packConfirm(text, yes) {
  return new Promise((resolve) => {
    $("pack-confirm-text").textContent = text;
    $("pack-confirm-yes").textContent = yes;
    $("pack-confirm").hidden = false;
    const done = (ok) => {
      $("pack-confirm").hidden = true;
      $("pack-confirm-yes").onclick = $("pack-confirm-no").onclick = null;
      resolve(ok);
    };
    $("pack-confirm-yes").onclick = () => done(true);
    $("pack-confirm-no").onclick = () => done(false);
  });
}

/** The source line: the address or the file's name, and when it was last checked. */
async function showSource() {
  const { source } = await packs.deviceState();
  const when = source?.checked ? ` · ${new Date(source.checked).toLocaleString()}` : "";
  $("pack-source").textContent = source?.address
    ? `From ${source.address}${when}`
    : source?.file
      ? `From the file ${source.file}${when}`
      : "";
  $("pack-check").textContent = source?.address ? "Check for new drills" : "Download the drills";
}

/**
 * One row per build: name, track, size, state, and its own button (download, update, delete).
 * `manifest` is the source's, or null to list only what is on the device (a file source, or
 * the computer out of reach).
 */
async function drawPackRows(manifest) {
  const state = await packs.deviceState();
  const rows = manifest
    ? packs.buildStates(manifest, state)
    : Object.entries(state.builds).map(([id, b]) => ({ build: { id, ...b, ...b.entry, size: b.files.reduce((s, f) => s + f.size, 0) }, state: "ready" }));
  const box = $("pack-builds");
  box.replaceChildren();
  for (const { build, state: st } of rows) {
    const seq = build.sequence || build.entry?.sequence;
    const name = figureData.sequences?.[seq]?.name || seq;
    const half = (build.entry || build).half_time ? " · half time" : "";
    const wrong = st !== "missing" && st !== "update" ? packs.mismatch(build, figureData.sequences) : "";
    const row = el("div", "", { class: "pack-row" });
    const label = el("label", "", { class: "check" });
    const tick = el("input", "", { type: "checkbox", "data-id": build.id });
    tick.checked = st === "missing" || st === "update";
    tick.disabled = !manifest || st === "gone";
    const words = wrong ? "made for a different version of the app: rebuild the pack" : STATE_WORDS[st];
    const from = build.from === "partner" ? ` · ${FROM_PARTNER}` : ""; // sent by the partner (SPEC 11)
    label.append(tick, ` ${name}${half} · ${build.title || build.track} · ${packs.mb(build.size)} · ${words}${from}`);
    const action = st === "missing" ? "Download" : st === "update" ? "Update" : "Delete";
    const b = el("button", action, { class: "small" });
    b.disabled = (st === "missing" || st === "update") && !packManifest;
    b.addEventListener("click", () =>
      action === "Delete" ? deletePackBuilds([build.id]) : downloadPack([build.id]),
    );
    row.append(label, b);
    box.append(row);
  }
  $("pack-download").hidden = !manifest || !rows.some((r) => r.state === "missing" || r.state === "update");
  return rows;
}

async function deletePackBuilds(ids) {
  await packs.remove(ids);
  $("pack-status").textContent = "Deleted. Reloading…";
  setTimeout(() => location.reload(), 600);
}

async function showRoom() {
  const r = await packs.room();
  $("pack-room").textContent =
    `Drills on this device: ${r.builds}, ${packs.mb(r.used)}.` +
    (r.quota ? ` Room left for this app: ${packs.mb(r.quota - r.usage)}.` : "") +
    (r.persisted ? "" : " The browser may clear these files if the device runs short of room.");
  $("pack-delete").hidden = !r.builds;
}

async function showPackBuilds(address) {
  $("pack-builds").replaceChildren();
  $("pack-download").hidden = true;
  status("");
  $("pack-status").textContent = "Checking…";
  try {
    packManifest = await packs.readSource(address);
  } catch (err) {
    packManifest = null;
    $("pack-status").textContent = err.message;
    await drawPackRows(null); // what is on the device still works
    return;
  }
  await showSource();
  const rows = await drawPackRows(packManifest);
  const offered = rows.filter((r) => r.state !== "gone").length;
  $("pack-status").textContent = offered
    ? `${offered} builds in the pack. Ticked ones download; files shared between builds come once.`
    : "The pack is empty.";
}

async function downloadPack(only = null) {
  if (!packManifest) return;
  const ids = new Set(only || [...$("pack-builds").querySelectorAll("input:checked")].map((i) => i.dataset.id));
  const chosen = packManifest.builds.filter((b) => ids.has(b.id));
  if (!chosen.length) return;
  $("pack-download").disabled = true;
  try {
    await packs.download(settings.packAddress, chosen, (done, total) => {
      $("pack-status").textContent = `Downloading: ${packs.mb(done)} of ${packs.mb(total)}`;
    });
    $("pack-status").textContent = `${chosen.length} build(s) on this device. Reloading…`;
    setTimeout(() => location.reload(), 600);
  } catch (err) {
    $("pack-status").textContent = `${err.message} What is already here is kept; Download again resumes.`;
  } finally {
    $("pack-download").disabled = false;
  }
}

if (packs.supported()) {
  $("packs").hidden = false;
  $("pack-privacy").textContent = packs.PRIVACY;
  $("pack-address").value = settings.packAddress || "";
  $("packs").addEventListener("toggle", async () => {
    if (!$("packs").open) return;
    await showSource();
    if (!packManifest) await drawPackRows(null);
    if (refusedBuilds.length) {
      $("pack-status").textContent = "Some drills here were made for a different version of the app. Rebuild the pack.";
    }
    showRoom();
  });
  $("pack-check").addEventListener("click", async () => {
    let address;
    try {
      address = packs.cleanAddress($("pack-address").value);
    } catch (err) {
      $("pack-status").textContent = err.message.startsWith("The address") ? err.message : "That is not an address.";
      return;
    }
    // A new source: the privacy text once more, with a single Add button (SPEC 11).
    if (address !== settings.packAddress && !(await packConfirm(packs.PRIVACY, "Add"))) return;
    settings.packAddress = address; // this device only
    $("pack-address").value = address;
    save();
    $("pack-check").disabled = true;
    try {
      await showPackBuilds(address);
      showRoom();
      // One tap: every drill that is new or changed comes down now, as the automatic update
      // would take it (a drill deleted here stays deleted: its row's Download brings it back).
      if (!packManifest) return;
      const wanted = packs.autoPicks(packManifest, await packs.deviceState()).map((b) => b.id);
      if (wanted.length) await downloadPack(wanted);
      else $("pack-status").textContent = "Every drill in the pack is already on this device.";
    } finally {
      $("pack-check").disabled = false;
    }
  });
  $("pack-file").addEventListener("change", async (ev) => {
    const file = ev.target.files[0];
    ev.target.value = "";
    if (!file) return;
    try {
      const pack = await packs.openPackFile(file);
      if (!(await packConfirm(packs.PRIVACY, "Add"))) return;
      if (pack.other) {
        const n = Object.keys((await packs.deviceState()).builds).length;
        const text = `This pack is not the one on this device. Its drills replace the ${n} drill(s) here.`;
        if (!(await packConfirm(text, "Replace"))) return;
      }
      $("pack-status").textContent = "Reading the pack…";
      await packs.importPack(pack, (done, total) => {
        $("pack-status").textContent = `Adding: ${packs.mb(done)} of ${packs.mb(total)}`;
      });
      $("pack-status").textContent = `${pack.manifest.builds.length} build(s) on this device. Reloading…`;
      setTimeout(() => location.reload(), 600);
    } catch (err) {
      $("pack-status").textContent = `${err.message} Nothing half-added is played; adding it again resumes.`;
    }
  });
  $("pack-download").addEventListener("click", () => downloadPack());
  $("pack-delete").addEventListener("click", () => deletePackBuilds(null));
  // The automatic update: on opening and on coming back to the app, quietly. A computer out of
  // reach says nothing (the drills here still play); new drills reload the page once it is on
  // a screen that can be left (never in a drill, the quiz or a rating).
  let lastAuto = 0;
  let autoRunning = false;
  const autoPacks = async () => {
    // Never while a drill plays: an update sweeps the files the old revision used.
    if (autoRunning || Date.now() - lastAuto < 120_000 || placeLink() === null) return;
    autoRunning = true;
    lastAuto = Date.now();
    try {
      const got = await packs.autoUpdate((done, total) => {
        status(`Updating drills from your computer: ${packs.mb(done)} of ${packs.mb(total)}`);
      });
      if (!got.length) return;
      status(`${got.length} drill(s) updated from your computer.`);
      const reloadWhenFree = () => {
        if (placeLink() === null) return setTimeout(reloadWhenFree, 5000);
        history.replaceState(null, "", placeLink() === "#" ? location.pathname : placeLink());
        location.reload();
      };
      reloadWhenFree();
    } catch (err) {
      if ($("packs").open) $("pack-status").textContent = err.message;
      else status("");
    } finally {
      autoRunning = false;
    }
  };
  autoPacks();
  document.addEventListener("visibilitychange", () => document.hidden || autoPacks());
}

// The light 3D mode lives with the 3D view (couple.js), keyed by device, not in the settings.
$("light-3d").checked =
  (new URLSearchParams(location.search).get("light") ?? localStorage.getItem("light3d")) === "1";
$("light-3d").addEventListener("change", async () => {
  const { setLightMode } = await import("./couple.js?v=5b19aa4f358c");
  setLightMode($("light-3d").checked);
  location.reload(); // the 3D view is built once per page
});
$("explain-3d-light").addEventListener("click", () => {
  localStorage.setItem("light3d", "1");
  location.reload();
});
$("check-3d").addEventListener("click", async () => {
  const out = $("check-3d-out");
  try {
    const { check3d } = await import("./couple.js?v=5b19aa4f358c");
    out.textContent = check3d();
  } catch (err) {
    out.textContent = `The 3D code did not load: ${err?.message || err}\n${navigator.userAgent}`;
  }
  $("check-3d-more").hidden = false;
});
// The 3D test: the first figure dancing, with one feature switched on at a time (couple.js).
$("test-3d").addEventListener("click", async () => {
  const out = $("test-3d-out");
  const box = $("test-3d-stage");
  out.hidden = false;
  const first = Object.values(figureData.figures).find((f) => f.anim && f.anim_steps);
  if (!figureData.model || !first) {
    out.textContent = "No figure to test with: figures.json has no motion.";
    return;
  }
  $("test-3d").disabled = true;
  box.hidden = false;
  try {
    const { test3d } = await import("./couple.js?v=5b19aa4f358c");
    const [doc, steps] = await Promise.all([fetchJSON(first.anim), fetchJSON(first.anim_steps)]);
    await test3d(box, `${OUT}${figureData.model}`, decodeAnim(doc), steps.steps, (lines) => {
      out.textContent = lines.join("\n");
    });
  } catch (err) {
    out.textContent += `\nThe test itself failed: ${err?.message || err}`;
  } finally {
    box.hidden = true;
    $("test-3d").disabled = false;
    $("check-3d").click(); // the check again, with what the test noted
  }
});
$("copy-3d").addEventListener("click", async () => {
  const text = `${$("check-3d-out").textContent}\n\n3D test:\n${$("test-3d-out").textContent}`;
  try {
    await navigator.clipboard.writeText(text);
    $("copy-3d").textContent = "Copied";
  } catch {
    $("copy-3d").textContent = "Could not copy: take a screenshot";
  }
  setTimeout(() => ($("copy-3d").textContent = "Copy the results"), 2500);
});
for (const id of ["tick", "pan"]) {
  $(id).addEventListener("change", () => {
    settings[id] = $(id).checked;
    applyAudioOptions();
    save();
  });
}
$("start").addEventListener("click", start);
$("stop").addEventListener("click", () => {
  if (session) session.pending = null;
  if (session?.pair) return session.pair.stop();
  finishRun();
});
$("what").addEventListener("click", what);
$("lock").addEventListener("click", () => {
  $("pocket").hidden = false;
});
{
  // unlock only with a press held for a second: pocket touches are short and random
  let timer = null;
  const pocket = $("pocket");
  const cancel = () => clearTimeout(timer);
  pocket.addEventListener("pointerdown", (ev) => {
    ev.preventDefault();
    cancel();
    timer = setTimeout(() => {
      pocket.hidden = true;
    }, 1000);
  });
  for (const name of ["pointerup", "pointercancel", "pointerleave"]) pocket.addEventListener(name, cancel);
  pocket.addEventListener("contextmenu", (ev) => ev.preventDefault());
}
$("explain-go").addEventListener("click", explainGo);
$("explain-back").addEventListener("click", explainBack);
$("explain-listen").addEventListener("click", () => {
  const fig = figureData.figures[explainFigure];
  const r = cardRole || role();
  const partner = r === "leader" ? "follower_does" : "leader_does";
  engine.playClips(clipUrls(fig, [...cardFields(r), partner]));
});
for (const b of $("explain-role").children) {
  b.addEventListener("click", () => {
    engine.stop();
    cardRole = b.dataset.role;
    showExplain(explainFigure);
  });
}
// Parallel or cross system (the owner, 2026-12-08): everything here is parallel; cross is a
// switch that says so. Not kept between visits: the app always opens on parallel.
const CROSS_NOTE =
  "Cross system is not implemented yet. Every figure and drill here is in parallel system.";
function setSystem(value) {
  const cross = value === "cross";
  $("system").value = value;
  for (const b of $("system-switch").children) b.classList.toggle("on", b.dataset.system === value);
  for (const p of document.querySelectorAll(".cross-note")) {
    p.textContent = CROSS_NOTE;
    p.hidden = !cross;
  }
  $("glossary").hidden = cross;
  $("start").disabled = cross;
}
$("system").addEventListener("change", () => setSystem($("system").value));
for (const b of $("system-switch").children) {
  b.addEventListener("click", () => setSystem(b.dataset.system));
}
setSystem("parallel");
$("open-figures").addEventListener("click", () => showFigures("figures")); // not the click event as the tab
$("figures-back").addEventListener("click", () => {
  describePlan();
  show("setup");
});
for (const b of document.querySelectorAll("#rate-choices button")) {
  b.addEventListener("click", () => {
    if (b.dataset.rating === "Lost") {
      $("rate-choices").hidden = true;
      $("lost").hidden = false;
    } else {
      rate(b.dataset.rating);
    }
  });
}
$("rate-skip").addEventListener("click", () => {
  const pair = session?.pair;
  session = null;
  if (pair) return pair.rated();
  show("setup");
});
$("quiz-answers").replaceChildren(
  ...QUIZ_ANSWERS.map((answer) => {
    const b = el("button", answer.label);
    b.addEventListener("click", () => quizAnswer(answer));
    return b;
  }),
);
$("quiz-skip").addEventListener("click", endQuiz);
$("redo-quiz").addEventListener("click", startQuiz);
$("export").addEventListener("click", () => {
  exportFile("tango-progress.json", progress.exportJSON()).catch((err) => status(`Could not export: ${err.message}`));
});
$("import").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  if (!file) return;
  try {
    progress.importJSON(await file.text());
    status("Progress imported.");
    describePlan();
  } catch (err) {
    status(`Could not import: ${err.message}`);
  }
  ev.target.value = "";
});

restoreSettings();
initSync({ context: () => engine.context(), show });
// Dancing together (SPEC 11; P18 stage B): pairui.js runs the lobby and the shared controls,
// and plays through these.
initPair({
  engine,
  progress,
  settings,
  save,
  show,
  status,
  el,
  option,
  fetchJSON,
  figureName,
  role,
  groups: () => groups,
  figureData: () => figureData,
  session: () => session,
  setSession: (s) => (session = s),
  makeSession,
  nextLearnCard,
  play,
  explainWhat,
  showRating,
  setCommand,
  setWhat,
  clipUrl,
  claimRun,
  stopPlayback,
  finishRun,
  layerFor,
  reloadLibrary: () => loadLibrary({ refresh: true }),
});
loadLibrary();
appVersion().then((v) => {
  if (v) $("version").textContent = `Version ${v}`;
});
// The app crashed or lost its page last time: say so, in full, so a screenshot shows why.
lastExit().then((text) => {
  if (!text) return;
  const box = el("pre", `${text}`, { class: "diag" });
  $("status").before(el("p", "The app stopped unexpectedly last time. What Android said:", { class: "hint" }), box);
});
onBack(backPressed);

/**
 * The Android back button (SPEC 11): back to the screen before; during a run it pauses and asks;
 * on the rating screen and in the pocket lock it does nothing; on the home screen the app goes
 * to the background (false).
 */
function backPressed() {
  if (!$("pocket").hidden || !$("rate").hidden) return true;
  if (pairBack() || syncBack()) return true;
  if (!$("drill").hidden || (!$("explain").hidden && explainMode === "resume")) {
    if (engine.playing && !session?.pending) headsetToggle();
    if (window.confirm("Stop the drill?")) {
      if (!$("explain").hidden) explainBack();
      else finishRun();
    }
    return true;
  }
  if (!$("explain").hidden) {
    explainBack();
    return true;
  }
  if (!$("sequence").hidden) {
    showFigures("sequences");
    return true;
  }
  if (!$("figures").hidden || !$("quiz").hidden) {
    show("setup");
    return true;
  }
  const open = document.querySelector("#setup details[open]");
  if (open) {
    open.open = false;
    return true;
  }
  return false;
}

// ---------- never an out-of-date page ----------
// Nothing is cached. The server fingerprints every file the app shows (`/stamp`); the page
// shows its fingerprint as a watermark and reloads itself, where it stands, as soon as the
// server's differs: after a build, an export, a bake or a code change. Never during a drill,
// the quiz or a rating; there it waits for the next safe screen. Without a server (the
// installed app) there is no stamp and nothing to check.

let loadedStamp = null;
let stampEvery = 2000;
// The published site's page names its own build; the local server's does not (it stamps live).
const pageBuild = document.querySelector('meta[name="build"]')?.content || null;

async function serverStamp() {
  try {
    const r = await fetch(`stamp?t=${Date.now()}`, { cache: "no-store" });
    if (!r.ok) return null;
    const doc = await r.json();
    if (doc.every) stampEvery = doc.every * 1000;
    return doc.stamp;
  } catch {
    return null;
  }
}

/**
 * The site's page against the site's build. A browser may keep the page from an earlier
 * publish: then it is opened again under an address it has never seen (`?build=`), which no
 * cache holds. Twice at most; after that it says so on the page rather than show a mix.
 */
function pageIsCurrent(now) {
  if (!pageBuild || !now || now === pageBuild) return true;
  const key = `reloaded-for-${now}`;
  const tries = Number(sessionStorage.getItem(key) || 0);
  if (tries < 2) {
    sessionStorage.setItem(key, String(tries + 1));
    // Before the link has opened its screen the page is still on the first one: keep the link.
    const here = placeLink();
    const place = here === "#" && location.hash ? location.hash : here || location.hash;
    const query = new URLSearchParams(location.search);
    query.set("build", now);
    location.replace(`${location.pathname}?${query}${place && place !== "#" ? place : ""}`);
    return false;
  }
  $("watermark").textContent = `build ${pageBuild}, but the site is ${now}: reload in a minute`;
  status(`This page is build ${pageBuild} and the site has moved on to ${now}. Reload in a minute.`);
  return false;
}

/** Where the page stands, as a link that reopens it there after the reload. */
function placeLink() {
  if (!$("figures").hidden) return glossaryTab === "sequences" ? "#sequences" : "#figures";
  if (!$("sync").hidden) return "#sync";
  if (!$("sequence").hidden && seqCard) return `#sequence=${encodeURIComponent(seqCard.id)}`;
  if (!$("explain").hidden && explainMode === "card") {
    return `#card=${encodeURIComponent(explainFigure)}&role=${cardRole || role()}`;
  }
  return $("setup").hidden ? null : "#";
}

async function reloadIfStale() {
  if (!loadedStamp) return;
  const now = await serverStamp();
  if (!now || now === loadedStamp) return;
  if (pageBuild) {
    if (placeLink() !== null) pageIsCurrent(now); // in a drill, the quiz or a rating: wait
    return;
  }
  $("watermark").textContent = `build ${loadedStamp} · ${now} on the server`;
  const place = placeLink();
  if (place === null) return; // in a drill, the quiz or a rating: wait
  history.replaceState(null, "", place === "#" ? location.pathname : place);
  location.reload();
}

(async () => {
  // A service worker from before the cache was removed: take it and its caches away.
  for (const reg of (await navigator.serviceWorker?.getRegistrations?.()) || []) await reg.unregister();
  for (const key of (await globalThis.caches?.keys?.()) || []) await caches.delete(key);
  if (isApp) return; // every file is inside the app: there is no server and no stamp
  loadedStamp = await serverStamp();
  if (pageBuild && !pageIsCurrent(loadedStamp)) return;
  if (pageBuild) loadedStamp = pageBuild;
  $("watermark").textContent = loadedStamp ? `build ${loadedStamp}` : "";
  if (!loadedStamp) return;
  setInterval(reloadIfStale, stampEvery);
  document.addEventListener("visibilitychange", () => document.hidden || reloadIfStale());
})();
