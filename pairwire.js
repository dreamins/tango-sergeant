// The pair link's wire where there is no socket (a browser, and the Node tests): every packet
// is sealed (clocklink.js) and POSTed to http://host:port/pair, several to a POST, one per line;
// the answer carries, one per line, every packet waiting for this end. With nothing to send it
// still POSTs every `pollMs`, so packets from the other end arrive. Only `tango sync pair`
// answers this: a phone's link is a native UDP socket (native.js). DOM-free: fetch only.

import { open, seal } from "./clocklink.js?v=5b19aa4f358c";

export class HttpWire {
  /** onPacket(message) gets every packet that arrives and opens under the key. */
  constructor({ host, port, key, onPacket, pollMs = 60, fetch: doFetch = globalThis.fetch }) {
    this.url = `http://${host}:${port}/pair`;
    this.key = key;
    this.onPacket = onPacket;
    this.pollMs = pollMs;
    this.fetch = (url, init) => doFetch(url, init); // a browser's fetch must not be called as a method
    this.queue = [];
    this.busy = false;
    this.timer = null;
    this.failures = 0;
    this.bad = 0;
  }

  send(packet) {
    this.queue.push(seal(this.key, packet));
    if (!this.busy) this.flush();
  }

  start() {
    if (!this.timer) this.timer = setInterval(() => this.busy || this.flush(), this.pollMs);
  }

  stop() {
    clearInterval(this.timer);
    this.timer = null;
  }

  async flush() {
    this.busy = true;
    const lines = this.queue.splice(0, 200);
    if (!lines.length) lines.push(seal(this.key, { v: 1, type: "poll" }));
    try {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 2000);
      const r = await this.fetch(this.url, { method: "POST", body: lines.join("\n"), signal: ctrl.signal });
      clearTimeout(timer);
      const text = r.ok ? await r.text() : "";
      this.failures = 0;
      for (const line of text.split("\n")) {
        if (!line.trim()) continue;
        const m = open(this.key, line.trim());
        if (m) this.onPacket(m);
        else this.bad += 1;
      }
    } catch {
      this.failures += 1; // the link's own resends and its lost-link check take it from here
    } finally {
      this.busy = false;
    }
    if (this.queue.length) this.flush();
  }
}
