"""`tango sync pair`: the computer as the partner's phone (SPEC 11, "Two phones in sync"; P18
stage B ahead of the second phone).

With one phone, the computer plays the other phone's part of the pair link, so pairing, the
content check, the drill list, the shared start, pause, resume, WHAT?, stop, the ratings and
sending a drill can all be tried before a second phone exists: against the app in a browser
under ``tango serve`` (which can only reach out, over HTTP), or against the app on a phone
(over UDP, either end showing the code).

The protocol is the app's (``app/pairlink.js``, ``app/transfer.js``, ``app/pairsession.js``);
every packet is sealed as in ``syncpeer`` (64 hex digits of HMAC-SHA256 under the session key,
then the JSON). The computer either listens (it shows the line to type, like a host phone shows
its code) or dials (it is given a phone's code). The listener answers the clock exchange at the
socket; the dialer measures it. The shared clock is the listener's.

A browser has no UDP: it POSTs packets to ``/pair`` on the listening port, one per line, and
gets back, one per line, every packet queued for it since its last POST (it polls).

This end decides nothing about the run: it prints what arrives, answers as a phone would
(``--auto``: ready when the host picks a drill it has, rated a moment after a run ends; as the
host, it picks a drill, and starts once the partner is ready), and takes typed commands: role,
swap, drill, ready, learn, start, pause, resume, what, stop, rate, send, list, quit.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import secrets
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import syncpeer
from .syncpeer import open_packet, seal

PROTO = 1
RESEND_S = 0.3
HELLO_S = 1.0
PING_S = 1.0
LOST_S = 5.0
CHUNK = 960
WINDOW = 64
RANGE = 16
RETRY_S = 0.8
START_LEAD_MS = 3500
RESUME_LEAD_MS = 2500
RECEIVED = "sync-received"  # under out/: what a partner sent this computer


def pair_link(addresses: list[str], port: int, key: str) -> str:
    """The link a phone's QR code carries (app/paircode.js)."""
    from urllib.parse import urlencode

    return "tangosergeant://pair?" + urlencode({"a": ",".join(addresses), "p": port, "k": key})


def parse_code(text: str) -> dict:
    """A phone's code, as its link or the line under it: {addresses, port, key}."""
    from urllib.parse import parse_qs, urlsplit

    raw = text.strip()
    if raw.lower().startswith("tangosergeant:"):
        q = parse_qs(urlsplit(raw).query)
        addresses = [a for a in (q.get("a") or [""])[0].split(",") if a]
        key = syncpeer.clean_key((q.get("k") or [""])[0])
        port = int((q.get("p") or [syncpeer.DEFAULT_PORT])[0])
    else:
        parts = raw.split()
        if len(parts) < 2:
            raise ValueError("give the address and the key, as the phone shows them")
        host, _, port_text = parts[0].partition(":")
        addresses = [host]
        port = int(port_text or syncpeer.DEFAULT_PORT)
        key = syncpeer.clean_key("".join(parts[1:]))
    if not addresses:
        raise ValueError("that code has no address")
    if len(key) != syncpeer.KEY_LENGTH or set(key) - set(syncpeer.KEY_ALPHABET):
        raise ValueError("the key is 12 letters and digits, as the phone shows it")
    return {"addresses": addresses, "port": port, "key": key}


def content_id(out: Path) -> str | None:
    """The app's content build id: the hash of the figures it was built with (as the pack's
    ``content`` and the app's own)."""
    figures = out / "figures.json"
    if not figures.is_file():
        return None
    return hashlib.sha256(figures.read_bytes()).hexdigest()[:16]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class Library:
    """This computer's drills, as a phone would hold them: build id -> manifest entry (id,
    revision, entry, fingerprint, files with path, size and sha256), and sha256 -> file."""

    builds: dict[str, dict] = field(default_factory=dict)
    blobs: dict[str, Path] = field(default_factory=dict)

    def inventory(self) -> dict[str, str | None]:
        return {i: b.get("revision") for i, b in self.builds.items()}

    def groups(self) -> dict[str, list[str]]:
        """track/sequence -> its build ids (normal, half time)."""
        out: dict[str, list[str]] = {}
        for i, b in self.builds.items():
            e = b.get("entry") or {}
            out.setdefault(f"{e.get('track')}/{e.get('sequence')}", []).append(i)
        return out


def load_library(out: Path) -> Library:
    """The pack's builds when ``tango pack`` can make the pack here (its revisions are the
    phones'); else every built drill with its files, hashed here; and what partners sent."""
    from . import pack, serve

    lib = Library()
    try:
        m, blobs = pack.manifest(out)
        lib.builds = {b["id"]: b for b in m["builds"]}
        lib.blobs = dict(blobs)
    except Exception:  # noqa: BLE001 - no pack here (no approved track): the drills as built
        for b in serve.build_index(out)["builds"]:
            try:
                assets = pack.build_assets(out, b)
            except (OSError, ValueError, KeyError):
                continue
            files = []
            for asset, source in sorted(assets.items()):
                if not source.is_file():
                    break
                digest = sha256_file(source)
                lib.blobs[digest] = source
                files.append({"path": asset, "size": source.stat().st_size, "sha256": digest})
            else:
                revision = hashlib.sha256(
                    json.dumps([b, files], sort_keys=True).encode("utf-8")
                ).hexdigest()[:16]
                lib.builds[b["id"]] = {
                    "id": b["id"],
                    "revision": revision,
                    "entry": b,
                    "fingerprint": None,
                    "files": files,
                }
    got = out / RECEIVED / "builds.json"
    if got.is_file():
        for b in json.loads(got.read_text(encoding="utf-8")).values():
            files_dir = out / RECEIVED / "files"
            if all((files_dir / f["sha256"]).is_file() for f in b["files"]):
                lib.builds[b["id"]] = {**b, "from": "partner"}
                for f in b["files"]:
                    lib.blobs[f["sha256"]] = files_dir / f["sha256"]
    return lib


class Pair:
    """One end of the pair link, speaking the app's protocol. `send(bytes)` puts a sealed
    packet on the wire; `receive(message)` takes an opened one."""

    def __init__(
        self,
        key: str,
        role: str,
        listener: bool,
        out: Path,
        content: str | None = None,
        auto: bool = True,
        log: Callable[[str], None] = print,
        library: Library | None = None,
    ) -> None:
        self.key = syncpeer.clean_key(key)
        self.role = role
        self.listener = listener
        self.out = out
        self.content = content if content is not None else content_id(out)
        self.auto = auto
        self.log = log
        self.library = library if library is not None else load_library(out)
        self.wire: Callable[[bytes], None] = lambda _: None
        self.lock = threading.RLock()
        self.offset = 0.0  # shared minus this computer's clock (ms); 0 when listening
        self.state = "connecting"
        self.why = ""
        self.partner: dict | None = None
        self.pending: dict[int, list] = {}  # n -> [packet, last sent]
        self.next_n = 1
        self.seen: set[int] = set()
        self.seq = 0
        self.last_heard: float | None = None
        self.last_sent = float("-inf")
        self.last_hello = float("-inf")
        self.messages: list[dict] = []
        self.controls: list[dict] = []
        # the run as far as this end follows it
        self.phase = "setup"
        self.drill: str | None = None
        self.ready = {"host": False, "joiner": False}
        self.want_start = False
        self.first_drill: str | None = None  # the host's first pick (--drill)
        self.timers: list[tuple[float, Callable[[], None]]] = []
        # sending and receiving drills
        self.offers: dict[int, dict] = {}
        self.next_t = 1
        self.incoming: dict | None = None
        self.parts_sent = 0

    # ---------- the wire ----------

    def now_ms(self) -> float:
        return syncpeer.now_us() / 1000.0

    def shared_now(self) -> float:
        return self.now_ms() + self.offset

    def raw(self, packet: dict) -> None:
        self.last_sent = time.monotonic()
        self.wire(seal(self.key, {"v": 1, **packet}))

    def hello(self, reply: bool = False) -> None:
        self.last_hello = time.monotonic()
        self.raw(
            {
                "type": "hello",
                "proto": PROTO,
                "role": self.role,
                "content": self.content,
                "builds": self.library.inventory(),
                "reply": reply,
            }
        )

    def start(self) -> None:
        if not self.listener:
            self.hello(False)

    def receive(self, p: dict) -> None:
        with self.lock:
            self._receive(p)

    def _receive(self, p: dict) -> None:
        kind = p.get("type")
        if not isinstance(kind, str) or self.state in ("refused", "closed"):
            return
        self.last_heard = time.monotonic()
        if self.state == "lost":
            self.state = "up"
            self.log("link: back")
        if kind == "hello":
            if p.get("proto") != PROTO or p.get("content") != self.content:
                self.raw({"type": "refuse", "why": "content"})
                self._refuse(
                    f"the partner's app is another build ({p.get('content')} here {self.content})"
                )
                return
            if p.get("role") == self.role:
                self.raw({"type": "refuse", "why": "role"})
                self._refuse(f"both ends are {self.role}s")
                return
            first = self.partner is None
            self.partner = {"role": p.get("role"), "builds": p.get("builds") or {}}
            if not p.get("reply"):
                self.hello(True)
            if self.state == "connecting":
                self.state = "up"
                self.log(f"paired: this computer is the {self.role}; {self.describe_drills()}")
                self.on_up()
            elif not first:
                self.log("the partner's drills: " + self.describe_drills())
        elif kind == "refuse":
            self._refuse(f"the partner refused ({p.get('why')})")
        elif kind == "msg":
            n = p.get("n")
            if not isinstance(n, int):
                return
            self.raw({"type": "ack", "n": n})
            if n in self.seen:
                return
            self.seen.add(n)
            if isinstance(p.get("m"), dict):
                self.on_message(p["m"])
            if isinstance(p.get("c"), dict):
                self.on_control(p["c"])
        elif kind == "ack":
            self.pending.pop(p.get("n"), None)
        elif kind == "ping":
            self.raw({"type": "pong"})
        elif kind == "bye":
            self.state = "closed"
            self.log("the partner left the session")
        elif kind == "get":
            self.on_get(p)
        elif kind == "part":
            self.on_part(p)

    def _refuse(self, why: str) -> None:
        self.state = "refused"
        self.why = why
        self.log(f"pairing refused: {why}")

    def reliable(self, body: dict) -> None:
        n = self.next_n
        self.next_n += 1
        packet = {"type": "msg", "n": n, **body}
        self.pending[n] = [packet, time.monotonic()]
        self.raw(packet)

    def post(self, kind: str, **fields) -> dict:
        """A session message from this end, pressed now on the shared clock."""
        with self.lock:
            self.seq += 1
            m = {
                **fields,
                "type": kind,
                "from": self.role,
                "seq": self.seq,
                "sent": round(self.shared_now()),
            }
            self.reliable({"m": m})
            self.note(m, "sent")
            return m

    def tell(self, c: dict) -> None:
        with self.lock:
            self.reliable({"c": c})

    def tick(self) -> None:
        with self.lock:
            t = time.monotonic()
            due = [f for at, f in self.timers if at <= t]
            self.timers = [(at, f) for at, f in self.timers if at > t]
            for f in due:
                f()
            if self.state in ("refused", "closed"):
                return
            if self.state == "connecting":
                if not self.listener and t - self.last_hello >= HELLO_S:
                    self.hello(False)
                return
            for item in self.pending.values():
                if t - item[1] >= RESEND_S:
                    item[1] = t
                    self.raw(item[0])
            if t - self.last_sent >= PING_S:
                self.raw({"type": "ping"})
            if self.state == "up" and self.last_heard and t - self.last_heard > LOST_S:
                self.state = "lost"
                self.log("link: lost (retrying)")
            self.pull()

    def later(self, seconds: float, f: Callable[[], None]) -> None:
        self.timers.append((time.monotonic() + seconds, f))

    def close(self) -> None:
        with self.lock:
            if self.state not in ("closed", "refused"):
                self.raw({"type": "bye"})
            self.state = "closed"

    # ---------- the session, as far as this end follows it ----------

    def describe_drills(self) -> str:
        theirs = (self.partner or {}).get("builds", {})
        both = [g for g, ids in self.library.groups().items() if self.has_both(ids, theirs)]
        mine = len(self.library.groups())
        return f"{len(both)} of this computer's {mine} drills are on both: {', '.join(both) or '-'}"

    def has_both(self, ids: list[str], theirs: dict) -> bool:
        def same(i: str) -> bool:
            mine = self.library.builds[i].get("revision")
            other = theirs.get(i)
            return i in theirs and (mine is None or other is None or mine == other)

        return all(same(i) for i in ids)

    def title_of(self, drill: str) -> str:
        """The sequence's name, as the app shows it ("Warm-up"), else the id."""
        try:
            figures = json.loads((self.out / "figures.json").read_text(encoding="utf-8"))
            return figures["sequences"][drill.split("/")[-1]]["name"]
        except (OSError, ValueError, KeyError, IndexError):
            return drill

    def group_of(self, drill: str | None) -> list[str]:
        return self.library.groups().get(drill or "", [])

    def note(self, m: dict, how: str) -> None:
        self.messages.append(m)
        extra = {k: v for k, v in m.items() if k not in ("type", "from", "seq", "sent")}
        when = ""
        if isinstance(m.get("at"), int | float):
            when = f" (at +{(m['at'] - self.shared_now()) / 1000:.1f} s)"
        self.log(f"{how}: {m.get('from')} {m['type']} {json.dumps(extra) if extra else ''}{when}")

    def on_up(self) -> None:
        if self.role == "host":
            self.post("role", role="leader")
            if self.auto or self.first_drill:
                self.pick_drill(self.first_drill)

    def pick_drill(self, drill: str | None = None) -> None:
        theirs = (self.partner or {}).get("builds", {})
        groups = self.library.groups()
        if drill is None:
            drill = next((g for g, ids in groups.items() if self.has_both(ids, theirs)), None)
        if drill is None:
            self.log("no drill is on both: send one (send <track/sequence>)")
            return
        track = drill.split("/")[0]
        self.drill = drill
        self.post("drill", drill=drill, track=track, reps=None)
        self.post("speed", stage="normal")
        if self.auto:
            self.post("ready", ready=True)
            self.ready[self.role] = True
            self.want_start = True

    def on_message(self, m: dict) -> None:
        self.note(m, "got")
        kind = m.get("type")
        if kind == "drill":
            self.drill = m.get("drill")
            self.ready = {"host": False, "joiner": False}
            ids = self.group_of(self.drill)
            if not ids:
                self.log(f"this computer does not have {self.drill}")
            elif self.auto:
                self.post("speed", stage="normal")
                self.later(0.3, lambda: self.post("ready", ready=True))
        elif kind == "ready":
            self.ready[m.get("from", "")] = bool(m.get("ready"))
        elif kind == "start":
            self.phase = "running"
        elif kind == "pause":
            self.phase = "paused"
        elif kind in ("resume", "what"):
            self.phase = "running"
        elif kind == "stop":
            if self.phase in ("running", "paused"):
                self.phase = "rating"
                self.ready = {"host": False, "joiner": False}
                if self.auto:
                    # a dancer takes a moment to rate: the other screen says it waits meanwhile
                    self.later(4.0, lambda: self.post("rated"))
        elif kind == "rated":
            pass
        self.maybe_start()

    def maybe_start(self) -> None:
        if (
            self.role == "host"
            and self.want_start
            and self.phase == "setup"
            and all(self.ready.values())
        ):
            self.want_start = False
            self.post("start", at=round(self.shared_now() + START_LEAD_MS))
            self.phase = "running"

    def on_control(self, c: dict) -> None:
        self.controls.append(c)
        kind = c.get("kind")
        if kind == "inv":
            if self.partner is not None:
                self.partner["builds"] = c.get("builds") or {}
            self.log("the partner's drills: " + self.describe_drills())
        elif kind == "offer":
            self.on_offer(c)
        elif kind == "done":
            ok = "arrived and was checked" if c.get("ok") else f"failed: {c.get('why')}"
            self.log(f"transfer {c.get('t')}: {ok} ({self.parts_sent} parts sent)")
        else:
            self.log(f"control: {json.dumps(c)}")

    # ---------- sending a drill ----------

    def offer(self, drill: str) -> bool:
        """Offer the builds of `drill` (track/sequence) the partner lacks."""
        with self.lock:
            theirs = (self.partner or {}).get("builds", {})
            ids = [
                i
                for i in self.group_of(drill)
                if theirs.get(i, "-") != self.library.builds[i].get("revision") or i not in theirs
            ]
            if not ids:
                self.log(f"nothing of {drill} to send: the partner has it")
                return False
            if any(self.library.builds[i].get("from") == "partner" for i in ids):
                self.log("a drill received from a partner is not sent on")
                return False
            builds = [self.library.builds[i] for i in ids]
            meta = [
                {
                    "id": b["id"],
                    "revision": b.get("revision"),
                    "entry": b.get("entry"),
                    "fingerprint": b.get("fingerprint"),
                    "files": [
                        {"path": f["path"], "size": f["size"], "sha256": f["sha256"]}
                        for f in b["files"]
                    ],
                }
                for b in builds
            ]
            data = json.dumps(meta, separators=(",", ":")).encode("utf-8")
            sha = hashlib.sha256(data).hexdigest()
            t = self.next_t
            self.next_t += 1
            files = {f["sha256"] for b in builds for f in b["files"]}
            self.offers[t] = {"sha": sha, "data": data, "files": files}
            total = sum(f["size"] for b in builds for f in b["files"])
            self.tell(
                {
                    "kind": "offer",
                    "t": t,
                    "sha": sha,
                    "size": len(data),
                    "total": total,
                    "title": self.title_of(drill),
                }
            )
            self.log(f"offered {drill}: {len(ids)} build(s), {total / 2**20:.1f} MB")
            return True

    def on_get(self, p: dict) -> None:
        offer = self.offers.get(p.get("t"))
        sha = p.get("sha")
        if not offer:
            return
        if sha == offer["sha"]:
            data = offer["data"]
        elif sha in offer["files"] and sha in self.library.blobs:
            data = self.library.blobs[sha].read_bytes()
        else:
            return  # not offered: never sent
        first = max(0, int(p.get("i") or 0))
        n = min(int(p.get("n") or 1), RANGE * 2)
        for i in range(first, first + n):
            if i * CHUNK >= max(len(data), 1):
                break
            part = data[i * CHUNK : (i + 1) * CHUNK]
            self.raw(
                {
                    "type": "part",
                    "t": p["t"],
                    "sha": sha,
                    "i": i,
                    "d": base64.b64encode(part).decode(),
                }
            )
            self.parts_sent += 1

    # ---------- receiving a drill ----------

    def received_dir(self) -> Path:
        return self.out / RECEIVED

    def on_offer(self, c: dict) -> None:
        if self.incoming and self.incoming["t"] == c.get("t"):
            return
        self.log(f"the partner offers {c.get('title')}: {int(c.get('total') or 0) / 2**20:.1f} MB")
        self.incoming = {
            "t": c.get("t"),
            "queue": [{"sha": c.get("sha"), "size": int(c.get("size") or 0), "meta": True}],
            "file": None,
            "builds": None,
            "failures": 0,
        }
        self.next_file()

    def next_file(self) -> None:
        job = self.incoming
        if not job["queue"]:
            self.finish()
            return
        f = job["queue"].pop(0)
        n = max(1, -(-f["size"] // CHUNK))
        job["file"] = {**f, "n": n, "parts": {}, "asked": {}}
        self.pull()

    def pull(self) -> None:
        job = self.incoming
        file = job and job["file"]
        if not file:
            return
        t = time.monotonic()
        for i, at in list(file["asked"].items()):
            if t - at > RETRY_S:
                del file["asked"][i]
        wanted = [i for i in range(file["n"]) if i not in file["parts"] and i not in file["asked"]][
            : max(0, WINDOW - len(file["asked"]))
        ]
        k = 0
        while k < len(wanted):
            j = k
            while j + 1 < len(wanted) and wanted[j + 1] == wanted[j] + 1 and j - k + 1 < RANGE:
                j += 1
            for x in wanted[k : j + 1]:
                file["asked"][x] = t
            self.raw(
                {"type": "get", "t": job["t"], "sha": file["sha"], "i": wanted[k], "n": j - k + 1}
            )
            k = j + 1

    def on_part(self, p: dict) -> None:
        job = self.incoming
        file = job and job["file"]
        if not file or p.get("t") != job["t"] or p.get("sha") != file["sha"]:
            return
        i = p.get("i")
        if not isinstance(i, int) or i in file["parts"] or not 0 <= i < file["n"]:
            return
        file["parts"][i] = base64.b64decode(p.get("d") or "")
        file["asked"].pop(i, None)
        if len(file["parts"]) < file["n"]:
            self.pull()
            return
        data = b"".join(file["parts"][k] for k in range(file["n"]))[: file["size"]]
        job["file"] = None
        if hashlib.sha256(data).hexdigest() != file["sha"]:
            job["failures"] += 1
            self.log(f"refused a file with a wrong hash ({file['sha'][:12]})")
            if job["failures"] >= 2:
                self.incoming = None
                self.tell({"kind": "done", "t": job["t"], "ok": False, "why": "damaged"})
                return
            job["queue"].insert(0, {k: file[k] for k in ("sha", "size", "meta") if k in file})
            self.next_file()
            return
        if file.get("meta"):
            job["builds"] = json.loads(data)
            files_dir = self.received_dir() / "files"
            files_dir.mkdir(parents=True, exist_ok=True)
            seen: set[str] = set()
            queue = []
            for b in job["builds"]:
                for f in b["files"]:
                    if f["sha256"] in seen or f["sha256"] in self.library.blobs:
                        continue
                    seen.add(f["sha256"])
                    if not (files_dir / f["sha256"]).is_file():
                        queue.append({"sha": f["sha256"], "size": f["size"]})
            job["queue"] = queue
            self.log(f"receiving {len(queue)} file(s)")
        else:
            target = self.received_dir() / "files" / file["sha"]
            tmp = target.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(target)
        self.next_file()

    def finish(self) -> None:
        job = self.incoming
        self.incoming = None
        index = self.received_dir() / "builds.json"
        known = json.loads(index.read_text(encoding="utf-8")) if index.is_file() else {}
        for b in job["builds"]:
            known[b["id"]] = b
            files_dir = self.received_dir() / "files"
            self.library.builds[b["id"]] = {**b, "from": "partner"}
            for f in b["files"]:
                if f["sha256"] not in self.library.blobs:
                    self.library.blobs[f["sha256"]] = files_dir / f["sha256"]
        index.write_text(json.dumps(known, indent=1), encoding="utf-8")
        self.tell({"kind": "done", "t": job["t"], "ok": True})
        self.tell({"kind": "inv", "builds": self.library.inventory()})
        self.log(f"received {', '.join(b['id'] for b in job['builds'])}: every file checked")

    # ---------- typed commands ----------

    def command(self, line: str) -> str | None:
        """A typed command; returns "quit" to end."""
        words = line.strip().split()
        if not words:
            return None
        cmd, args = words[0].lower(), words[1:]
        rep = int(args[0]) if args and args[0].isdigit() else 0
        if cmd in ("quit", "exit", "q"):
            return "quit"
        if cmd == "list":
            self.log(self.describe_drills())
            for g, ids in self.library.groups().items():
                self.log(f"  {g}: {', '.join(ids)}")
        elif cmd == "role":
            self.post("role", role=args[0] if args else "leader")
        elif cmd == "swap":
            self.post("swap")
        elif cmd == "drill":
            self.pick_drill(args[0] if args else None)
        elif cmd == "ready":
            self.post("ready", ready=not (args and args[0] in ("no", "off", "false")))
        elif cmd == "learn":
            self.post("learning", learning=not (args and args[0] in ("no", "off", "false")))
        elif cmd == "start":
            self.post("start", at=round(self.shared_now() + START_LEAD_MS))
        elif cmd == "pause":
            self.post("pause", rep=rep)
        elif cmd == "resume":
            self.post("resume", at=round(self.shared_now() + RESUME_LEAD_MS))
        elif cmd == "what":
            figure = next((a for a in args if not a.isdigit()), "salida")
            self.post("what", figure=figure, rep=rep, at=round(self.shared_now() + 6000))
        elif cmd == "stop":
            self.post("stop")
        elif cmd == "rate":
            self.post("rated")
        elif cmd == "send":
            if args:
                self.offer(args[0])
            else:
                self.log("send <track/sequence>")
        else:
            self.log(f"unknown: {cmd}")
        return None


# ---------- the wire: listening (UDP and HTTP) or dialing a phone (UDP) ----------


class Listener:
    """Listens on one port for a phone (UDP) or a browser (HTTP POST /pair, /clock); answers
    the clock exchange at the socket."""

    def __init__(self, pair: Pair, host: str = "0.0.0.0", port: int = syncpeer.DEFAULT_PORT):
        self.pair = pair
        self.clock = syncpeer.Peer(pair.key, log=lambda _: None)
        self.stop = threading.Event()
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((host, port))
        self.port = self.udp.getsockname()[1]
        self.addr = None
        self.queue: list[bytes] = []
        self.qlock = threading.Lock()
        pair.wire = self.send
        self.http = self.make_http(host)
        self.threads = [
            threading.Thread(target=self.serve_udp, daemon=True),
            threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.2}),
            threading.Thread(target=self.ticks, daemon=True),
        ]
        self.threads[1].daemon = True
        for th in self.threads:
            th.start()

    def send(self, packet: bytes) -> None:
        if self.addr is not None:
            with contextlib.suppress(OSError):
                self.udp.sendto(packet, self.addr)
        else:
            with self.qlock:
                self.queue.append(packet)
                del self.queue[:-2000]

    def take(self, data: bytes, t2: int, via: str, addr=None) -> bytes | None:
        message = open_packet(self.pair.key, data)
        if message is None:
            self.clock.bad += 1
            return None
        if message.get("type") in ("clock", "report"):
            return self.clock.answer(data, t2, via)
        if via == "udp":
            self.addr = addr
        elif message.get("type") != "poll":
            self.addr = None
        if message.get("type") != "poll":
            self.pair.receive(message)
        return b""

    def serve_udp(self) -> None:
        self.udp.settimeout(0.3)
        while not self.stop.is_set():
            try:
                data, addr = self.udp.recvfrom(65536)
            except TimeoutError:
                continue
            except OSError:
                if self.stop.is_set():
                    return
                continue
            t2 = syncpeer.now_us()
            reply = self.take(data, t2, "udp", addr)
            if reply:
                self.udp.sendto(reply, addr)

    def ticks(self) -> None:
        while not self.stop.is_set():
            self.pair.tick()
            time.sleep(0.05)

    def make_http(self, host: str):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        listener = self

        class Handler(BaseHTTPRequestHandler):
            # Kept alive: a browser polls every 60 ms, and a connection each time runs Windows
            # out of sockets during a drill transfer.
            protocol_version = "HTTP/1.1"

            def _head(self, code: int, length: int = 0) -> None:
                self.send_response(code)
                self.send_header("Access-Control-Allow-Origin", "*")
                self.send_header("Access-Control-Allow-Headers", "Content-Type")
                self.send_header("Access-Control-Allow-Private-Network", "true")
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(length))
                self.end_headers()

            def do_OPTIONS(self) -> None:  # noqa: N802
                self._head(204)

            def do_GET(self) -> None:  # noqa: N802
                body = b"tango sync pair\n"
                self._head(200, len(body))
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                t2 = syncpeer.now_us()
                if self.path == "/clock":
                    reply = listener.take(data, t2, "http")
                    if reply is None:
                        self._head(403)
                        return
                    self._head(200 if reply else 204, len(reply))
                    self.wfile.write(reply)
                    return
                if self.path != "/pair":
                    self._head(404)
                    return
                bad = 0
                for line in data.split(b"\n"):
                    if line.strip() and listener.take(line.strip(), t2, "http") is None:
                        bad += 1
                if bad and bad == len([x for x in data.split(b"\n") if x.strip()]):
                    self._head(403)
                    return
                with listener.qlock:
                    out = b"\n".join(listener.queue)
                    listener.queue.clear()
                self._head(200, len(out))
                self.wfile.write(out)

            def log_message(self, *args) -> None:
                pass

        server = ThreadingHTTPServer((host, self.port), Handler)
        server.daemon_threads = True
        return server

    def close(self) -> None:
        self.pair.close()
        time.sleep(0.05)
        self.stop.set()
        self.http.shutdown()
        self.http.server_close()
        self.udp.close()
        for th in self.threads:
            th.join(timeout=2)


def exchange(host: str, port: int, key: str, count: int = 40, gap_s: float = 0.025) -> list:
    """The dialer's clock exchange with a phone: `count` round trips over UDP from a socket of
    its own, as ClockLink.java makes them."""
    samples = []
    run = int.from_bytes(secrets.token_bytes(3), "big")
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.settimeout(0.5)
        prev = None
        for seq in range(1, count + 1):
            message = {"v": 1, "type": "clock", "run": run, "seq": seq}
            if prev:
                message["prev"] = prev
            t1 = syncpeer.now_us()
            message["t1"] = t1
            sock.sendto(seal(key, message), (host, port))
            try:
                data, _ = sock.recvfrom(4096)
            except (TimeoutError, OSError):
                prev = None
                continue
            t4 = syncpeer.now_us()
            reply = open_packet(key, data)
            if reply and reply.get("seq") == seq and reply.get("t1") == t1:
                prev = {"seq": seq, "t1": t1, "t2": reply["t2"], "t3": reply["t3"], "t4": t4}
                samples.append(syncpeer.Sample(**prev))
            time.sleep(gap_s)
    return samples


class Dialer:
    """Dials a phone that shows a code: UDP to it, the clock exchange against it."""

    def __init__(self, pair: Pair, host: str, port: int) -> None:
        self.pair = pair
        self.host, self.port = host, port
        self.stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.settimeout(0.3)
        pair.wire = lambda packet: self.sock.sendto(packet, (host, port))
        self.stats: dict = {}
        self.threads = [
            threading.Thread(target=self.serve, daemon=True),
            threading.Thread(target=self.ticks, daemon=True),
            threading.Thread(target=self.clock, daemon=True),
        ]
        for th in self.threads:
            th.start()
        pair.start()

    def serve(self) -> None:
        while not self.stop.is_set():
            try:
                data, _ = self.sock.recvfrom(65536)
            except (TimeoutError, OSError):
                continue
            message = open_packet(self.pair.key, data)
            if message is not None:
                self.pair.receive(message)

    def ticks(self) -> None:
        while not self.stop.is_set():
            self.pair.tick()
            time.sleep(0.05)

    def clock(self) -> None:
        """40 round trips at pairing, 10 every 10 s after (SPEC 11, "Clock")."""
        count = 40
        while not self.stop.is_set():
            samples = exchange(self.host, self.port, self.pair.key, count=count)
            stats = syncpeer.exchange_stats(samples)
            if stats.get("n"):
                self.stats = stats
                with self.pair.lock:
                    self.pair.offset = stats["offset"]
                why = syncpeer.verdict(stats)
                self.pair.log(
                    f"clock: {stats['n']} round trips, least {stats['least']:.1f} ms, the 8 best "
                    f"agree within {stats['agree']:.2f} ms"
                    + (f": pairing would refuse: {why}" if why and count == 40 else "")
                )
            count = 10
            self.stop.wait(10)

    def close(self) -> None:
        self.pair.close()
        time.sleep(0.05)
        self.stop.set()
        self.sock.close()
        for th in self.threads:
            th.join(timeout=2)
