import assert from "node:assert/strict";
import { test } from "node:test";
import {
  fold,
  forPhone,
  message,
  newSession,
  PARTNER_ASKED,
  PARTNER_LEARNING,
  receive,
  WAITING,
} from "../../app/pairsession.js";

function rng(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function permutations(items) {
  if (items.length <= 1) return [items];
  return items.flatMap((x, i) =>
    permutations([...items.slice(0, i), ...items.slice(i + 1)]).map((p) => [x, ...p]),
  );
}

const play = (messages, session = newSession()) => messages.reduce(receive, session);

// Paired, a drill chosen, both ready, started at 10 s: the run's count-in is at 13 s.
const T0 = 10_000;
const setup = [
  message("host", 1, 1000, "role", { role: "leader" }),
  message("host", 2, 2000, "drill", { drill: "seq1", track: "t1", reps: 3 }),
  message("host", 3, 5000, "ready", { ready: true }),
  message("joiner", 1, 5500, "ready", { ready: true }),
  message("host", 4, T0, "start", { at: T0 + 3000 }),
];

test("any order of a pause, a resume and a WHAT? from the two phones ends in one state", () => {
  // Every sender of each of the three (8 ways), presses within one second of each other in
  // several seeded orders and with ties, and every order of arrival on each phone (6 x 6).
  const r = rng(1);
  let cases = 0;
  for (let senders = 0; senders < 8; senders++) {
    for (let trial = 0; trial < 6; trial++) {
      const from = (i) => ((senders >> i) & 1 ? "joiner" : "host");
      const base = T0 + 20_000;
      const sent =
        trial === 0 ? [base, base, base] : [0, 1, 2].map(() => base + Math.round(1000 * r()));
      const seq = { host: 10, joiner: 10 };
      const next = (p) => ++seq[p];
      const presses = [
        message(from(0), next(from(0)), sent[0], "pause"),
        message(from(1), next(from(1)), sent[1], "resume", { at: sent[1] + 2500 }),
        message(from(2), next(from(2)), sent[2], "what", { figure: "ocho", at: sent[2] + 4000 }),
      ];
      const started = play(setup);
      const expected = fold([...setup, ...presses]);
      for (const onHost of permutations(presses)) {
        const host = play(onHost, started);
        for (const onJoiner of permutations(presses)) {
          const joiner = play([...onJoiner, onJoiner[0]], started); // one arrives twice
          assert.deepEqual(joiner.state, host.state);
          assert.deepEqual(joiner.log, host.log);
          cases++;
        }
        assert.deepEqual(host.state, expected);
      }
    }
  }
  assert.equal(cases, 8 * 6 * 36);
});

test("a start waits for both phones, and is at least 3 s ahead", () => {
  const early = play([...setup.slice(0, 3), message("host", 4, T0, "start", { at: T0 + 100 })]);
  assert.equal(early.state.phase, "setup"); // the joiner was not ready
  const s = play([...setup.slice(0, 4), message("host", 4, T0, "start", { at: T0 + 100 })]);
  assert.equal(s.state.phase, "running");
  assert.equal(s.state.at, T0 + 3000);
  assert.deepEqual(s.state.roles, { host: "leader", joiner: "follower" });
  // A ready pressed after the start, though it arrived first, does not let that start through.
  const late = play([
    ...setup.slice(0, 3),
    message("joiner", 1, T0 + 1, "ready", { ready: true }),
    message("host", 4, T0, "start", { at: T0 + 3000 }),
  ]);
  assert.equal(late.state.phase, "setup");
});

test("pause stops both; resume restarts the repetition at least 2 s ahead", () => {
  const paused = play([...setup, message("joiner", 2, 20_000, "pause")]);
  assert.equal(paused.state.phase, "paused");
  assert.equal(paused.state.pausedAt, 20_000);
  const resumed = receive(paused, message("host", 5, 25_000, "resume", { at: 25_500 }));
  assert.equal(resumed.state.phase, "running");
  assert.equal(resumed.state.at, 27_000);
});

test("a pause pressed after a resume, before its restart, leaves both paused", () => {
  const s = play([
    ...setup,
    message("host", 5, 20_000, "pause"),
    message("host", 6, 21_000, "resume", { at: 23_000 }),
    message("joiner", 2, 21_500, "pause"),
  ]);
  assert.equal(s.state.phase, "paused");
});

test("WHAT? belongs to the dancer who pressed: only that phone drops a level", () => {
  const s = play([
    ...setup,
    message("joiner", 2, 20_000, "what", { figure: "cruzada", at: 26_000 }),
  ]);
  assert.equal(s.state.phase, "running");
  assert.equal(s.state.speed, "half");
  assert.equal(s.state.at, 26_000);
  const joiner = forPhone(s.state, "joiner", 21_000);
  const host = forPhone(s.state, "host", 21_000);
  assert.deepEqual(joiner.drops, ["cruzada"]);
  assert.equal(joiner.explain, "cruzada");
  assert.equal(joiner.notice, "");
  assert.deepEqual(host.drops, []);
  assert.equal(host.explain, null);
  assert.equal(host.notice, PARTNER_ASKED);
  assert.equal(forPhone(s.state, "host", 26_000).notice, ""); // the restart has come
  // A WHAT? while paused restarts both at half time too.
  const fromPause = play([
    ...setup,
    message("host", 5, 20_000, "pause"),
    message("host", 6, 22_000, "what", { figure: "ocho", at: 22_100 }),
  ]);
  assert.equal(fromPause.state.phase, "running");
  assert.equal(fromPause.state.at, 24_000);
  assert.deepEqual(fromPause.state.drops, { host: ["ocho"], joiner: [] });
});

test("the pair's speed is half when either dancer's stage is half", () => {
  const half = play([
    message("joiner", 0, 500, "speed", { stage: "half" }),
    message("host", 0, 600, "speed", { stage: "normal" }),
    ...setup,
  ]);
  assert.equal(half.state.speed, "half");
  assert.equal(play(setup).state.speed, "normal");
});

test("stop on either phone ends the run on both; each rates, then the next can start", () => {
  let s = play([...setup, message("joiner", 2, 30_000, "stop")]);
  assert.equal(s.state.phase, "rating");
  s = receive(s, message("host", 5, 31_000, "rated"));
  assert.equal(forPhone(s.state, "host").notice, WAITING);
  assert.equal(forPhone(s.state, "joiner").notice, "");
  s = receive(s, message("joiner", 3, 32_000, "rated"));
  assert.equal(s.state.phase, "setup");
  assert.deepEqual(s.state.ready, { host: false, joiner: false });
  s = play(
    [
      message("host", 6, 33_000, "ready", { ready: true }),
      message("joiner", 4, 33_000, "ready", { ready: true }),
      message("joiner", 5, 34_000, "start", { at: 37_000 }),
    ],
    s,
  );
  assert.equal(s.state.phase, "running");
  assert.equal(s.state.runs, 2);
});

test("roles swap on both phones, between runs only", () => {
  const swapped = play([...setup.slice(0, 1), message("joiner", 0, 1500, "swap")]);
  assert.deepEqual(swapped.state.roles, { host: "follower", joiner: "leader" });
  const running = play([...setup, message("joiner", 2, 20_000, "swap")]);
  assert.deepEqual(running.state.roles, { host: "leader", joiner: "follower" });
  assert.equal(forPhone(running.state, "joiner").role, "follower");
});

test("a dancer on a Learn card holds the start, and the partner is told", () => {
  const s = play([...setup.slice(0, 4), message("joiner", 2, 6000, "learning", { learning: true })]);
  assert.equal(forPhone(s.state, "host").notice, PARTNER_LEARNING);
  assert.equal(receive(s, setup[4]).state.phase, "setup");
  const done = play([message("joiner", 3, 7000, "learning", { learning: false }), setup[4]], s);
  assert.equal(done.state.phase, "running");
});

test("invalid messages and the joiner's drill choice change nothing", () => {
  const s = play(setup);
  for (const bad of [
    null,
    { from: "third", seq: 1, sent: 1, type: "pause" },
    { from: "host", seq: 1.5, sent: 1, type: "pause" },
    { from: "host", seq: 99, sent: Number.NaN, type: "pause" },
    { from: "host", seq: 99, sent: 1, type: "dance" },
  ]) {
    assert.equal(receive(s, bad), s);
  }
  const joinerDrill = play([message("joiner", 0, 1500, "drill", { drill: "seq2" })]);
  assert.equal(joinerDrill.state.drill, null);
});
