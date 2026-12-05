// Tango Sergeant app shell: pick a built drill, play it with Web Audio, show the step on the count.

import { Engine } from "./engine.js";
import { screenAt } from "./plan.js";

const OUT = "out/";
const $ = (id) => document.getElementById(id);
const engine = new Engine();
const settings = JSON.parse(localStorage.getItem("settings") || "{}");
let library = { builds: [] };
let timeline = null;
let wakeLock = null;
let frame = 0;

function save() {
  localStorage.setItem("settings", JSON.stringify(settings));
}

function option(value, label) {
  const o = document.createElement("option");
  o.value = value;
  o.textContent = label;
  return o;
}

function status(text) {
  $("status").textContent = text;
}

async function loadLibrary() {
  try {
    const r = await fetch(`${OUT}library.json`, { cache: "no-cache" });
    library = await r.json();
  } catch {
    status("No drills found. Build one with `tango build`, then reload.");
    return;
  }
  const select = $("build");
  select.replaceChildren(
    ...library.builds.map((b) =>
      option(
        b.id,
        `${b.sequence} · ${b.title || b.track} · ${b.tempo.toFixed(0)}/min${b.half_time ? " · half time" : ""}`,
      ),
    ),
  );
  if (!library.builds.length) status("No drills built yet: run `tango build`, then reload.");
  if (settings.build && library.builds.some((b) => b.id === settings.build)) {
    select.value = settings.build;
  }
  fillPersonas();
}

function currentBuild() {
  return library.builds.find((b) => b.id === $("build").value);
}

function fillPersonas() {
  const b = currentBuild();
  const select = $("persona");
  select.replaceChildren(...(b ? b.personas : []).map((p) => option(p, p[0].toUpperCase() + p.slice(1))));
  if (b && b.personas.includes(settings.persona)) select.value = settings.persona;
}

function restoreSettings() {
  $("level").value = settings.level || "L1";
  $("role").value = settings.role || "leader";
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

async function start() {
  const build = currentBuild();
  if (!build) return;
  Object.assign(settings, {
    build: build.id,
    persona: $("persona").value,
    level: $("level").value,
    role: $("role").value,
  });
  save();
  $("start").disabled = true;
  try {
    engine.context(); // create inside the tap so audio is allowed to start
    status("Loading…");
    const r = await fetch(`${OUT}${build.timeline}`, { cache: "no-cache" });
    timeline = await r.json();
    const loaded = await engine.load(
      build,
      timeline,
      settings.persona,
      settings.level,
      OUT,
      (f) => status(`Loading… ${Math.round(f * 100)}%`),
      settings.role,
    );
    status("");
    $("setup").hidden = true;
    $("drill").hidden = false;
    await keepAwake();
    await engine.play(loaded, timeline);
    engine.onEnded = finish;
    frame = requestAnimationFrame(draw);
  } catch (err) {
    status(`Could not start: ${err.message}`);
  } finally {
    $("start").disabled = false;
  }
}

function finish() {
  engine.stop();
  cancelAnimationFrame(frame);
  if (wakeLock) wakeLock.release().catch(() => {});
  wakeLock = null;
  $("drill").hidden = true;
  $("setup").hidden = false;
}

const dots = [...document.querySelectorAll("#dots span")];
let shown = "";

function draw() {
  frame = requestAnimationFrame(draw);
  const t = engine.songTime(Number(settings.calibration || 0));
  if (t === null) return;
  const s = screenAt(timeline, t);
  const role = settings.role || "leader"; // settings saved before roles existed

  let command = "";
  let footwork = "";
  let cls = s.mode;
  if (s.mode === "count") command = s.count.text;
  else if (s.mode === "step") {
    command = s.step.cue[role];
    footwork = s.step[role];
  } else if (s.mode === "free") command = "FREE";
  else if (s.mode === "rest") command = "REST";
  else if (s.mode === "done") command = "DONE";
  else command = "READY";
  const next = s.next && s.mode !== "done" ? `next: ${s.next.cue[role]}` : "";
  const reps = timeline.drill.reps;

  const key = `${cls}|${command}|${footwork}|${next}|${s.rep}`;
  if (key !== shown) {
    shown = key;
    const el = $("command");
    el.textContent = command;
    el.className = cls;
    $("footwork").textContent = footwork;
    $("next").textContent = next;
    $("rep").textContent = `rep ${Math.min(s.rep + 1, reps)} / ${reps}`;
    $("unverified").hidden = !(s.step && !s.step.verified);
  }

  const lit = s.beatTime !== null && t - s.beatTime < 0.15 ? s.dot : -1;
  dots.forEach((d, i) => d.classList.toggle("now", i === lit));
  $("dots").classList.toggle("free", s.mode === "free");
}

$("build").addEventListener("change", fillPersonas);
$("calib").addEventListener("input", () => {
  settings.calibration = Number($("calib").value);
  showCalibration();
  save();
});
$("start").addEventListener("click", start);
$("stop").addEventListener("click", finish);

restoreSettings();
loadLibrary();

if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("sw.js").catch(() => {});
}
