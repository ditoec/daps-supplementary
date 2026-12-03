#!/usr/bin/env python3
"""Link probe (runbook §2.3): goodput and RTT between two workers, per direction.

On the receiving worker (inside a research container, internal interface only):

    python tools/linkprobe.py serve --bind <internal-ip> --port 47101

On the sending worker, for every pair:

    python tools/linkprobe.py probe --a spark1 --b spark2 --target <internal-ip>:47101 \
        --bind <internal-ip> --out experiments/configs/links_measured.json

``probe`` measures, ``--reps`` times each (default 30):
* RTT: one-byte ping-pong on an open connection (TCP_NODELAY);
* goodput up (a -> b) and down (b -> a) for each size in ``--sizes-mb`` (default 1, 50, 500):
  bytes / (time from the first byte sent to the receiver's acknowledgement of the last byte).

Results are merged into ``--out`` under the pair key ``"a|b"``. Workers are written by their
labels only (spark1 … spark6, or a RunPod card name); addresses are never written to the file.
The file is both a result (the real links) and an input (the simulator and policy D's link term).
"""
from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import socket
import statistics
import struct
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import netutil  # noqa: E402

SCHEMA = "daps.links_measured/v1"
DEFAULT_SIZES_MB = (1, 50, 500)
DEFAULT_REPS = 30
MB = 1_000_000
_BLOCK = bytes(1 << 20)  # zeros; content does not matter for goodput

# ---------------------------------------------------------------- server


def _handle(c: socket.socket) -> None:
    c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    try:
        while True:
            try:
                line = netutil.recv_line(c)
            except ConnectionError:
                return
            req = json.loads(line)
            op = req["op"]
            if op == "ping":
                n = int(req["n"])
                for _ in range(n):
                    c.sendall(netutil.recv_exact(c, 1))
            elif op == "up":            # client sends `size` bytes, server acks with 8 bytes
                size = int(req["size"])
                left = size
                while left:
                    b = c.recv(min(1 << 20, left))
                    if not b:
                        raise ConnectionError("short upload")
                    left -= len(b)
                c.sendall(struct.pack(">Q", size))
            elif op == "down":          # server sends `size` bytes after the request line
                size = int(req["size"])
                left = size
                while left:
                    n = min(len(_BLOCK), left)
                    c.sendall(_BLOCK[:n])
                    left -= n
            elif op == "bye":
                return
            else:
                raise ValueError(f"unknown op {op!r}")
    finally:
        c.close()


class Server:
    def __init__(self, bind: str, port: int, port_range: tuple[int, int] | None = None):
        self.sock = netutil.listen(bind, port, port_range)
        self.addr = self.sock.getsockname()[:2]
        self._stop = threading.Event()

    def start(self) -> tuple[str, int]:
        threading.Thread(target=self._loop, daemon=True).start()
        return self.addr

    def _loop(self) -> None:
        self.sock.settimeout(0.2)
        while not self._stop.is_set():
            try:
                c, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            threading.Thread(target=_handle, args=(c,), daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        self.sock.close()


# ---------------------------------------------------------------- client


def _req(s: socket.socket, **kw) -> None:
    s.sendall(json.dumps(kw).encode() + b"\n")


def measure_rtt(s: socket.socket, reps: int) -> list[float]:
    _req(s, op="ping", n=reps)
    out = []
    for _ in range(reps):
        t0 = time.perf_counter()
        s.sendall(b"p")
        netutil.recv_exact(s, 1)
        out.append((time.perf_counter() - t0) * 1000.0)
    return out


def measure_up(s: socket.socket, size: int) -> float:
    """Goodput in Mbit/s for one upload of ``size`` bytes."""
    _req(s, op="up", size=size)
    t0 = time.perf_counter()
    left = size
    while left:
        n = min(len(_BLOCK), left)
        s.sendall(_BLOCK[:n])
        left -= n
    (got,) = struct.unpack(">Q", netutil.recv_exact(s, 8))
    dt = time.perf_counter() - t0
    if got != size:
        raise ConnectionError(f"server acknowledged {got} of {size} bytes")
    return size * 8 / dt / 1e6


def measure_down(s: socket.socket, size: int) -> float:
    t0 = time.perf_counter()
    _req(s, op="down", size=size)
    left = size
    while left:
        b = s.recv(min(1 << 20, left))
        if not b:
            raise ConnectionError("short download")
        left -= len(b)
    return size * 8 / (time.perf_counter() - t0) / 1e6


def _summary(xs: list[float]) -> dict:
    qs = statistics.quantiles(xs, n=4) if len(xs) >= 2 else [xs[0]] * 3
    return {"n": len(xs), "median": statistics.median(xs), "q1": qs[0], "q3": qs[2],
            "min": min(xs), "max": max(xs), "samples": xs}


def probe(target: tuple[str, int], bind: str | None, sizes_mb=DEFAULT_SIZES_MB, reps: int = DEFAULT_REPS,
          size_unit: int = MB) -> dict:
    """Measure one pair. ``size_unit`` is 1 MB; tests pass a smaller unit to stay fast."""
    s = netutil.connect(target, bind=bind, timeout=600)
    try:
        rtt = measure_rtt(s, reps)
        gp = {}
        for mb in sizes_mb:
            size = int(mb * size_unit)
            up = [measure_up(s, size) for _ in range(reps)]
            down = [measure_down(s, size) for _ in range(reps)]
            gp[f"{mb}MB"] = {"bytes": size, "up_mbps": _summary(up), "down_mbps": _summary(down)}
        _req(s, op="bye")
    finally:
        s.close()
    return {"rtt_ms": _summary(rtt), "goodput": gp}


def probe_http(base: str, token: str, sizes_mb=(1, 50), reps: int = 10, size_unit: int = MB,
               chunk_bytes: int | None = None) -> dict:
    """Gap E5: measure a remote worker through its hand-off server's probe paths (behind the token), over the same
    path the hand-offs take (HTTPS through the RunPod proxy, or plain HTTP on the fallback). RTT is the time of a
    small request on a kept-alive connection (an HTTP round trip, including the proxy). Sizes above the hand-off
    chunk size go as sequential chunk-sized requests, as the hand-offs do, so no request exceeds the proxy's limits;
    goodput is the whole size over the whole time."""
    import http.client
    import urllib.parse

    u = urllib.parse.urlsplit(base)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    port = u.port or (443 if u.scheme == "https" else 80)
    pre = u.path.rstrip("/") + f"/t/{token}/probe"
    cb = chunk_bytes or int(float(os.environ.get("DAPS_HANDOFF_CHUNK_MB", "16")) * (1 << 20))
    c = cls(u.hostname, port, timeout=120)

    def req(method, path, body=None, expect=(200, 204)):
        h = {"Content-Length": str(len(body))} if body is not None else {}
        c.request(method, pre + path, body=body, headers=h)
        r = c.getresponse()
        data = r.read()
        if r.status not in expect:
            raise ConnectionError(f"probe {method} {path.split('?')[0]}: HTTP {r.status}")
        return data

    try:
        req("GET", "/ping")                                   # warm the connection (TLS, proxy)
        rtt = []
        for _ in range(reps):
            t0 = time.perf_counter()
            req("GET", "/ping")
            rtt.append((time.perf_counter() - t0) * 1000.0)
        gp = {}
        for mb in sizes_mb:
            size = int(mb * size_unit)
            parts = [min(cb, size - i) for i in range(0, size, cb)] or [0]
            up, down = [], []
            for _ in range(reps):
                t0 = time.perf_counter()
                for n in parts:
                    req("PUT", "/sink", bytes(n))
                up.append(size * 8 / (time.perf_counter() - t0) / 1e6)
                t0 = time.perf_counter()
                got = sum(len(req("GET", f"/source?bytes={n}")) for n in parts)
                if got != size:
                    raise ConnectionError(f"short download {got} of {size}")
                down.append(size * 8 / (time.perf_counter() - t0) / 1e6)
            gp[f"{mb}MB"] = {"bytes": size, "up_mbps": _summary(up), "down_mbps": _summary(down)}
    finally:
        c.close()
    return {"rtt_ms": _summary(rtt), "goodput": gp, "rtt_kind": "http_request", "chunk_bytes": cb}


def merge_into(out: Path, a: str, b: str, result: dict, meta: dict) -> dict:
    """Add one pair to the links file (keyed "a|b"; a is the sender for 'up')."""
    for label in (a, b):
        if not label.replace("-", "").replace("_", "").isalnum():
            raise ValueError(f"worker label {label!r}: use a label like spark1, not an address")
    data = json.loads(out.read_text()) if out.exists() else {"schema": SCHEMA, "pairs": {}}
    if data.get("schema") != SCHEMA:
        raise ValueError(f"{out} has schema {data.get('schema')!r}, expected {SCHEMA}")
    data["pairs"][f"{a}|{b}"] = {**result, **meta}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1) + "\n")
    return data


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    rng = f"{netutil.DEFAULT_PORT_RANGE[0]}-{netutil.DEFAULT_PORT_RANGE[1]}"
    p = sub.add_parser("serve")
    p.add_argument("--bind", required=True, help="internal address (never 0.0.0.0)")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--port-range", default=rng)
    p = sub.add_parser("probe")
    p.add_argument("--a", required=True, help="label of this (sending) worker, e.g. spark1")
    p.add_argument("--b", required=True, help="label of the serving worker, e.g. spark2")
    p.add_argument("--target", required=True, help="internal-ip:port of the server")
    p.add_argument("--bind", default=None, help="internal source address of this worker")
    p.add_argument("--sizes-mb", default=",".join(map(str, DEFAULT_SIZES_MB)))
    p.add_argument("--reps", type=int, default=DEFAULT_REPS)
    p.add_argument("--shaper-profile", default="none", help="profile in the path, if any (recorded)")
    p.add_argument("--run-id", default=None)
    p.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[1] / "experiments" / "configs"
                   / "links_measured.json")
    p = sub.add_parser("probe-http", help="gap E5: a remote worker through its hand-off server (token)")
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.add_argument("--target", required=True, help="https://<pod>-47103.proxy.runpod.net (no token in the URL)")
    p.add_argument("--token-file", type=Path, required=True)
    p.add_argument("--sizes-mb", default="1,50")
    p.add_argument("--reps", type=int, default=10)
    p.add_argument("--run-id", default=None)
    p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "probe-http":
        if "/t/" in a.target:
            raise SystemExit("give the token with --token-file, not in the URL")
        sizes = [float(x) if "." in x else int(x) for x in a.sizes_mb.split(",")]
        res = probe_http(a.target, a.token_file.read_text().strip(), sizes, a.reps)
        meta = {"measured_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"), "reps": a.reps,
                "sizes_mb": sizes, "transport": a.target.split(":", 1)[0], "run_id": a.run_id,
                "daps_commit": os.environ.get("DAPS_GIT_COMMIT")}
        merge_into(a.out, a.a, a.b, res, meta)
        print(f"{a.a}|{a.b}: rtt median {res['rtt_ms']['median']:.1f} ms -> {a.out}")
        return 0
    if a.cmd == "serve":
        lo, hi = (int(x) for x in a.port_range.split("-"))
        srv = Server(a.bind, a.port, (lo, hi))
        print(f"linkprobe serving on port {srv.start()[1]}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            srv.stop()
        return 0
    host, port = a.target.rsplit(":", 1)
    sizes = [float(x) if "." in x else int(x) for x in a.sizes_mb.split(",")]
    res = probe((host, int(port)), a.bind, sizes, a.reps)
    meta = {"measured_utc": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "reps": a.reps, "sizes_mb": sizes, "shaper_profile": a.shaper_profile, "run_id": a.run_id,
            "daps_commit": os.environ.get("DAPS_GIT_COMMIT")}
    merge_into(a.out, a.a, a.b, res, meta)
    print(f"{a.a}|{a.b}: rtt median {res['rtt_ms']['median']:.3f} ms -> {a.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
