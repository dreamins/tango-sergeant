// One timeline on two phones (SPEC 11, "Clock", "Shared controls" and "When something goes
// wrong in a run"; P18 items 4 and 8). DOM-free.
//
// Four clocks meet here, all in ms: the shared clock (the listener's link clock), this phone's
// link clock (the native monotonic clock in the app, performance.now() in a browser), the page's
// clock (performance.now()) and the audio clock (AudioContext time). A shared instant becomes a
// context time to schedule at:
//
//   link  = shared - offset        offset: shared minus this phone's link clock (0 on the
//                                  listener; the dialer's clock exchange gives it)
//   page  = link - tie             tie: link minus page clock (clocks.js `tie`; 0 in a browser)
//   heard = page                   the sound is to be heard at the shared instant, so it is
//   sched = page - delay + fine    scheduled earlier by this phone's tap result, and later by
//                                  the fine tune (the joiner's slider)
//   ctx   = (sched - pageOffset) / 1000
//                                  pageOffset: page minus context time of the sound leaving the
//                                  output, from getOutputTimestamp(), as tap along measures it,
//                                  so its constant cancels against the tap result.

export const START_LEAD_MS = 3500; // the reducer holds a start to 3000 at least; this is margin
export const RESUME_LEAD_MS = 2500;
export const LINK_LOST = "Link lost.";
export const PARTNER_ASKED_WORDS = "Partner asked. Wait.";
export const OUT_OF_STEP = "Out of step. Pause and tap along.";
export const ANCHOR_MS = 20; // over this the next start or resume is anchored afresh
export const OUT_MS = 50; // over this, at a rest, both phones say OUT_OF_STEP

/** The context time (s) to schedule a sound at so it is heard at shared instant `sharedMs`. */
export function contextTimeFor(sharedMs, { offset = 0, tie = 0, pageOffset = 0, delay = 0, fine = 0 }) {
  return (sharedMs - offset - tie - delay + fine - pageOffset) / 1000;
}

/** The shared instant of page time `pageMs`. */
export function sharedForPage(pageMs, { offset = 0, tie = 0 }) {
  return pageMs + tie + offset;
}

/**
 * A run anchored at shared instant `at`, where song time `from` (s) starts: the song time heard
 * at shared instant `sharedMs`.
 */
export function songAt(sharedMs, { at, from }) {
  return from + (sharedMs - at) / 1000;
}

/**
 * How far this phone's sound has moved against the shared timeline since the run was anchored
 * (ms; positive: later): its audio clock against its page clock, the page clock against the
 * link clock, and on the dialer the link offset. `anchor` and `now` are {pageOffset, offset, tie}:
 * a sound scheduled at the anchor's context time is heard at page time ctx + pageOffset(now),
 * where it was meant for shared - offset(now) - tie(now).
 */
export function moved(anchor, now) {
  const d = (k) => (now[k] ?? 0) - (anchor[k] ?? 0);
  return d("pageOffset") + d("offset") + d("tie");
}

/** The pair's expected offset at the ears from both phones' `moved` (ms): ok, anchor or out. */
export function driftVerdict(mine, partner) {
  const d = Math.abs(mine - (partner ?? 0));
  if (d > OUT_MS) return "out";
  if (d > ANCHOR_MS) return "anchor";
  return "ok";
}

const steps = (timeline) => timeline.events.filter((e) => e.type === "step");

/**
 * Song times (s) [from, to] of the rests in a timeline: the gaps between what is busy, a figure's
 * steps and a count-in up to its repetition's first step, and the time after the last step.
 * Padding steps (no figure) count as rest.
 */
export function rests(timeline) {
  const { beats } = timeline.grid;
  const mult = timeline.drill?.half_time ? 2 : 1;
  const all = steps(timeline);
  const end = (s) => beats[s.count + s.counts * mult] ?? s.time + 0.5 * s.counts * mult;
  const busy = all.filter((s) => s.figure).map((s) => [s.time, end(s)]);
  for (const c of timeline.events.filter((e) => e.type === "count")) {
    const first = all.find((s) => s.time >= c.at - 1e-6);
    busy.push([c.at, first ? first.time : c.at]);
  }
  busy.sort((a, b) => a[0] - b[0]);
  const out = [];
  let reach = null;
  for (const [a, z] of busy) {
    if (reach !== null && a > reach) out.push([reach, a]);
    reach = reach === null ? z : Math.max(reach, z);
  }
  if (reach !== null) out.push([reach, Infinity]);
  return out.filter(([a, z]) => z - a > 0.2);
}

/**
 * When to say something that must not fall inside a figure ("Link lost", "Out of step"): song
 * time `t` itself if it is in a rest with `length` seconds left, else the start of the next rest
 * long enough. Null if there is none (the run ends first).
 */
export function nextRest(timeline, t, length = 1.2) {
  for (const [a, z] of rests(timeline)) {
    const from = Math.max(a, t);
    if (z - from >= length) return from;
  }
  return null;
}
