// The shared state of two paired phones (SPEC section 11, "Two phones in sync": roles, speed,
// shared controls, ratings; P18 item 7). DOM-free, no socket: the link (item 3) carries the
// messages, and this module says what they add up to.
//
// Either phone may press start, pause, resume, WHAT? or stop, and the two presses can cross on
// the link, so the phones see the same messages in different orders. The state is therefore not
// built in the order messages arrive but folded from all of them sorted by the shared-clock
// instant they were pressed (then by phone and its own count): two phones holding the same
// messages hold the same state, whatever order they came in, and a message seen twice counts
// once. A press is judged against the state it was pressed in by that order, so a pause pressed
// after a resume (before the restart has come) leaves both paused, and a resume pressed after
// that restarts both.
//
// A message: { from: "host" | "joiner", seq: that phone's count, sent: the shared-clock instant
// it was pressed (ms), type, ...fields }. Types:
//   role   { role: "leader" | "follower" }  the sender's role; the partner gets the other
//   swap   {}                               both roles swap (between runs only)
//   drill  { drill, track, reps }           the host's choice for the next run
//   speed  { stage: "normal" | "half" }     the sender's speed stage for the drill
//   ready  { ready: bool }                  the sender has loaded and decoded its audio
//   learning { learning: bool }             the sender is on a Learn card
//   start  { at }                           both ready: the run starts at `at`, 3 s ahead or more
//   pause  { rep }                          both stop together; `rep` is the repetition playing
//                                           at the press (the sender reads it off the shared
//                                           timeline), the one a resume restarts
//   resume { at }                           both restart that repetition from its count-in at `at`
//   what   { figure, at, rep }              the sender's WHAT?: it drops `figure` a level, the
//                                           partner waits, both restart repetition `rep` at half
//                                           time at `at`
//   stop   {}                               the run ends on both (also sent when it plays out)
//   rated  {}                               the sender has rated the run
//
// Levels, layers and personas never cross the link (SPEC: "No progress crosses the link"): the
// state names which figures each phone drops a level by WHAT?, and only that phone applies it.

export const PHONES = ["host", "joiner"];
export const START_LEAD_MS = 3000;
export const RESUME_LEAD_MS = 2000;
export const PARTNER_ASKED = "Partner asked. Wait.";
export const PARTNER_LEARNING = "Partner is learning";
export const WAITING = "Waiting for your partner";

const TYPES = new Set([
  "role",
  "swap",
  "drill",
  "speed",
  "ready",
  "learning",
  "start",
  "pause",
  "resume",
  "what",
  "stop",
  "rated",
]);
const ROLES = ["leader", "follower"];

export const partnerOf = (phone) => (phone === "host" ? "joiner" : "host");
const both = (value) => ({ host: value, joiner: value });

export function initialState() {
  return {
    phase: "setup", // setup | running | paused | rating
    roles: both(null),
    drill: null, // { drill, track, reps }
    stages: both("normal"),
    ready: both(false),
    learning: both(false),
    rated: both(false),
    runs: 0,
    speed: "normal", // the pair's, fixed when a run starts; WHAT? makes it half
    at: null, // the shared instant the current start or restart's count-in begins
    rep: 0, // the repetition the current start or restart plays from
    pausedAt: null,
    what: null, // { by, figure } of the last WHAT? until the next resume or start
    drops: { host: [], joiner: [] }, // figures each phone drops a level, in order
  };
}

export function newSession() {
  return { log: [], state: initialState() };
}

/** A message from `from`, pressed at shared-clock `sent` ms. */
export function message(from, seq, sent, type, fields = {}) {
  return { ...fields, from, seq, sent, type };
}

const keyOf = (m) => `${m.from}:${m.seq}`;

function order(a, b) {
  return a.sent - b.sent || PHONES.indexOf(a.from) - PHONES.indexOf(b.from) || a.seq - b.seq;
}

function valid(m) {
  return (
    m !== null &&
    typeof m === "object" &&
    PHONES.includes(m.from) &&
    Number.isInteger(m.seq) &&
    Number.isFinite(m.sent) &&
    TYPES.has(m.type)
  );
}

const later = (at, sent, lead) => Math.max(Number.isFinite(at) ? at : 0, sent + lead);

function apply(s, m) {
  const partner = partnerOf(m.from);
  const between = s.phase === "setup";
  switch (m.type) {
    case "role":
      if (between && ROLES.includes(m.role)) {
        s.roles[m.from] = m.role;
        s.roles[partner] = ROLES.find((r) => r !== m.role);
      }
      break;
    case "swap":
      if (between && s.roles.host) {
        s.roles = { host: s.roles.joiner, joiner: s.roles.host };
      }
      break;
    case "drill":
      if (between && m.from === "host" && m.drill) {
        s.drill = { drill: m.drill, track: m.track ?? null, reps: m.reps ?? null };
        s.ready = both(false);
      }
      break;
    case "speed":
      if (m.stage === "normal" || m.stage === "half") s.stages[m.from] = m.stage;
      break;
    case "ready":
      if (between) s.ready[m.from] = Boolean(m.ready);
      break;
    case "learning":
      s.learning[m.from] = Boolean(m.learning);
      break;
    case "start":
      if (
        between &&
        s.drill &&
        s.roles.host &&
        s.ready.host &&
        s.ready.joiner &&
        !s.learning.host &&
        !s.learning.joiner
      ) {
        s.phase = "running";
        s.runs += 1;
        s.speed = s.stages.host === "half" || s.stages.joiner === "half" ? "half" : "normal";
        s.at = later(m.at, m.sent, START_LEAD_MS);
        s.rep = 0;
        s.pausedAt = null;
        s.what = null;
        s.rated = both(false);
      }
      break;
    case "pause":
      if (s.phase === "running") {
        s.phase = "paused";
        s.pausedAt = m.sent;
        if (Number.isInteger(m.rep) && m.rep >= 0) s.rep = m.rep;
      }
      break;
    case "resume":
      if (s.phase === "paused") {
        s.phase = "running";
        s.at = later(m.at, m.sent, RESUME_LEAD_MS);
        s.pausedAt = null;
        s.what = null;
      }
      break;
    case "what":
      if ((s.phase === "running" || s.phase === "paused") && m.figure) {
        s.phase = "running";
        s.speed = "half";
        s.at = later(m.at, m.sent, RESUME_LEAD_MS);
        s.pausedAt = null;
        s.what = { by: m.from, figure: m.figure };
        if (Number.isInteger(m.rep) && m.rep >= 0) s.rep = m.rep;
        s.drops[m.from] = [...s.drops[m.from], m.figure];
      }
      break;
    case "stop":
      if (s.phase === "running" || s.phase === "paused") {
        s.phase = "rating";
        s.at = null;
        s.pausedAt = null;
        s.ready = both(false);
      }
      break;
    case "rated":
      if (s.phase === "rating") {
        s.rated[m.from] = true;
        if (s.rated[partner]) s.phase = "setup";
      }
      break;
  }
}

/** The state that a set of messages adds up to, in whatever order they are given. */
export function fold(messages) {
  const s = initialState();
  for (const m of [...messages].sort(order)) apply(s, m);
  return s;
}

/** The session with one more message; an invalid one or one already held changes nothing. */
export function receive(session, m) {
  if (!valid(m) || session.log.some((x) => keyOf(x) === keyOf(m))) return session;
  const log = [...session.log, m].sort(order);
  return { log, state: fold(log) };
}

/** What one phone shows and does from the shared state, at shared-clock `now` if given. */
export function forPhone(state, self, now = null) {
  const partner = partnerOf(self);
  const waiting = state.phase === "running" && (now === null || now < state.at);
  let notice = "";
  if (waiting && state.what?.by === partner) notice = PARTNER_ASKED;
  else if (state.phase === "rating" && state.rated[self] && !state.rated[partner]) {
    notice = WAITING;
  } else if (state.phase === "setup" && state.learning[partner]) notice = PARTNER_LEARNING;
  return {
    role: state.roles[self],
    drops: state.drops[self],
    explain: state.what && state.what.by === self ? state.what.figure : null,
    notice,
  };
}
