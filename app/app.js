// Tango Sergeant app shell: pick a drill, play it with Web Audio, show the step on the count;
// levels per figure, first-run quiz, WHAT?, figures and explanations (SPEC sections 7 and 10).

import { Engine } from "./engine.js";
import { screenAt } from "./plan.js";
import { LEVELS, Progress, QUIZ_ANSWERS, RATINGS } from "./progress.js";
import {
  chooseBuild,
  drillFigures,
  figureAt,
  groupBuilds,
  isWeak,
  levelsFor,
  pauseAt,
  ratingFigures,
  resumeTime,
} from "./session.js";

const OUT = "out/";
const PRE_RESUME = 2.0; // seconds of drill before the figure when resuming after WHAT?
const $ = (id) => document.getElementById(id);
const engine = new Engine();
const progress = new Progress();
const settings = loadSettings();
let groups = [];
let figureData = { figures: {}, sequences: {} };
let wakeLock = null;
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
  window.scrollTo(0, 0);
}

const role = () => settings.role || "leader"; // settings saved before roles existed
const figureName = (id) => figureData.figures[id]?.name || id;

async function fetchJSON(path) {
  const r = await fetch(`${OUT}${path}`, { cache: "no-cache" });
  if (!r.ok) throw new Error(`${r.status} for ${path}`);
  return r.json();
}

// ---------- setup ----------

async function loadLibrary() {
  try {
    groups = groupBuilds((await fetchJSON("library.json")).builds);
  } catch {
    status("No drills found. Build one with `tango build`, then reload.");
    return;
  }
  try {
    figureData = await fetchJSON("figures.json");
  } catch {
    status("No figures.json: run `tango export`. Levels and explanations are unavailable.");
  }
  $("build").replaceChildren(
    ...groups.map((g) => {
      const speeds = [g.normal && "normal", g.half && "half time"].filter(Boolean).join(" + ");
      const name = figureData.sequences?.[g.sequence]?.name || g.sequence;
      return option(g.id, `${name} · ${g.title || g.track} · ${g.tempo.toFixed(0)}/min · ${speeds}`);
    }),
  );
  if (!groups.length) status("No drills built yet: run `tango build`, then reload.");
  if (groups.some((g) => g.id === settings.group)) $("build").value = settings.group;
  fillPersonas();
  if (!progress.data.quizDone && Object.keys(figureData.figures).length) startQuiz();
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

/** One line under the setup form: what Start will do. */
function describePlan() {
  const g = currentGroup();
  if (!g) return ($("plan").textContent = "");
  const figures = groupFigures(g);
  const levels = levelsFor($("level").value, figures, progress);
  const build = chooseBuild(g, $("speed").value, levels);
  const weak = figures.filter((f) => isWeak(levels[f]));
  const learn = figures.filter((f) => levels[f] === "L0");
  const parts = [build?.half_time ? "Half time" : "Normal speed"];
  if (weak.length) parts.push(`every step called in ${weak.map(figureName).join(", ")}`);
  if (learn.length) parts.push(`new to you: ${learn.map(figureName).join(", ")} (open Figures to learn them)`);
  $("plan").textContent = `${parts.join(" · ")}.`;
}

function restoreSettings() {
  $("level").value = settings.level && [...$("level").options].some((o) => o.value === settings.level)
    ? settings.level
    : "mine";
  $("speed").value = settings.speed || "auto";
  $("role").value = role();
  $("calib").value = settings.calibration ?? 0;
  showCalibration();
}

function showCalibration() {
  const v = Number($("calib").value);
  $("calib-out").textContent = `${v > 0 ? "+" : ""}${v} ms`;
}

async function keepAwake() {
  try {
    if ("wakeLock" in navigator) wakeLock = await navigator.wakeLock.request("screen");
  } catch {
    /* not granted (e.g. battery saver); the drill still runs */
  }
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && engine.playing) keepAwake();
});

// ---------- headset: a silent looping <audio> owns the media session ----------

let keepAlive = null;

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

function claimMediaSession(title) {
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
  const handlers = {
    nexttrack: () => headsetWhat(),
    play: () => keepAlive.play().catch(() => {}),
    pause: () => {}, // a stray press must not silently break the session
  };
  for (const [action, fn] of Object.entries(handlers)) {
    try {
      navigator.mediaSession.setActionHandler(action, fn);
    } catch {
      /* action not supported */
    }
  }
}

function releaseMediaSession() {
  if (keepAlive) keepAlive.pause();
}

function headsetWhat() {
  if (!$("drill").hidden) what();
  else if (!$("explain").hidden && session) resume();
}

// ---------- playing ----------

/** Load and start `build` for the current session, from song time `from` (null: the start). */
async function play(build, from = null) {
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
  );
  status(persona === settings.persona ? "" : `${settings.persona} cannot keep up here: ${persona} speaks.`);
  Object.assign(session, { build, timeline, pending: null });
  show("drill");
  $("what").textContent = "WHAT?";
  await keepAwake();
  engine.onEnded = finishRun;
  await engine.play(loaded, timeline, from);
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
    role: $("role").value,
  });
  save();
  $("start").disabled = true;
  try {
    engine.context(); // create inside the tap so audio is allowed to start
    claimMediaSession(figureData.sequences?.[g.sequence]?.name || g.sequence);
    const first = g.normal || g.half;
    const firstTimeline = await fetchJSON(first.timeline);
    const figures = drillFigures(firstTimeline);
    session = {
      group: g,
      figures,
      overrides: {}, // WHAT? changes when a fixed level is chosen for all figures
      levels() {
        return { ...levelsFor(settings.level, this.figures, progress), ...this.overrides };
      },
      build: first,
      timeline: firstTimeline,
      pending: null,
    };
    await play(chooseBuild(g, settings.speed, session.levels()));
  } catch (err) {
    status(`Could not start: ${err.message}`);
    show("setup");
  } finally {
    $("start").disabled = false;
  }
}

function stopPlayback() {
  engine.stop();
  cancelAnimationFrame(frame);
  if (wakeLock) wakeLock.release().catch(() => {});
  wakeLock = null;
}

function finishRun() {
  stopPlayback();
  releaseMediaSession();
  if (!session) return show("setup");
  showRating();
}

// ---------- WHAT? ----------

function what() {
  if (!session || !engine.playing) return;
  if (session.pending) {
    session.pending.presses += 1; // a second press: back to L0 (learn it again)
    $("what").textContent = `${figureName(session.pending.figure)}: learn it again`;
    return;
  }
  const t = engine.songTime(Number(settings.calibration || 0));
  const found = t === null ? null : figureAt(session.timeline, t);
  if (!found) return;
  const at = pauseAt(session.timeline, t) ?? t;
  session.pending = { figure: found.figure, start: found.start, presses: 1 };
  $("what").textContent = `${figureName(found.figure)}: pausing after this phrase`;
  engine.stopAt(at).then((stopped) => {
    if (stopped && session?.pending) explainWhat();
  });
}

function explainWhat() {
  stopPlayback();
  const { figure, presses } = session.pending;
  const now = progress.level(figure);
  const target = presses >= 2 ? "L0" : isWeak(now) ? now : "L1";
  progress.setLevel(figure, target);
  session.overrides[figure] = target;
  showExplain(figure, {
    why: presses >= 2 ? "Back to basics:" : "You asked WHAT? on",
    resume: true,
  });
}

async function resume() {
  if (!session?.pending) return;
  engine.stop();
  const { start: occurrence } = session.pending;
  const build = chooseBuild(session.group, settings.speed, session.levels());
  try {
    const timeline = build === session.build ? session.timeline : await fetchJSON(build.timeline);
    session.timeline = timeline;
    session.build = build;
    const t = resumeTime(timeline, occurrence);
    claimMediaSession(figureData.sequences?.[session.group.sequence]?.name || session.group.sequence);
    await play(build, t === null ? null : Math.max(0, t - PRE_RESUME));
  } catch (err) {
    status(`Could not resume: ${err.message}`);
    show("setup");
  }
}

// ---------- explanations ----------

const EXPLAIN = {
  what: "What it is",
  leader_does: "Leader",
  follower_does: "Follower",
  how_to_lead: "How to lead it",
  common_mistakes: "Common mistakes",
  how_to_remember_direction: "Remembering the direction",
};

/** The explanation paragraphs for the dancer's role, in speaking order. */
function explainFields() {
  const skip = role() === "leader" ? [] : ["how_to_lead"];
  return Object.keys(EXPLAIN).filter((k) => !skip.includes(k));
}

function showExplain(figure, { why = "", resume: canResume = false } = {}) {
  const fig = figureData.figures[figure];
  $("explain-why").textContent = why;
  $("explain-name").textContent = figureName(figure);
  $("explain-level").textContent = `Your level: ${progress.level(figure)}`;
  const text = $("explain-text");
  text.replaceChildren();
  const fields = fig ? explainFields().filter((k) => (fig.explain?.[k] || "").trim()) : [];
  for (const k of fields) {
    text.append(el("h3", EXPLAIN[k]), el("p", fig.explain[k]));
  }
  if (!fig) text.append(el("p", "No explanation exported for this figure yet (run `tango export`)."));
  $("explain-steps").replaceChildren(
    ...(fig?.steps || []).map((s) => el("li", `${s.count === "Q" ? "quick" : "slow"} · ${s[role()]}`)),
  );
  $("explain-unverified").hidden = !fig || fig.verified;
  $("explain-go").hidden = !canResume;
  $("explain-back").textContent = canResume ? "Stop the drill" : "Back";
  show("explain");
  const urls = fields.map((k) => fig.explain_clips?.[k]).filter(Boolean).map((c) => `${OUT}voice/${c.file}`);
  if (urls.length) {
    engine.playClips(urls).then((finished) => {
      // eyes-free: carry on by itself once the explanation has been heard
      if (finished && canResume && !$("explain").hidden) resume();
    });
  }
}

// ---------- rating after a run ----------

function showRating() {
  $("lost").hidden = true;
  $("rate-result").textContent = "";
  $("rate-choices").hidden = false;
  $("lost-choices").replaceChildren(
    ...session.figures.map((f) => {
      const b = el("button", figureName(f));
      b.addEventListener("click", () => rate("Lost", f));
      return b;
    }),
    (() => {
      const b = el("button", "All over the place");
      b.addEventListener("click", () => rate("Lost", null));
      return b;
    })(),
  );
  show("rate");
}

function rate(rating, lostIn = null) {
  if (!RATINGS.includes(rating)) return;
  if (rating === "Lost" && lostIn === undefined) return;
  const changes = progress.rate({
    sequence: session.group.sequence,
    track: session.group.track,
    tempo: session.group.tempo,
    figures: ratingFigures(rating, session.figures, lostIn),
    rating,
  });
  const lines = changes.map((c) => `${figureName(c.figure)}: ${c.from} → ${c.to}`);
  $("rate-result").textContent = lines.length ? lines.join(" · ") : "Saved.";
  $("rate-choices").hidden = true;
  $("lost").hidden = true;
  setTimeout(() => {
    session = null;
    describePlan();
    show("setup");
  }, 1800);
}

// ---------- first-run quiz ----------

let quiz = null;

function startQuiz() {
  quiz = { ids: Object.keys(figureData.figures), i: 0 };
  show("quiz");
  quizStep();
}

function quizStep() {
  if (quiz.i >= quiz.ids.length) return endQuiz();
  const fig = figureData.figures[quiz.ids[quiz.i]];
  $("quiz-count").textContent = `Figure ${quiz.i + 1} of ${quiz.ids.length}`;
  $("quiz-name").textContent = fig.name;
  $("quiz-steps").textContent = fig.steps.map((s) => s[role()]).join(" · ");
}

function endQuiz() {
  progress.data.quizDone = true;
  progress.save();
  quiz = null;
  describePlan();
  show("setup");
}

// ---------- figures and levels ----------

function showFigures() {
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
  if (s.mode === "count") command = s.count.text;
  else if (s.mode === "step") {
    command = s.step.cue[r];
    footwork = s.step[r];
  } else if (s.mode === "free") command = "FREE";
  else if (s.mode === "rest") command = "REST";
  else if (s.mode === "done") command = "DONE";
  else command = "READY";
  const next = s.next && s.mode !== "done" ? `next: ${s.next.cue[r]}` : "";
  const reps = timeline.drill.reps;

  const key = `${s.mode}|${command}|${footwork}|${next}|${s.rep}`;
  if (key !== shown) {
    shown = key;
    const c = $("command");
    c.textContent = command;
    c.className = s.mode;
    $("footwork").textContent = footwork;
    $("next").textContent = next;
    $("rep").textContent = `rep ${Math.min(s.rep + 1, reps)} / ${reps}${timeline.drill.half_time ? " · half time" : ""}`;
    $("unverified").hidden = !(s.step && !s.step.verified);
  }

  const lit = s.beatTime !== null && t - s.beatTime < 0.15 ? s.dot : -1;
  dots.forEach((d, i) => d.classList.toggle("now", i === lit));
  $("dots").classList.toggle("free", s.mode === "free");
}

// ---------- wiring ----------

$("build").addEventListener("change", fillPersonas);
for (const id of ["level", "speed", "role"]) $(id).addEventListener("change", describePlan);
$("role").addEventListener("change", () => {
  settings.role = $("role").value;
  save();
});
$("calib").addEventListener("input", () => {
  settings.calibration = Number($("calib").value);
  showCalibration();
  save();
});
$("start").addEventListener("click", start);
$("stop").addEventListener("click", () => {
  if (session) session.pending = null;
  finishRun();
});
$("what").addEventListener("click", what);
$("explain-go").addEventListener("click", resume);
$("explain-back").addEventListener("click", () => {
  engine.stop();
  if (session && !$("explain-go").hidden) {
    session.pending = null;
    releaseMediaSession();
    showRating();
  } else {
    show(session ? "rate" : "figures");
  }
});
$("open-figures").addEventListener("click", showFigures);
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
  session = null;
  show("setup");
});
$("quiz-answers").replaceChildren(
  ...QUIZ_ANSWERS.map(({ label, level }) => {
    const b = el("button", label);
    b.addEventListener("click", () => {
      progress.setLevel(quiz.ids[quiz.i], level);
      quiz.i += 1;
      quizStep();
    });
    return b;
  }),
);
$("quiz-skip").addEventListener("click", endQuiz);
$("redo-quiz").addEventListener("click", () => {
  if (Object.keys(figureData.figures).length) startQuiz();
});
$("export").addEventListener("click", () => {
  const url = URL.createObjectURL(new Blob([progress.exportJSON()], { type: "application/json" }));
  const a = el("a", "", { href: url, download: "tango-progress.json" });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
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
loadLibrary();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
