"""`tango sync peer`: the computer's end of the clock exchange (SPEC 11, "Clock"; P18 item 3a).

Stage A of P18 has one phone: the computer stands in for the partner's phone. The phone's Sync
lab sends requests and this answers them, so the link, its key and its clock exchange are
measured before a second phone exists.

The protocol is the phones' own (``ClockLink.java`` on Android, ``app/clocklink.js`` in a
browser). A packet is 64 hex digits of HMAC-SHA256 under the session key, then the JSON they
cover; a packet whose code does not match is dropped. A request ``{"type": "clock", "run",
"seq", "t1", "prev"}`` is answered with ``{"type": "clock", "run", "seq", "t1", "t2", "t3"}``:
t2 when it arrived and t3 when the answer left, on this computer's monotonic clock, in
microseconds. ``prev`` is the request's previous round trip with all four stamps, and a
``{"type": "report", "prev"}`` packet ends a run, so this end can print what the phone
measured. Over UDP (the app) or as an HTTP POST to ``/clock`` on the same port number (a
browser, which has no UDP), with the same packets.

What a run of round trips gives (``exchange_stats``): the round trip ``(t4 - t1) - (t3 - t2)``
and the offset ``((t2 - t1) + (t3 - t4)) / 2`` (the peer's clock minus the phone's) of each;
of the 8 with the shortest round trip, the median offset and how far apart they are. Pairing
refuses a least round trip over 30 ms or 8 best that disagree by more than 5 ms (``verdict``).
Runs repeated over minutes give the rate difference between the two clocks (``drift``).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import socket
import statistics
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KEY_ALPHABET = "abcdefghijkmnpqrstuvwxyz23456789"  # no l, o, 0 or 1 to misread
KEY_LENGTH = 12
DEFAULT_PORT = 47100
BEST = 8
MAX_LEAST_RTT_MS = 30.0
MAX_AGREE_MS = 5.0


def now_us() -> int:
    """The monotonic clock the stamps are taken on, in microseconds."""
    return time.perf_counter_ns() // 1000


def new_key() -> str:
    return "".join(secrets.choice(KEY_ALPHABET) for _ in range(KEY_LENGTH))


def show_key(key: str) -> str:
    return "-".join(key[i : i + 4] for i in range(0, len(key), 4))


def clean_key(text: str) -> str:
    return "".join(c for c in text.lower() if c not in "- ")


def mac(key: str, body: bytes) -> str:
    return hmac.new(key.encode(), body, hashlib.sha256).hexdigest()


def seal(key: str, message: dict) -> bytes:
    body = json.dumps(message, separators=(",", ":")).encode()
    return mac(key, body).encode() + body


def open_packet(key: str, data: bytes) -> dict | None:
    """The message of a packet whose code matches the key, or None."""
    if len(data) <= 64:
        return None
    body = data[64:]
    if not hmac.compare_digest(data[:64], mac(key, body).encode()):
        return None
    try:
        message = json.loads(body)
    except ValueError:
        return None
    return message if isinstance(message, dict) else None


@dataclass(frozen=True)
class Sample:
    seq: int
    t1: float
    t2: float
    t3: float
    t4: float

    @property
    def rtt_ms(self) -> float:
        return ((self.t4 - self.t1) - (self.t3 - self.t2)) / 1000.0

    @property
    def offset_ms(self) -> float:
        return ((self.t2 - self.t1) + (self.t3 - self.t4)) / 2000.0


def _percentile(sorted_values: list[float], q: float) -> float:
    i = min(len(sorted_values) - 1, max(0, round(q * (len(sorted_values) - 1))))
    return sorted_values[i]


def exchange_stats(samples: list[Sample], best: int = BEST) -> dict:
    """Round trips (least, median, 95th percentile) and the offset from the `best` shortest."""
    if not samples:
        return {"n": 0}
    by_rtt = sorted(samples, key=lambda s: s.rtt_ms)
    top = by_rtt[:best]
    rtts = [s.rtt_ms for s in by_rtt]
    offsets = [s.offset_ms for s in top]
    return {
        "n": len(samples),
        "least": rtts[0],
        "median": statistics.median(rtts),
        "p95": _percentile(rtts, 0.95),
        "offset": statistics.median(offsets),
        "agree": max(offsets) - min(offsets),
        "best": len(top),
        "at": statistics.fmean(s.t1 for s in top) / 1000.0,  # the phone's clock, ms
    }


def verdict(stats: dict) -> str:
    """'' when pairing would go ahead, else why not (SPEC 11, "Clock")."""
    if stats.get("n", 0) < BEST:
        return f"only {stats.get('n', 0)} answers of the {BEST} needed"
    if stats["least"] > MAX_LEAST_RTT_MS:
        return f"least round trip {stats['least']:.1f} ms, over {MAX_LEAST_RTT_MS:g}"
    if stats["agree"] > MAX_AGREE_MS:
        return f"the {BEST} best disagree by {stats['agree']:.1f} ms, over {MAX_AGREE_MS:g}"
    return ""


def drift(points: list[tuple[float, float]]) -> dict:
    """Runs' (time ms, offset ms): the rate difference in parts per million and the scatter of
    the offsets around that line (standard deviation, ms)."""
    if len(points) < 2:
        return {"runs": len(points)}
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx if sxx else 0.0
    residuals = [y - (my + slope * (x - mx)) for x, y in zip(xs, ys, strict=True)]
    return {
        "runs": len(points),
        "span_s": (max(xs) - min(xs)) / 1000.0,
        "rate_ppm": slope * 1e6,
        "scatter": statistics.pstdev(residuals),
        "moved": ys[-1] - ys[0],
    }


@dataclass
class Run:
    via: str
    samples: dict[int, Sample] = field(default_factory=dict)
    last: float = 0.0
    done: bool = False


class Peer:
    """Answers clock requests and prints each run of round trips the phone made."""

    def __init__(self, key: str, delay_ms: float = 0.0, log: Callable[[str], None] = print) -> None:
        self.key = clean_key(key)
        self.delay_ms = delay_ms
        self.log = log
        self.runs: dict[object, Run] = {}
        self.finished: list[dict] = []
        self.bad = 0
        self.lock = threading.Lock()

    def answer(self, data: bytes, t2: int, via: str) -> bytes | None:
        """The answer to a packet that arrived at `t2`: None for a wrong key, empty bytes for a
        packet that needs no answer (a report)."""
        message = open_packet(self.key, data)
        if message is None:
            with self.lock:
                self.bad += 1
            return None
        with self.lock:
            run = self.runs.setdefault(message.get("run"), Run(via))
            run.last = time.monotonic()
            prev = message.get("prev")
            if isinstance(prev, dict):
                try:
                    s = Sample(*(prev[k] for k in ("seq", "t1", "t2", "t3", "t4")))
                    run.samples[s.seq] = s
                except (KeyError, TypeError):
                    pass
            if message.get("type") == "report":
                run.done = True
                return b""  # taken, nothing to answer
        if message.get("type") != "clock":
            return b""
        reply = {
            "v": 1,
            "type": "clock",
            "run": message.get("run"),
            "seq": message.get("seq"),
            "t1": message.get("t1"),
            "t2": t2,
        }
        reply["t3"] = now_us()
        packet = seal(self.key, reply)
        if self.delay_ms:  # a slow network: the answer leaves late, after its stamp
            time.sleep(self.delay_ms / 1000.0)
        return packet

    def flush(self, idle_s: float = 2.0) -> list[dict]:
        """Report the runs that have ended (a report packet, or `idle_s` of silence)."""
        out = []
        with self.lock:
            for rid, run in list(self.runs.items()):
                if run.done or time.monotonic() - run.last > idle_s:
                    del self.runs[rid]
                    if run.samples:
                        stats = exchange_stats(list(run.samples.values()))
                        stats["via"] = run.via
                        self.finished.append(stats)
                        out.append(stats)
        for stats in out:
            self.log(self.describe(stats))
        return out

    def describe(self, stats: dict) -> str:
        why = verdict(stats)
        line = (
            f"run {len(self.finished)} ({stats['via']}): {stats['n']} round trips; "
            f"least {stats['least']:.1f} ms, median {stats['median']:.1f}, "
            f"95th {stats['p95']:.1f}; the {stats['best']} best agree within "
            f"{stats['agree']:.2f} ms: {'pairing would refuse: ' + why if why else 'pass'}"
        )
        if len(self.finished) >= 2:
            d = drift([(s["at"], s["offset"]) for s in self.finished])
            line += (
                f"\n  over {d['span_s'] / 60:.1f} min ({d['runs']} runs): the offset moved "
                f"{d['moved']:+.2f} ms; rate difference {d['rate_ppm']:+.1f} ppm; scatter "
                f"{d['scatter']:.2f} ms around it"
            )
        return line


def serve_udp(peer: Peer, sock: socket.socket, stop: threading.Event) -> None:
    sock.settimeout(0.5)
    while not stop.is_set():
        try:
            data, addr = sock.recvfrom(4096)
        except TimeoutError:
            peer.flush()
            continue
        except OSError:
            if stop.is_set():
                return
            continue  # Windows reports a closed far port on the next receive
        t2 = now_us()
        reply = peer.answer(data, t2, "socket")
        if reply:
            sock.sendto(reply, addr)
        peer.flush()


def http_server(peer: Peer, host: str, port: int) -> ThreadingHTTPServer:
    """POST /clock with a packet, answered with a packet; open to any page (CORS)."""

    class Handler(BaseHTTPRequestHandler):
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
            body = b"tango sync peer\n"
            self._head(200, len(body))
            self.wfile.write(body)

        def do_POST(self) -> None:  # noqa: N802
            data = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            t2 = now_us()
            if self.path != "/clock":
                self._head(404)
                return
            reply = peer.answer(data, t2, "http")
            if reply is None:
                self._head(403)
                return
            self._head(200 if reply else 204, len(reply))
            self.wfile.write(reply)
            peer.flush()

        def log_message(self, *args) -> None:
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def local_addresses() -> list[str]:
    """This computer's IPv4 addresses a phone on the same network could reach."""
    found: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(str(info[4][0]))
    except OSError:
        pass
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("10.255.255.255", 1))  # sends nothing: picks the outgoing interface
        found.add(probe.getsockname()[0])
    except OSError:
        pass
    finally:
        probe.close()
    return sorted(a for a in found if not a.startswith(("127.", "169.254.", "0.")))


class Running:
    """A peer listening on UDP and HTTP; `close()` stops both."""

    def __init__(self, peer: Peer, host: str = "0.0.0.0", port: int = DEFAULT_PORT) -> None:
        self.peer = peer
        self.stop = threading.Event()
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind((host, port))
        self.port = self.udp.getsockname()[1]
        self.http = http_server(peer, host, self.port)
        self.threads = [
            threading.Thread(target=serve_udp, args=(peer, self.udp, self.stop), daemon=True),
            threading.Thread(target=self.http.serve_forever, kwargs={"poll_interval": 0.2}),
        ]
        self.threads[1].daemon = True
        for t in self.threads:
            t.start()

    def close(self) -> None:
        self.stop.set()
        self.http.shutdown()
        self.http.server_close()
        self.udp.close()
        for t in self.threads:
            t.join(timeout=2)
