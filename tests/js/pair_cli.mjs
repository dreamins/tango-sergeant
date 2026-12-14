// The app's side of the pair link against `tango sync pair` (tests/test_syncpair.py): the
// browser's wire, the link, the session and the drill transfer, as the joiner. Prints one JSON
// line of what happened.
//   node pair_cli.mjs <port> <key> <content> [seconds]
import { httpExchange } from "../../app/clocklink.js";
import { exchangeStats } from "../../app/clocks.js";
import { PairLink } from "../../app/pairlink.js";
import { HttpWire } from "../../app/pairwire.js";
import { Receiver } from "../../app/transfer.js";

const [port, key, content, seconds = "6"] = process.argv.slice(2);
const now = () => performance.now();
const got = { states: [], messages: [], received: [], refused: 0, offset: null };
const store = {
  files: new Map(),
  has: (sha) => store.files.has(sha),
  put: (sha, b) => store.files.set(sha, b),
  begin: () => {},
  commit: (builds) => got.received.push(...builds.map((b) => ({ id: b.id, files: b.files.length }))),
  abort: () => {},
};
let link;
const receiver = new Receiver({
  store,
  send: (p) => link.transfer(p),
  tell: (c) => link.tell(c),
  now,
  onEvent: (e) => {
    if (e.type === "refused") got.refused += 1;
  },
});
const wire = new HttpWire({
  host: "127.0.0.1",
  port: Number(port),
  key,
  onPacket: (p) => link.receive(p),
});
link = new PairLink({
  role: "joiner",
  listener: false,
  send: (p) => wire.send(p),
  now,
  info: { content, builds: { "t/seq1": "r0" } },
  onEvent: (e) => {
    if (["up", "refused", "lost", "back", "closed"].includes(e.type)) got.states.push(e.type);
    if (e.type === "message") {
      got.messages.push(e.m.type);
      if (e.m.type === "drill") link.post("ready", { ready: true });
    }
    if (e.type === "control" && e.c.kind === "offer") receiver.onOffer(e.c);
    if (e.type === "transfer") receiver.onPacket(e.packet);
  },
});
const r = await httpExchange({ host: "127.0.0.1", port: Number(port), key, count: 20, gapMs: 5 });
const stats = exchangeStats(r.samples);
link.setClock(stats);
got.offset = stats.offset;
wire.start();
link.start();
const ticker = setInterval(() => {
  link.tick();
  receiver.tick();
}, 50);
await new Promise((res) => setTimeout(res, Number(seconds) * 1000));
clearInterval(ticker);
link.close();
await wire.flush();
wire.stop();
got.sharedMinusLocal = link.offset;
console.log(JSON.stringify(got));
