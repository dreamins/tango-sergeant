// The link's packets and, where the app has no native socket (a browser), the clock exchange
// over HTTP (SPEC 11, "Pairing" and "Clock"; P18 item 3a). DOM-free: fetch and performance.now()
// only, both in Node too.
//
// A packet is 64 hex digits of HMAC-SHA256 under the session key, then the JSON they cover; one
// whose code does not match is dropped. The same format as ClockLink.java and `tango sync peer`.

import { hmacHex } from "./hmac.js?v=7c32153677e9";

export const DEFAULT_PORT = 47100;
const KEY_CHARS = /^[a-km-np-z2-9]{12}$/; // tango sync peer's alphabet: no l, o, 0 or 1

/** A packet: the code, then the JSON. */
export function seal(key, message) {
  const body = JSON.stringify(message);
  return hmacHex(key, body) + body;
}

/** The message of a packet whose code matches the key, or null. */
export function open(key, text) {
  if (typeof text !== "string" || text.length <= 64) return null;
  const body = text.slice(64);
  if (hmacHex(key, body) !== text.slice(0, 64)) return null;
  try {
    const m = JSON.parse(body);
    return m && typeof m === "object" ? m : null;
  } catch {
    return null;
  }
}

/**
 * What `tango sync peer` prints for the phone to type: "192.168.1.20:47100 abcd-efgh-jkmn".
 * Returns {host, port, key} or throws with what is wrong.
 */
export function parsePeer(text) {
  const parts = String(text || "").trim().split(/\s+/);
  if (parts.length < 2) throw new Error("Type the address and the key, as the computer shows them.");
  const [address, ...rest] = parts;
  const key = rest.join("").toLowerCase().replaceAll("-", "");
  const m = address.match(/^(\d{1,3}(?:\.\d{1,3}){3}|[a-z0-9.-]+)(?::(\d{1,5}))?$/i);
  if (!m) throw new Error("The address is not right: four numbers with dots, then :port.");
  if (!KEY_CHARS.test(key)) throw new Error("The key is 12 letters and digits, as the computer shows it.");
  return { host: m[1], port: Number(m[2] || DEFAULT_PORT), key };
}

/**
 * The clock exchange over HTTP POSTs to http://host:port/clock, stamped with performance.now()
 * in microseconds: {samples: [{seq, t1, t2, t3, t4}], lost, bad, via: "http"}.
 */
export async function httpExchange({ host, port, key, count = 40, gapMs = 25, timeoutMs = 1000 }, deps = {}) {
  const doFetch = deps.fetch || globalThis.fetch;
  const now = deps.now || (() => Math.round(performance.now() * 1000));
  const run = Math.floor(Math.random() * 2 ** 31);
  const url = `http://${host}:${port}/clock`;
  const samples = [];
  let lost = 0;
  let bad = 0;
  let prev = null;
  const post = async (message) => {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    try {
      const r = await doFetch(url, { method: "POST", body: seal(key, message), signal: ctrl.signal });
      return r.ok ? await r.text() : null;
    } finally {
      clearTimeout(timer);
    }
  };
  for (let seq = 1; seq <= count; seq++) {
    const message = { v: 1, type: "clock", run, seq, ...(prev ? { prev } : {}) };
    const t1 = now();
    message.t1 = t1;
    let text = null;
    try {
      text = await post(message);
    } catch {
      text = null;
    }
    const t4 = now();
    const reply = text ? open(key, text) : null;
    if (text && !reply) bad++;
    if (reply && reply.seq === seq && reply.t1 === t1) {
      prev = { seq, t1, t2: reply.t2, t3: reply.t3, t4 };
      samples.push(prev);
    } else {
      lost++;
      prev = null;
    }
    if (gapMs > 0) await new Promise((r) => setTimeout(r, gapMs));
  }
  if (prev) await post({ v: 1, type: "report", run, prev }).catch(() => null);
  return { samples, lost, bad, run, via: "http" };
}
