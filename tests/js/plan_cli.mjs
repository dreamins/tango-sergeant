// Print the app's cue plan and screen states for a timeline, for tests/test_app.py.
// Usage: node plan_cli.mjs <timeline.json> <persona> <level> [t1 t2 ...]
import { readFileSync } from "node:fs";
import { planCues, screenAt, tickTimes } from "../../app/plan.js";

const [file, persona, levelArg, ...times] = process.argv.slice(2);
// "<level>@<role>[@<layer>]" selects the role (default leader) and the layer (default steps)
const [levelPart, role = "leader", layer = "steps"] = levelArg.split("@");
const level = levelPart.startsWith("{") ? JSON.parse(levelPart) : levelPart;
const timeline = JSON.parse(readFileSync(file, "utf8"));
const screens = times.map(Number).map((t) => {
  const s = screenAt(timeline, t);
  return {
    t,
    mode: s.mode,
    step: s.step ? s.step.index : null,
    count: s.count ? s.count.text : null,
    dot: s.dot,
    rep: s.rep,
  };
});
process.stdout.write(
  JSON.stringify({ cues: planCues(timeline, persona, level, 0, role, layer), screens, ticks: tickTimes(timeline, level, role) }),
);
