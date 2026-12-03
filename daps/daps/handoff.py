"""Committed, job-bound hand-offs between sub-jobs (runbook §1 and item 3.2).

A hand-off is the value on one cut edge: a LATENT, IMAGE, MASK or plain CONDITIONING (or a small
scalar). It travels as a safetensors file whose metadata names the job, the hand-off and the
digest

    digest = SHA-256( lp(job_id) ‖ lp(handoff_id) ‖ payload_bytes )

where ``lp(x)`` is x prefixed with its 8-byte big-endian length (as ``trajver.commit`` does, so
the concatenation is unambiguous) and ``payload_bytes`` are the tensor bytes in canonical form:

    lp(kind) ‖ lp(canonical JSON of the non-tensor fields) ‖
    for each tensor, by name:  lp(name) ‖ lp(dtype) ‖ lp(shape) ‖ raw little-endian bytes

Dtype, shape and the non-tensor fields (for example a latent's ``batch_index``) are inside the
digest, so a receiver cannot be given the same bytes under another interpretation.

The sending provider puts each digest into its sub-job's Merkle root (``trajver.commit``), next
to the trajectory roots of its samplers (:func:`subjob_commitment`). The receiver recomputes the
digest and rejects the hand-off (failing its sub-job) when

* the bytes, dtype, shape or fields were changed in transit (recomputed digest ≠ stated digest);
* it was made for another job or another edge (a replay of an earlier hand-off, AD6 as a
  resubmitted file), because the job ID and hand-off ID are inside the digest;
* the digest is not the one the sender committed (when the coordinator passes the committed
  digest, or a Merkle inclusion proof against the sender's root).

What the receiver cannot see is a provider that *re-binds* an old tensor to the new job, i.e.
computes a fresh, valid digest over stale content. That is a wrong output of the sending sub-job,
caught by re-executing that sub-job from its own committed inputs (C5 assumption A1).
"""
from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import re
import threading
import time
import urllib.parse
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import torch
from safetensors.torch import load as st_load
from safetensors.torch import save as st_save
from trajver.commit import LEAF_PREFIX, dtype_name, inclusion_proof, merkle_root_from_leaves, tensor_bytes, \
    verify_inclusion

from . import netutil

KINDS = ("LATENT", "IMAGE", "MASK", "CONDITIONING", "STRING", "INT", "FLOAT", "BOOLEAN")
ID_RE = re.compile(r"^[A-Za-z0-9._:=>\-]{1,200}$")
META_PREFIX = "daps_"


class HandoffRejected(Exception):
    """The receiver refuses the hand-off; its sub-job fails."""


def _lp(b: bytes) -> bytes:
    return len(b).to_bytes(8, "big") + b


def check_id(x: str, what: str) -> str:
    if not isinstance(x, str) or not ID_RE.match(x):
        raise ValueError(f"bad {what} {x!r}")
    return x


# ---------------------------------------------------------------- payload <-> named tensors
def _jsonable(v) -> bool:
    try:
        json.dumps(v)
        return True
    except (TypeError, ValueError):
        return False


def flatten(kind: str, value) -> tuple[dict[str, torch.Tensor], dict]:
    """A ComfyUI value -> (named tensors, non-tensor fields). Raises on anything not transferable."""
    if kind not in KINDS:
        raise ValueError(f"kind {kind!r} is not transferable")
    tensors: dict[str, torch.Tensor] = {}
    extra: dict = {}
    if kind in ("IMAGE", "MASK"):
        if not isinstance(value, torch.Tensor):
            raise TypeError(f"{kind} must be a tensor")
        tensors["value"] = value
    elif kind == "LATENT":
        if not isinstance(value, dict) or not isinstance(value.get("samples"), torch.Tensor):
            raise TypeError("LATENT must be a dict with a 'samples' tensor")
        for k, v in value.items():
            if isinstance(v, torch.Tensor):
                tensors[k] = v
            elif _jsonable(v):
                extra[k] = v
            else:
                raise TypeError(f"LATENT field {k!r} is not transferable")
    elif kind == "CONDITIONING":
        if not isinstance(value, list):
            raise TypeError("CONDITIONING must be a list of [tensor, dict]")
        extra["n"] = len(value)
        for i, item in enumerate(value):
            t, d = item[0], item[1]
            tensors[f"c{i}.cond"] = t
            for k, v in d.items():
                if isinstance(v, torch.Tensor):
                    tensors[f"c{i}.{k}"] = v
                elif _jsonable(v):
                    extra[f"c{i}.{k}"] = v
                else:   # a ControlNet, hook or model object: dag.py marks such edges as co-location
                    raise TypeError(f"CONDITIONING field {k!r} ({type(v).__name__}) is not transferable")
    else:
        if not _jsonable(value):
            raise TypeError(f"{kind} value is not JSON")
        extra["value"] = value
    return tensors, extra


def unflatten(kind: str, tensors: dict[str, torch.Tensor], extra: dict):
    if kind in ("IMAGE", "MASK"):
        return tensors["value"]
    if kind == "LATENT":
        out = dict(extra)
        out.update(tensors)
        return out
    if kind == "CONDITIONING":
        out = []
        for i in range(extra["n"]):
            d = {}
            for k, v in tensors.items():
                if k.startswith(f"c{i}.") and k != f"c{i}.cond":
                    d[k[len(f"c{i}."):]] = v
            for k, v in extra.items():
                if k.startswith(f"c{i}."):
                    d[k[len(f"c{i}."):]] = v
            out.append([tensors[f"c{i}.cond"], d])
        return out
    return extra["value"]


def payload_bytes(kind: str, tensors: dict[str, torch.Tensor], extra: dict):
    """Canonical byte stream of a payload (yields chunks; tensors are not concatenated in memory)."""
    yield _lp(kind.encode())
    yield _lp(json.dumps(extra, sort_keys=True, separators=(",", ":")).encode())
    for name in sorted(tensors):
        t = tensors[name]
        yield _lp(name.encode())
        yield _lp(dtype_name(t).encode())
        yield _lp("x".join(str(s) for s in t.shape).encode())
        raw = tensor_bytes(t)
        yield len(raw).to_bytes(8, "big")
        yield raw


def digest(job_id: str, handoff_id: str, kind: str, tensors: dict[str, torch.Tensor], extra: dict) -> str:
    h = hashlib.sha256()
    h.update(_lp(job_id.encode()))
    h.update(_lp(handoff_id.encode()))
    for chunk in payload_bytes(kind, tensors, extra):
        h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- the file
@dataclass(frozen=True)
class Handoff:
    job_id: str
    handoff_id: str
    kind: str
    digest: str
    data: bytes          # the safetensors file

    @property
    def size(self) -> int:
        return len(self.data)


def encode(job_id: str, handoff_id: str, kind: str, value) -> Handoff:
    check_id(job_id, "job_id")
    check_id(handoff_id, "handoff_id")
    tensors, extra = flatten(kind, value)
    tensors = {k: v.detach().to("cpu").contiguous() for k, v in tensors.items()}
    dg = digest(job_id, handoff_id, kind, tensors, extra)
    meta = {f"{META_PREFIX}job_id": job_id, f"{META_PREFIX}handoff_id": handoff_id, f"{META_PREFIX}kind": kind,
            f"{META_PREFIX}digest": dg, f"{META_PREFIX}extra": json.dumps(extra, sort_keys=True)}
    return Handoff(job_id, handoff_id, kind, dg, st_save(tensors, metadata=meta))


def _read_meta(data: bytes) -> dict:
    n = int.from_bytes(data[:8], "little")
    header = json.loads(data[8:8 + n])
    return header.get("__metadata__", {})


def decode(data: bytes, job_id: str, handoff_id: str, expected_digest: str | None = None,
           root: str | None = None, proof: list | None = None):
    """Check a received hand-off and return its value. Raises HandoffRejected."""
    try:
        meta = _read_meta(data)
        tensors = st_load(data)
    except Exception as e:  # noqa: BLE001 - any parse failure is a rejection
        raise HandoffRejected(f"unreadable hand-off: {e}") from e
    g = lambda k: meta.get(META_PREFIX + k)  # noqa: E731
    if g("job_id") != job_id:
        raise HandoffRejected(f"hand-off is bound to job {g('job_id')!r}, expected {job_id!r} (replay)")
    if g("handoff_id") != handoff_id:
        raise HandoffRejected(f"hand-off is for edge {g('handoff_id')!r}, expected {handoff_id!r}")
    kind = g("kind")
    if kind not in KINDS:
        raise HandoffRejected(f"bad kind {kind!r}")
    try:
        extra = json.loads(g("extra") or "{}")
    except ValueError as e:
        raise HandoffRejected("bad extra fields") from e
    dg = digest(job_id, handoff_id, kind, tensors, extra)
    if dg != g("digest"):
        raise HandoffRejected("digest mismatch: the hand-off was changed after it was committed")
    if expected_digest and dg != expected_digest:
        raise HandoffRejected("digest differs from the one the sender committed")
    if root is not None:
        if proof is None or not verify_inclusion(handoff_leaf(handoff_id, dg), _proof_in(proof), bytes.fromhex(root)):
            raise HandoffRejected("digest is not in the sender's committed Merkle root")
    return unflatten(kind, tensors, extra), dg


# ---------------------------------------------------------------- commitment (trajver.commit)
def handoff_leaf(handoff_id: str, digest_hex: str) -> bytes:
    return hashlib.sha256(LEAF_PREFIX + _lp(f"handoff:{handoff_id}".encode()) + bytes.fromhex(digest_hex)).digest()


def root_leaf(name: str, root_hex: str) -> bytes:
    """A sampler's trajectory root (KSamplerTrajectory output) as a leaf of the sub-job root."""
    return hashlib.sha256(LEAF_PREFIX + _lp(f"trajectory:{name}".encode()) + bytes.fromhex(root_hex)).digest()


def meta_leaf(meta: dict) -> bytes:
    """Sub-job metadata (sharing mode, slots, batch index) as a leaf, canonical JSON."""
    blob = json.dumps(meta, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(LEAF_PREFIX + _lp(b"meta") + blob).digest()


def _leaves(digests: dict[str, str], trajectory_roots: dict[str, str] | None,
            meta: dict | None = None) -> list[tuple[str, bytes]]:
    items = [(f"handoff:{h}", handoff_leaf(h, d)) for h, d in digests.items()]
    items += [(f"trajectory:{n}", root_leaf(n, r)) for n, r in (trajectory_roots or {}).items()]
    if meta:
        items.append(("meta", meta_leaf(meta)))
    return sorted(items)


def subjob_commitment(digests: dict[str, str], trajectory_roots: dict[str, str] | None = None,
                      meta: dict | None = None) -> str:
    """Merkle root (hex) over a sub-job's outgoing hand-off digests, sampler trajectory roots and,
    if given, its metadata (sharing mode and slots, runbook 3.13)."""
    return merkle_root_from_leaves([leaf for _, leaf in _leaves(digests, trajectory_roots, meta)]).hex()


def handoff_proof(digests: dict[str, str], trajectory_roots: dict[str, str] | None, handoff_id: str,
                  meta: dict | None = None) -> list:
    items = _leaves(digests, trajectory_roots, meta)
    idx = [n for n, _ in items].index(f"handoff:{handoff_id}")
    return [[side, sib.hex()] for side, sib in inclusion_proof([leaf for _, leaf in items], idx)]


def _proof_in(proof: list) -> list[tuple[str, bytes]]:
    return [(side, bytes.fromhex(sib)) for side, sib in proof]


# ---------------------------------------------------------------- store and transport
def _fname(handoff_id: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", handoff_id)
    return f"{safe}-{hashlib.sha256(handoff_id.encode()).hexdigest()[:12]}.safetensors"


class Store:
    """A worker's hand-off inbox/outbox on disk: <root>/<job_id>/<handoff>.safetensors."""

    def __init__(self, root: str | Path):
        self.root = Path(root)

    def path(self, job_id: str, handoff_id: str) -> Path:
        return self.root / check_id(job_id, "job_id") / _fname(check_id(handoff_id, "handoff_id"))

    def put(self, job_id: str, handoff_id: str, data: bytes) -> Path:
        p = self.path(job_id, handoff_id)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(p)          # atomic: a reader never sees half a file
        return p

    def get(self, job_id: str, handoff_id: str, timeout_s: float = 0.0, poll_s: float = 0.05) -> bytes:
        p = self.path(job_id, handoff_id)
        end = time.monotonic() + timeout_s
        while not p.exists():
            if time.monotonic() >= end:
                raise HandoffRejected(f"hand-off {handoff_id} of job {job_id} did not arrive in {timeout_s} s")
            time.sleep(poll_s)
        return p.read_bytes()


# ---------------------------------------------------------------------------------------------------------------
# Transport. Two endpoint forms:
#   "host:port"                      the cluster form (Sparks, fabric or shaper port): one PUT / GET per hand-off;
#   "http(s)://host[:port]/t/<tok>"  a remote worker (gap E5): HTTPS through the RunPod proxy, or plain HTTP as the
#                                    fallback. Bodies larger than the chunk size (DAPS_HANDOFF_CHUNK_MB, default 16)
#                                    go in parts (PUT ...?part=i&parts=n&sha256=<whole>), assembled and checked by the
#                                    receiver; GET uses Range in chunks. No request carries more than one chunk, so
#                                    each stays far below the proxy's per-request timeout (about 100 s) and body limit.
# Legacy "host:port[/t/<tok>]" is still accepted. A server with a token also answers the link-probe paths
# /probe/ping, /probe/sink, /probe/source?bytes=N (behind the token; used by tools/linkprobe.py probe-http).
MAX_PART = 64 << 20                       # the relay's proven part size; the server refuses larger parts
PROBE_MAX = 64 << 20


def chunk_bytes_default() -> int:
    return int(float(os.environ.get("DAPS_HANDOFF_CHUNK_MB", "16")) * (1 << 20))


@dataclass(frozen=True)
class Endpoint:
    scheme: str      # "" (cluster form), "http" or "https"
    host: str
    port: int
    prefix: str      # "" or "/t/<token>"

    def conn(self, timeout_s: float):
        cls = http.client.HTTPSConnection if self.scheme == "https" else http.client.HTTPConnection
        return cls(self.host, self.port, timeout=timeout_s)

    @property
    def chunked(self) -> bool:
        return self.scheme in ("http", "https")


def parse_endpoint(endpoint: str) -> Endpoint:
    if endpoint.startswith(("http://", "https://")):
        u = urllib.parse.urlsplit(endpoint)
        return Endpoint(u.scheme, u.hostname or "", u.port or (443 if u.scheme == "https" else 80),
                        u.path.rstrip("/"))
    hostport, sep, rest = endpoint.partition("/")
    host, port = hostport.rsplit(":", 1)
    return Endpoint("", host, int(port), ("/" + rest.strip("/")) if sep and rest.strip("/") else "")


def split_endpoint(endpoint: str) -> tuple[str, int, str]:
    """(host, port, path prefix) of an endpoint (either form)."""
    e = parse_endpoint(endpoint)
    return e.host, e.port, e.prefix


class _Handler(BaseHTTPRequestHandler):
    """PUT /handoff/<job>/<id>: receive into the inbox (checked first); with ?part=i&parts=n&sha256=h, one part of a
    chunked upload (202 until the last part completes it, then 201).
    GET  /handoff/<job>/<id>: read from the outbox (Range supported), so the coordinator can re-send a committed
    hand-off when its receiver was re-placed after a reclaim, or relay it (gap E5).
    With a token, every path starts with /t/<token>, and /probe/{ping,sink,source} answer the link probe."""

    protocol_version = "HTTP/1.1"          # keep-alive for chunked transfers and the probe

    def log_message(self, *a):  # quiet
        pass

    def _route(self):
        """-> (kind, a, b, query): ("handoff", job, hid, q) or ("probe", op, None, q)."""
        path, _, qs = self.path.partition("?")
        parts = [urllib.parse.unquote(x) for x in path.split("/") if x]
        token = getattr(self.server, "token", None)
        if token:   # remote worker (gap E5): the path must start with /t/<token>
            if len(parts) < 2 or parts[0] != "t" or not hmac.compare_digest(parts[1], token):
                raise PermissionError("missing or wrong worker token")
            parts = parts[2:]
        q = dict(urllib.parse.parse_qsl(qs))
        if token and len(parts) == 2 and parts[0] == "probe" and parts[1] in ("ping", "sink", "source"):
            return "probe", parts[1], None, q
        if len(parts) != 3 or parts[0] != "handoff":
            raise ValueError("path must be /handoff/<job_id>/<handoff_id>")
        return "handoff", check_id(parts[1], "job_id"), check_id(parts[2], "handoff_id"), q

    def _reply(self, status: int, body: bytes = b"", headers: dict | None = None):
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _body(self, limit: int) -> bytes:
        n = int(self.headers.get("Content-Length", "0") or 0)
        if n > limit:
            raise ValueError(f"body of {n} bytes is over the {limit}-byte part limit; send it in parts")
        return self.rfile.read(n) if n else b""

    def _drain_and_close(self, status: int):
        # read (up to 64 MB of) a refused body first, so the client sees the status and not a connection reset
        n = int(self.headers.get("Content-Length", "0") or 0)
        if 0 < n <= MAX_PART:
            self.rfile.read(n)
        self.close_connection = True
        self._reply(status, headers={"Connection": "close"})

    def do_PUT(self):
        try:
            kind, a, b, q = self._route()
        except PermissionError:
            return self._drain_and_close(403)
        except Exception as e:  # noqa: BLE001
            self.close_connection = True
            return self._reply(400, str(e).encode(), {"Connection": "close"})
        try:
            if kind == "probe":
                if a != "sink":
                    return self._drain_and_close(405)
                self._body(PROBE_MAX)
                return self._reply(204)
            job, hid = a, b
            if "part" in q:
                done = self._put_part(job, hid, int(q["part"]), int(q["parts"]), q.get("sha256", ""))
                if done is None:
                    return self._reply(202)
                data = done
            else:
                data = self._body(getattr(self.server, "max_body", 1 << 40))
            # The receiving worker checks again in DapsRecv; checking here too keeps junk off disk.
            decode(data, job, hid)
            self.server.store.put(job, hid, data)  # type: ignore[attr-defined]
            self._reply(201)
        except HandoffRejected as e:
            self._reply(409, str(e).encode())
        except Exception as e:  # noqa: BLE001
            self.close_connection = True
            self._reply(400, str(e).encode(), {"Connection": "close"})

    def _put_part(self, job: str, hid: str, i: int, n: int, sha: str) -> bytes | None:
        if not (0 < n <= 4096 and 0 <= i < n and re.fullmatch(r"[0-9a-f]{64}", sha)):
            raise ValueError("bad part, parts or sha256")
        chunk = self._body(MAX_PART)
        key = (job, hid, sha)
        srv = self.server
        with srv.parts_lock:  # type: ignore[attr-defined]
            got = srv.parts.setdefault(key, {})  # type: ignore[attr-defined]
            got[i] = chunk
            if len(got) < n:
                return None
            del srv.parts[key]  # type: ignore[attr-defined]
        data = b"".join(got[k] for k in range(n))
        if hashlib.sha256(data).hexdigest() != sha:
            raise HandoffRejected("chunked hand-off does not match its sha256")
        return data

    def do_GET(self):
        try:
            kind, a, b, q = self._route()
        except PermissionError:
            return self._drain_and_close(403)
        except Exception as e:  # noqa: BLE001
            return self._reply(400, str(e).encode())
        try:
            if kind == "probe":
                if a == "ping":
                    return self._reply(204)
                if a == "source":
                    n = int(q.get("bytes", "0"))
                    if not 0 <= n <= PROBE_MAX:
                        return self._reply(400, b"bytes out of range")
                    return self._reply(200, bytes(n))
                return self._reply(405)
            outbox = getattr(self.server, "outbox", None)
            p = outbox.path(a, b) if outbox else None
            if p is None or not p.exists():
                return self._reply(404)
            data = p.read_bytes()
            rng = self.headers.get("Range", "")
            m = re.fullmatch(r"bytes=(\d+)-(\d*)", rng.strip())
            if m:
                lo = int(m.group(1))
                hi = min(int(m.group(2)) if m.group(2) else len(data) - 1, len(data) - 1, lo + MAX_PART - 1)
                if lo >= len(data):
                    return self._reply(416, headers={"Content-Range": f"bytes */{len(data)}"})
                return self._reply(206, data[lo:hi + 1], {"Content-Range": f"bytes {lo}-{hi}/{len(data)}"})
            return self._reply(200, data)
        except Exception as e:  # noqa: BLE001
            self._reply(400, str(e).encode())


class Server:
    """HTTP hand-off receiver on an internal address (never 0.0.0.0)."""

    def __init__(self, store: Store, bind: str, port: int, port_range: tuple[int, int] | None = None,
                 outbox: Store | None = None, token: str | None = None):
        """``token``: only for a worker reachable from outside the cluster (a rented pod, gap E5); every request
        must then start with ``/t/<token>``, and peers address the server as ``https://<proxy host>/t/<token>``
        (or ``host:port/t/<token>`` on the plain-TCP fallback)."""
        netutil.check_bind_address(bind)
        netutil.check_port(port, port_range)
        self.httpd = ThreadingHTTPServer((bind, port), _Handler)
        self.httpd.store = store  # type: ignore[attr-defined]
        self.httpd.outbox = outbox  # type: ignore[attr-defined]
        self.httpd.token = token  # type: ignore[attr-defined]
        self.httpd.parts, self.httpd.parts_lock = {}, threading.Lock()  # type: ignore[attr-defined]
        self.addr = self.httpd.server_address[:2]

    def start(self) -> tuple[str, int]:
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self.addr

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def _q(s: str) -> str:
    return urllib.parse.quote(s, safe="")


def _request(e: Endpoint, method: str, path: str, body: bytes | None, timeout_s: float, headers: dict | None = None,
             tries: int = 1):
    """One request on a fresh connection; transient failures (connection errors, 502/503/504 from a proxy) are
    retried ``tries`` times."""
    last = None
    for k in range(tries):
        c = e.conn(timeout_s)
        try:
            h = dict(headers or {})
            if body is not None:
                h["Content-Length"] = str(len(body))
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            data = r.read()
            if r.status in (502, 503, 504) and k + 1 < tries:
                last = HandoffRejected(f"proxy {r.status}")
                time.sleep(2 * (k + 1))
                continue
            return r.status, data, r
        except OSError as ex:
            last = ex
            if k + 1 >= tries:
                raise
            time.sleep(2 * (k + 1))
        finally:
            c.close()
    raise last  # type: ignore[misc]


def push(endpoint: str, h: Handoff, timeout_s: float = 600.0, chunk_bytes: int | None = None) -> None:
    """PUT a hand-off to ``host:port`` (through the shaper when the link is shaped), or to a remote worker's
    ``https://…/t/<token>`` endpoint (in parts above the chunk size)."""
    e = parse_endpoint(endpoint)
    path = e.prefix + f"/handoff/{_q(h.job_id)}/{_q(h.handoff_id)}"
    cb = chunk_bytes or (chunk_bytes_default() if e.chunked else 0)
    if not cb or len(h.data) <= cb:
        st, body, _ = _request(e, "PUT", path, h.data, timeout_s, tries=3 if e.chunked else 1)
        if st != 201:
            raise HandoffRejected(f"receiver refused the hand-off ({st}): {body.decode(errors='replace')}")
        return
    sha = hashlib.sha256(h.data).hexdigest()
    n = -(-len(h.data) // cb)
    for i in range(n):
        st, body, _ = _request(e, "PUT", f"{path}?part={i}&parts={n}&sha256={sha}", h.data[i * cb:(i + 1) * cb],
                               timeout_s, tries=3)
        if st != (201 if i == n - 1 else 202):
            raise HandoffRejected(f"receiver refused part {i + 1}/{n} of the hand-off ({st}): "
                                  f"{body.decode(errors='replace')}")


def fetch(endpoint: str, job_id: str, handoff_id: str, timeout_s: float = 600.0, chunk_bytes: int | None = None) -> bytes:
    """GET a committed hand-off from a worker's outbox (for re-sending after a re-placement, or relaying); from a
    remote worker in Range chunks."""
    e = parse_endpoint(endpoint)
    path = e.prefix + f"/handoff/{_q(job_id)}/{_q(handoff_id)}"
    cb = chunk_bytes or (chunk_bytes_default() if e.chunked else 0)
    if not cb:
        st, body, _ = _request(e, "GET", path, None, timeout_s)
        if st != 200:
            raise HandoffRejected(f"hand-off {handoff_id} not in the sender's outbox ({st})")
        return body
    out, total = bytearray(), None
    while total is None or len(out) < total:
        lo = len(out)
        st, body, r = _request(e, "GET", path, None, timeout_s, {"Range": f"bytes={lo}-{lo + cb - 1}"}, tries=3)
        if st == 200:                      # a server without Range support sent it whole
            return body
        if st != 206:
            raise HandoffRejected(f"hand-off {handoff_id} not in the sender's outbox ({st})")
        total = int(r.getheader("Content-Range", "/0").rsplit("/", 1)[1])
        if not body:
            raise HandoffRejected("empty range response")
        out += body
    return bytes(out)
