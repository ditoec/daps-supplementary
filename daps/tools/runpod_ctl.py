#!/usr/bin/env python3
"""RunPod control from a workstation (H2b, runbook 8.4) through the RunPod REST API v2 (https://api.runpod.io/v2).

It replaces the session tools the earlier passes used (``create-pod``, ``exec-pod``, ``delete-pod``). Commands run
inside a pod through ``POST /v2/pods/{id}/exec`` (at most 25 s per call), so no port is opened on the pod; files
go in and out in base64 chunks through the same call.

    python daps/tools/runpod_ctl.py balance
    python daps/tools/runpod_ctl.py list [--prefix h2b-]
    python daps/tools/runpod_ctl.py create --name h2b-pool --gpu "NVIDIA GeForce RTX 3090" --count 4 \\
        --cloud COMMUNITY --max-hourly 1.4 --lifetime-min 300 --floor 2 --env CARD=rtx3090 ... [--dry-run]
    python daps/tools/runpod_ctl.py get POD_ID
    python daps/tools/runpod_ctl.py exec POD_ID -- bash /work/h2b_pod.sh status
    python daps/tools/runpod_ctl.py put POD_ID local_file /remote/path        # sha256 checked on the pod
    python daps/tools/runpod_ctl.py fetch POD_ID /remote/path local_file      # sha256 checked here
    python daps/tools/runpod_ctl.py delete POD_ID                             # and reads the list back
    python daps/tools/runpod_ctl.py guard --prefix h2b- --floor 2 --deadline-min 330   # in the background

The API key is read from ``RUNPOD_API_KEY`` or ``.env`` at the repository root (git-ignored) and is never printed
or written. ``create`` reads the balance first and refuses when ``balance - floor`` would not cover ``max-hourly``
for the whole lifetime; a pod that comes back dearer than ``--max-hourly`` is deleted at once (this key cannot read
the GPU catalogue, so the price is known only after the create). ``guard`` deletes every pod whose name starts with
``--prefix`` when the balance reaches the floor or the deadline passes. The pod's own LIFETIME_MIN guard
(``gpu_pass.sh``) removes it from the inside as well.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = "https://api.runpod.io/v2"
IMAGE = "runpod/pytorch:1.0.2-cu1281-torch280-ubuntu2404"   # as the E4/E5 pods; the study's stack is built on top
PUT_ITEMS, PUT_ITEM = 250, 4000          # exec: at most 256 argv items of at most 4096 characters
FETCH_RAW = 256 * 1024                    # raw bytes per fetch call (about 350 kB of base64 on stdout)


class ApiError(RuntimeError):
    pass


def api_key() -> str:
    k = os.environ.get("RUNPOD_API_KEY", "").strip()
    if not k:
        env = ROOT / ".env"
        if env.exists():
            for line in env.read_text(encoding="utf-8").splitlines():
                if line.strip().startswith("RUNPOD_API_KEY="):
                    k = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not k:
        raise SystemExit("RUNPOD_API_KEY is not set (environment or .env at the repository root)")
    return k


def call(method: str, path: str, body: dict | None = None, timeout: float = 60):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {api_key()}", "Content-Type": "application/json",
                                          "User-Agent": "daps-runpod-ctl"})
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:400]
            if e.code == 429 or e.code >= 500:
                time.sleep(2 * (attempt + 1))
                continue
            raise ApiError(f"HTTP {e.code} {method} {path.split('?')[0]}: {detail}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 3:
                raise ApiError(f"{method} {path}: {e}") from None
            time.sleep(2 * (attempt + 1))
    raise ApiError(f"{method} {path}: gave up after retries")


def balance() -> float:
    return float(call("GET", "/billing/balance")["balanceAmount"])


def pods(prefix: str = "") -> list[dict]:
    out, cur = [], None
    while True:
        d = call("GET", "/pods" + (f"?cursor={cur}" if cur else ""))
        out += [p for p in d["pods"] if p["name"].startswith(prefix)]
        cur = (d.get("pagination") or {}).get("nextCursor")
        if not cur:
            return out


def pod_exec(pid: str, argv: list[str], timeout_s: int = 25, cwd: str | None = None) -> dict:
    body = {"command": argv, "timeoutSeconds": max(1, min(25, int(timeout_s)))}
    if cwd:
        body["cwd"] = cwd
    return call("POST", f"/pods/{pid}/exec", body, timeout=60)


def sh(pid: str, script: str, timeout_s: int = 25) -> dict:
    return pod_exec(pid, ["bash", "-c", script], timeout_s)


# ---------------------------------------------------------------------------------------------------- commands
def cmd_balance(_a) -> int:
    print(json.dumps({"balance_usd": balance(), "pods": [{"id": p["id"], "name": p["name"], "status": p["status"],
                                                           "usd_per_hr": p.get("cost")} for p in pods()]}, indent=1))
    return 0


def cmd_list(a) -> int:
    print(json.dumps([{"id": p["id"], "name": p["name"], "status": p["status"], "usd_per_hr": p.get("cost"),
                       "dc": p.get("dataCenterId")} for p in pods(a.prefix)], indent=1))
    return 0


def cmd_create(a) -> int:
    bal = float("inf") if a.dry_run else balance()
    need = a.max_hourly * a.lifetime_min / 60
    if bal - a.floor < need:
        raise SystemExit(f"refused: balance US${bal:.2f} minus floor US${a.floor:.2f} does not cover "
                         f"US${a.max_hourly:.2f}/h for {a.lifetime_min} min (US${need:.2f})")
    env = {"LIFETIME_MIN": str(a.lifetime_min), "POD_CLOUD": a.cloud}
    if a.env_file:
        for line in Path(a.env_file).read_text().splitlines():
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    for kv in a.env:
        k, v = kv.split("=", 1)
        env[k] = v
    for kv in a.env_b64:            # KEY=path: the file's content, base64, as an env value (start scripts)
        k, v = kv.split("=", 1)
        env[k] = base64.b64encode(Path(v).read_bytes()).decode()
    body = {"name": a.name, "cloud": a.cloud, "image": a.image, "disk": a.disk, "env": env, "ports": a.port}
    if a.cpu_id:            # CPU pod (the relay): no GPU
        body["cpu"] = {"id": a.cpu_id, "vcpuCount": a.vcpu}
    else:
        body["gpu"] = {"id": a.gpu, "count": a.count, "minCudaVersion": a.min_cuda}
    if a.min_ram_per_gpu and "gpu" in body:
        body["gpu"]["minRamPerGpu"] = a.min_ram_per_gpu
    if a.global_networking:
        body["globalNetworking"] = True
    if a.dc:
        body["dataCenterIds"] = a.dc
    if a.start_cmd:
        body["entrypoint"], body["cmd"] = ["bash", "-c"], [a.start_cmd]
    if a.dry_run:
        print(json.dumps(dict(body, env={k: (v if len(v) < 80 else f"<{len(v)} chars>") for k, v in env.items()}), indent=1))
        return 0
    p = call("POST", "/pods", body, timeout=120)
    cost = float(p.get("cost") or 0)
    if cost > a.max_hourly + 1e-9:
        call("DELETE", f"/pods/{p['id']}")
        raise SystemExit(f"pod cost US${cost}/h exceeds --max-hourly US${a.max_hourly}; deleted it again")
    print(json.dumps({"id": p["id"], "usd_per_hr": cost, "status": p["status"], "dc": p.get("dataCenterId"),
                      "cuda": p.get("cudaVersion"), "balance_before_usd": bal}, indent=1))
    return 0


def cmd_get(a) -> int:
    p = call("GET", f"/pods/{a.pod}")
    rt = p.get("runtime") or {}
    print(json.dumps({"id": p["id"], "name": p["name"], "status": p["status"], "usd_per_hr": p.get("cost"),
                      "dc": p.get("dataCenterId"), "cuda": p.get("cudaVersion"), "uptime_s": rt.get("uptime"),
                      "gpus": len(rt.get("gpus") or [])}, indent=1))
    return 0


def cmd_exec(a) -> int:
    argv = a.cmd[1:] if a.cmd and a.cmd[0] == "--" else a.cmd
    r = pod_exec(a.pod, argv if len(argv) > 1 else ["bash", "-c", argv[0]], a.timeout)
    sys.stdout.write(r.get("stdout", ""))
    sys.stderr.write(r.get("stderr", ""))
    if r.get("timedOut"):
        print(f"[timed out after {a.timeout} s: long jobs belong in the background on the pod]", file=sys.stderr)
    if r.get("truncated"):
        print("[output truncated]", file=sys.stderr)
    return 124 if r.get("timedOut") else int(r.get("exitCode") or 0)


def cmd_put(a) -> int:
    data = Path(a.local).read_bytes()
    b64 = base64.b64encode(data).decode()
    tmp = a.remote + ".b64part"
    sh(a.pod, f"mkdir -p \"$(dirname '{a.remote}')\" && : > '{tmp}'")
    per = PUT_ITEMS * PUT_ITEM
    t0, n = time.time(), (len(b64) + per - 1) // per
    for i in range(n):
        block = b64[i * per:(i + 1) * per]
        items = [block[j:j + PUT_ITEM] for j in range(0, len(block), PUT_ITEM)]
        r = pod_exec(a.pod, ["sh", "-c", 'printf %s "$@" >> "$0"', tmp, *items])
        if r.get("exitCode") != 0:
            raise SystemExit(f"put chunk {i + 1}/{n} failed: {r.get('stderr', '')[:300]}")
        print(f"\rput {i + 1}/{n}", end="", flush=True)
    want = hashlib.sha256(data).hexdigest()
    r = sh(a.pod, f"base64 -d '{tmp}' > '{a.remote}' && rm -f '{tmp}' && sha256sum '{a.remote}' | cut -c1-64")
    got = r.get("stdout", "").strip()
    print(f"\nput {a.local} -> {a.remote}: {len(data)} bytes in {time.time() - t0:.0f} s, sha256 {'ok' if got == want else 'MISMATCH'}")
    return 0 if got == want else 1


def cmd_fetch(a) -> int:
    r = sh(a.pod, f"stat -c %s '{a.remote}' && sha256sum '{a.remote}' | cut -c1-64")
    if r.get("exitCode") != 0:
        raise SystemExit(f"fetch: {r.get('stderr', '')[:300]}")
    size_s, want = r["stdout"].split()
    size, buf, i = int(size_s), bytearray(), 0
    raw = FETCH_RAW
    while len(buf) < size:
        r = sh(a.pod, f"dd if='{a.remote}' bs={raw} skip={len(buf) // raw} count=1 status=none | base64 -w0") \
            if len(buf) % raw == 0 else None
        if r is None or r.get("truncated"):
            raw //= 2
            if raw < 4096:
                raise SystemExit("fetch: output keeps being truncated")
            continue
        buf += base64.b64decode(r["stdout"])
        i += 1
        print(f"\rfetch {len(buf)}/{size}", end="", flush=True)
    got = hashlib.sha256(bytes(buf)).hexdigest()
    Path(a.local).write_bytes(bytes(buf))
    print(f"\nfetch {a.remote} -> {a.local}: {size} bytes, sha256 {'ok' if got == want else 'MISMATCH'}")
    return 0 if got == want else 1


def cmd_delete(a) -> int:
    call("DELETE", f"/pods/{a.pod}")
    time.sleep(3)
    left = [p["id"] for p in pods()]
    print(json.dumps({"deleted": a.pod, "pods_left": left}, indent=1))
    return 0 if a.pod not in left else 1


def cmd_guard(a) -> int:
    end = time.time() + a.deadline_min * 60
    log = Path(a.log) if a.log else None
    while True:
        try:
            bal, mine = balance(), pods(a.prefix)
        except ApiError as e:
            print(f"{time.strftime('%H:%M:%S')} guard: API error {e}", flush=True)
            time.sleep(a.every)
            continue
        line = f"{time.strftime('%Y-%m-%dT%H:%M:%S')} balance US${bal:.2f} pods {[p['id'] for p in mine]}"
        print(line, flush=True)
        if log:
            with log.open("a") as f:
                f.write(line + "\n")
        if bal <= a.floor or time.time() > end:
            why = "floor" if bal <= a.floor else "deadline"
            for p in mine:
                call("DELETE", f"/pods/{p['id']}")
                print(f"guard: deleted {p['id']} ({why})", flush=True)
            return 0
        if not mine and a.exit_when_empty:
            return 0
        time.sleep(a.every)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="c", required=True)
    sub.add_parser("balance")
    ls = sub.add_parser("list")
    ls.add_argument("--prefix", default="")
    c = sub.add_parser("create")
    c.add_argument("--name", required=True)
    c.add_argument("--gpu", default=None, help='GPU type id, e.g. "NVIDIA GeForce RTX 3090"')
    c.add_argument("--cpu-id", default=None, help='CPU pod instead of a GPU pod, e.g. "cpu3c"')
    c.add_argument("--vcpu", type=int, default=2)
    c.add_argument("--count", type=int, default=1)
    c.add_argument("--cloud", choices=("SECURE", "COMMUNITY"), default="SECURE")
    c.add_argument("--image", default=IMAGE)
    c.add_argument("--disk", type=int, default=120)
    c.add_argument("--min-cuda", default="13.0")
    c.add_argument("--min-ram-per-gpu", type=int, default=0)
    c.add_argument("--global-networking", action="store_true", help="private network between the pass's pods")
    c.add_argument("--dc", action="append", default=[], help="data center id(s), e.g. the first pod's")
    c.add_argument("--max-hourly", type=float, required=True, help="delete a pod that costs more per hour")
    c.add_argument("--lifetime-min", type=int, required=True)
    c.add_argument("--floor", type=float, default=2.0)
    c.add_argument("--env", action="append", default=[])
    c.add_argument("--env-b64", action="append", default=[], help="KEY=file: base64 of the file as an env value")
    c.add_argument("--env-file", default=None, help="file with KEY=VALUE lines (secrets: never on the command line)")
    c.add_argument("--port", action="append", default=[], help='exposed port, e.g. "8000/http"')
    c.add_argument("--start-cmd", default=None, help="run with bash -c instead of the image's start command")
    c.add_argument("--dry-run", action="store_true")
    for name in ("get", "delete"):
        s = sub.add_parser(name)
        s.add_argument("pod")
    e = sub.add_parser("exec")
    e.add_argument("pod")
    e.add_argument("--timeout", type=int, default=25)
    e.add_argument("cmd", nargs=argparse.REMAINDER)
    p = sub.add_parser("put")
    p.add_argument("pod")
    p.add_argument("local")
    p.add_argument("remote")
    f = sub.add_parser("fetch")
    f.add_argument("pod")
    f.add_argument("remote")
    f.add_argument("local")
    gd = sub.add_parser("guard")
    gd.add_argument("--prefix", required=True)
    gd.add_argument("--floor", type=float, default=2.0)
    gd.add_argument("--deadline-min", type=float, required=True)
    gd.add_argument("--every", type=float, default=60)
    gd.add_argument("--log", default=None)
    gd.add_argument("--exit-when-empty", action="store_true")
    a = ap.parse_args()
    try:
        return {"balance": cmd_balance, "list": cmd_list, "create": cmd_create, "get": cmd_get, "exec": cmd_exec,
                "put": cmd_put, "fetch": cmd_fetch, "delete": cmd_delete, "guard": cmd_guard}[a.c](a)
    except ApiError as e:
        print(f"RunPod API: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
