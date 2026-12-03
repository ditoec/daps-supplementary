#!/usr/bin/env python3
"""User-space link shaper for the hand-off channel (runbook item 3.4).

A TCP forwarder: it listens on an internal address, forwards every connection to a target, and
shapes each direction separately with a token bucket (rate) followed by a fixed one-way delay
(half the profile's added RTT). No root, no ``tc``: it runs inside a research container.

Direction names: **up** is client → target (the connecting side sends, as DapsSend does when it
pushes a hand-off), **down** is target → client.

    python tools/shaper.py --profile home100m40ms --bind <internal-ip> --port 47110 \
        --target <internal-ip>:47120

Profiles (research plan §6, "application-level link shaping"):

    local              no shaping (pass-through)
    10g                10 Gbit/s both ways, no added delay
    1g                 1 Gbit/s both ways, no added delay
    home100m40ms       100 Mbit/s both ways, 40 ms added RTT   (reference home link)
    home20u100d60ms    20 Mbit/s up, 100 Mbit/s down, 60 ms added RTT

The added delay is on top of the real link's RTT. The acceptance in runbook 3.4 (goodput within
±5 % of target, RTT within ±2 ms, 30 transfers at 1 MB and 50 MB) is measured on the Sparks with
tools/linkprobe.py through this shaper; the unit tests here only check the mechanism on loopback.
"""
from __future__ import annotations

import argparse
import collections
import socket
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import netutil  # noqa: E402

MBIT = 1_000_000 / 8  # bytes per second in one Mbit/s


@dataclass(frozen=True)
class Profile:
    name: str
    up_bps: float | None      # bytes/s client -> target; None = unshaped
    down_bps: float | None    # bytes/s target -> client
    rtt_ms: float = 0.0       # added round-trip time, split evenly over the two directions

    @property
    def one_way_s(self) -> float:
        return self.rtt_ms / 2000.0


PROFILES: dict[str, Profile] = {
    "local": Profile("local", None, None, 0.0),
    "10g": Profile("10g", 10_000 * MBIT, 10_000 * MBIT, 0.0),
    "1g": Profile("1g", 1_000 * MBIT, 1_000 * MBIT, 0.0),
    "home100m40ms": Profile("home100m40ms", 100 * MBIT, 100 * MBIT, 40.0),
    "home20u100d60ms": Profile("home20u100d60ms", 20 * MBIT, 100 * MBIT, 60.0),
}


def custom(up_mbps: float | None, down_mbps: float | None, rtt_ms: float) -> Profile:
    return Profile(f"custom-{up_mbps}u{down_mbps}d{rtt_ms}ms",
                   None if up_mbps is None else up_mbps * MBIT,
                   None if down_mbps is None else down_mbps * MBIT, rtt_ms)


class TokenBucket:
    """Classic token bucket: ``rate`` bytes/s, capacity ``burst`` bytes."""

    def __init__(self, rate: float | None, burst: float | None = None, clock=time.monotonic, sleep=time.sleep):
        self.rate = rate
        # 2 ms of tokens (at least 16 KiB): small enough to keep goodput accurate on 1 MB transfers
        self.burst = burst if burst is not None else (max(16384.0, rate * 0.002) if rate else 0.0)
        self.tokens = self.burst
        self.clock, self.sleep = clock, sleep
        self.t = clock()

    def _refill(self) -> None:
        now = self.clock()
        self.tokens = min(self.burst, self.tokens + (now - self.t) * self.rate)
        self.t = now

    def consume(self, n: int) -> float:
        """Block until ``n`` bytes may pass; returns the time waited. n may exceed the burst."""
        if self.rate is None:
            return 0.0
        waited = 0.0
        self._refill()
        self.tokens -= n                      # go into debt, then wait it off
        if self.tokens < 0:
            w = -self.tokens / self.rate
            self.sleep(w)
            waited += w
            self._refill()
        return waited


class _Pipe:
    """One direction: read -> token bucket -> delay line -> write."""

    CHUNK = 16384

    def __init__(self, src: socket.socket, dst: socket.socket, rate: float | None, delay_s: float):
        self.src, self.dst, self.delay = src, dst, delay_s
        self.bucket = TokenBucket(rate)
        self.q: collections.deque = collections.deque()
        self.cv = threading.Condition()
        self.done = False
        self.bytes = 0

    def reader(self) -> None:
        try:
            while True:
                b = self.src.recv(self.CHUNK)
                if not b:
                    break
                self.bucket.consume(len(b))
                with self.cv:
                    self.q.append((time.monotonic() + self.delay, b))
                    self.cv.notify()
        except OSError:
            pass
        finally:
            with self.cv:
                self.done = True
                self.cv.notify()

    def writer(self) -> None:
        try:
            while True:
                with self.cv:
                    while not self.q and not self.done:
                        self.cv.wait()
                    if not self.q and self.done:
                        break
                    release, b = self.q.popleft()
                d = release - time.monotonic()
                if d > 0:
                    time.sleep(d)
                self.dst.sendall(b)
                self.bytes += len(b)
        except OSError:
            pass
        finally:
            try:
                self.dst.shutdown(socket.SHUT_WR)
            except OSError:
                pass


class Shaper:
    """A shaping forwarder. ``start()`` returns the bound (addr, port)."""

    def __init__(self, profile: Profile, bind: str, port: int, target: tuple[str, int],
                 port_range: tuple[int, int] | None = None, source: str | None = None):
        self.profile, self.target, self.source = profile, target, source
        self.sock = netutil.listen(bind, port, port_range)
        self.addr = self.sock.getsockname()[:2]
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.connections = 0

    def start(self) -> tuple[str, int]:
        t = threading.Thread(target=self._accept, daemon=True)
        t.start()
        self._threads.append(t)
        return self.addr

    def _accept(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                c, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            self.connections += 1
            threading.Thread(target=self._serve, args=(c,), daemon=True).start()

    def _serve(self, c: socket.socket) -> None:
        try:
            u = netutil.connect(self.target, bind=self.source, timeout=None)
        except OSError:
            c.close()
            return
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        up = _Pipe(c, u, self.profile.up_bps, self.profile.one_way_s)
        down = _Pipe(u, c, self.profile.down_bps, self.profile.one_way_s)
        ts = [threading.Thread(target=f, daemon=True) for f in (up.reader, up.writer, down.reader, down.writer)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        c.close()
        u.close()

    def stop(self) -> None:
        self._stop.set()
        self.sock.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--profile", choices=sorted(PROFILES), default="home100m40ms")
    ap.add_argument("--bind", required=True, help="internal address to listen on (never 0.0.0.0)")
    ap.add_argument("--port", type=int, required=True)
    ap.add_argument("--port-range", default=f"{netutil.DEFAULT_PORT_RANGE[0]}-{netutil.DEFAULT_PORT_RANGE[1]}")
    ap.add_argument("--target", required=True, help="host:port of the hand-off receiver (internal)")
    ap.add_argument("--source", default=None, help="internal source address for the upstream connection")
    a = ap.parse_args(argv)
    lo, hi = (int(x) for x in a.port_range.split("-"))
    host, port = a.target.rsplit(":", 1)
    s = Shaper(PROFILES[a.profile], a.bind, a.port, (host, int(port)), (lo, hi), a.source)
    print(f"shaper {a.profile} listening on port {s.start()[1]}", flush=True)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        s.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
