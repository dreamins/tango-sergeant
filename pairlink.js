// The pair link between two phones (SPEC 11, "Two phones in sync"; P18 items 3, 7, 8 and 10).
// DOM-free and transport-free: the caller hands in `send(packet)` (the native socket seals and
// sends it; in a browser, clocklink.js's `seal` over HTTP to `tango sync pair`) and passes every
// packet that arrives, already opened under the session key, to `receive`. Node tests run two
// of these against each other with loss and delay.
//
// One end listens (it showed the code; on phones the host) and the other dials (it scanned or
// typed the code; on phones the joiner). Every packet is {v, type, ...}:
//
//   hello {proto, role, content, builds, reply}  first from the dialer, answered with reply:
//                                         true. The content check: the same protocol and app
//                                         content build id, else "refuse".
//   refuse {why}                          the other end will not pair ("content", "role")
//   msg {n, m | c}                        a message that must arrive: a session message `m`
//                                         (pairsession.js) or a control `c` ({kind, ...});
//                                         resent every RESEND_MS until its "ack {n}"; a
//                                         message seen twice is passed on once
//   ping / pong                           when nothing else was sent for PING_MS
//   bye                                   the other end left the session
//   offer, get, part (transfer.js)        a drill sent to the partner; passed on as is
//
// The clock exchange (clock / report packets) is answered at the socket, natively or by the
// computer, never here. The shared clock is the listener's link clock: the dialer measures its
// offset (`setClock`) and adds it, the listener's offset is 0.

export const PROTO = 1;
export const RESEND_MS = 300;
export const HELLO_MS = 1000;
export const PING_MS = 1000;
export const LOST_MS = 5000;
export const UPDATE_APP = "Update the app on both phones.";
export const BOTH_SAME_ROLE = "Both phones are set up the same way: one shows the code, the other scans it.";

const TRANSFER = new Set(["offer", "get", "part"]);

export class PairLink {
  /**
   * role: "host" | "joiner" (the session's `from`); listener: whether this end showed the code;
   * send(packet); now(): this phone's link clock in ms; info: {content, builds}; onEvent(event):
   * {type: "up" | "lost" | "back" | "refused" | "closed" | "partner" | "message" | "control" |
   * "transfer" | "clock", ...}.
   */
  constructor({ role, listener, send, now, info, onEvent = () => {} }) {
    this.role = role;
    this.listener = Boolean(listener);
    this.sendPacket = send;
    this.now = now;
    this.info = { content: info?.content ?? null, builds: info?.builds ?? {} };
    this.onEvent = onEvent;
    this.offset = 0;
    this.clock = null; // the last exchange's stats (dialer)
    this.state = "connecting"; // connecting | up | lost | refused | closed
    this.partner = null; // {role, content, builds}
    this.why = "";
    this.out = new Map(); // n -> {packet, last}
    this.nextN = 1;
    this.seen = new Set();
    this.seq = 0;
    this.lastHeard = null;
    this.lastSent = -Infinity;
    this.lastHello = -Infinity;
    this.lostAt = null;
  }

  /** The shared clock now, in ms. */
  sharedNow() {
    return this.now() + this.offset;
  }

  get up() {
    return this.state === "up";
  }

  raw(packet) {
    this.lastSent = this.now();
    this.sendPacket({ v: 1, ...packet });
  }

  hello(reply = false) {
    this.lastHello = this.now();
    this.raw({ type: "hello", proto: PROTO, role: this.role, content: this.info.content, builds: this.info.builds, reply });
  }

  /** The dialer starts; the listener waits for its hello. */
  start() {
    if (!this.listener) this.hello(false);
  }

  emit(type, fields = {}) {
    this.onEvent({ type, ...fields });
  }

  refuse(why) {
    this.state = "refused";
    this.why = why;
    this.emit("refused", { why });
  }

  /** A packet from the other end, opened. */
  receive(p) {
    if (!p || typeof p !== "object" || typeof p.type !== "string") return;
    if (this.state === "refused" || this.state === "closed") return;
    this.lastHeard = this.now();
    if (this.state === "lost") {
      this.state = "up";
      this.lostAt = null;
      this.emit("back");
    }
    switch (p.type) {
      case "hello": {
        if (p.proto !== PROTO || p.content !== this.info.content) {
          this.raw({ type: "refuse", why: "content" });
          this.refuse(UPDATE_APP);
          return;
        }
        if (p.role === this.role) {
          this.raw({ type: "refuse", why: "role" });
          this.refuse(BOTH_SAME_ROLE);
          return;
        }
        const first = !this.partner;
        this.partner = { role: p.role, content: p.content, builds: p.builds || {} };
        if (!p.reply) this.hello(true);
        if (this.state === "connecting") {
          this.state = "up";
          this.emit("up", { partner: this.partner });
        } else if (!first) this.emit("partner", { partner: this.partner });
        break;
      }
      case "refuse":
        this.refuse(p.why === "role" ? BOTH_SAME_ROLE : UPDATE_APP);
        break;
      case "msg":
        if (!Number.isInteger(p.n)) return;
        this.raw({ type: "ack", n: p.n });
        if (this.seen.has(p.n)) return;
        this.seen.add(p.n);
        if (p.m) this.emit("message", { m: p.m });
        if (p.c) this.control(p.c);
        break;
      case "ack":
        this.out.delete(p.n);
        break;
      case "ping":
        this.raw({ type: "pong" });
        break;
      case "bye":
        this.state = "closed";
        this.emit("closed");
        break;
      default:
        if (TRANSFER.has(p.type)) this.emit("transfer", { packet: p });
    }
  }

  control(c) {
    if (c?.kind === "inv" && this.partner) {
      this.partner.builds = c.builds || {};
      this.emit("partner", { partner: this.partner });
      return;
    }
    this.emit("control", { c });
  }

  reliable(body) {
    const n = this.nextN++;
    const packet = { type: "msg", n, ...body };
    this.out.set(n, { packet, last: this.now() });
    this.raw(packet);
    return n;
  }

  /** A session message (pairsession.js): from, seq and the shared instant pressed are filled. */
  post(type, fields = {}) {
    const m = { ...fields, type, from: this.role, seq: ++this.seq, sent: Math.round(this.sharedNow()) };
    this.reliable({ m });
    return m;
  }

  /** A control that must arrive: {kind, ...}. */
  tell(c) {
    return this.reliable({ c });
  }

  /** The drills on this phone changed (one arrived): the partner's list follows. */
  setBuilds(builds) {
    this.info.builds = builds;
    if (this.partner) this.tell({ kind: "inv", builds });
  }

  /** A transfer packet: not resent here; the receiver asks again for what it lacks. */
  transfer(packet) {
    this.raw(packet);
  }

  /** The dialer's clock exchange result: the shared clock is its link clock plus `offset`. */
  setClock(stats) {
    this.clock = stats;
    if (!this.listener && Number.isFinite(stats?.offset)) this.offset = stats.offset;
    this.emit("clock", { stats });
  }

  /** Called every 100 ms or so: resends, pings, and a link that has gone quiet. */
  tick() {
    const t = this.now();
    if (this.state === "refused" || this.state === "closed") return;
    if (this.state === "connecting") {
      if (!this.listener && t - this.lastHello >= HELLO_MS) this.hello(false);
      return;
    }
    for (const o of this.out.values()) {
      if (t - o.last >= RESEND_MS) {
        o.last = t;
        this.raw(o.packet);
      }
    }
    if (t - this.lastSent >= PING_MS) this.raw({ type: "ping" });
    if (this.state === "up" && this.lastHeard !== null && t - this.lastHeard > LOST_MS) {
      this.state = "lost";
      this.lostAt = t;
      this.emit("lost");
    }
  }

  /** Leave the session: the partner hears "bye". */
  close() {
    if (this.state !== "closed" && this.state !== "refused") this.raw({ type: "bye" });
    this.state = "closed";
    this.out.clear();
  }
}
