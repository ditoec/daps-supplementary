#!/usr/bin/env python3
"""Gap E5 (exploratory): rented RTX pods as testbed workers next to the Sparks.

    # simulator configs mirroring every testbed cell (for the mixed-pool simulator re-validation, gap E3)
    python daps/tools/e5_setup.py configs --pool docs/ops/2026-12-01-gaps/e5/pool_e5.json \
        --grid docs/ops/2026-12-01-gaps/e5/grid_e5.json --links <links_e5.json> --out-dir <dir>/sim_configs

    # workers.json for tools/testbed_run.py, built at launch time (NOT committed: addresses and the token)
    python daps/tools/e5_setup.py workers --pool .../pool_e5.json --addrs addrs.local.json \
        --token-file ~/esj/secret/e5.token --out ~/esj/secret/workers_e5.json

    # a new worker token (mode 600)
    python daps/tools/e5_setup.py token --out ~/esj/secret/e5.token

``pool_e5.json`` (committed, labels only): ``{"providers": [{"id", "owner", "device", "mem_cap_gb", "kind":
"spark" | "pod"}], "verifier": {...}}``. ``addrs.local.json`` (never committed): per Spark ``{"url":
"http://<fabric-ip>:47130", "handoff": "<fabric-ip>:47103"}``, per pod ``{"pod_id": "<id>"}`` for ``--transport https``
(the default: ports exposed as http, reached as ``https://<pod_id>-<port>.proxy.runpod.net``), or ``{"host":
"<public-ip>", "proxy_port": N, "handoff_port": M}`` for the ``tcp`` fallback (ports from ``get-pod``). In the workers
file the Sparks are ``"public": false, "net": "sparks"`` (pods cannot reach them; the coordinator relays) and the
pods' addresses carry ``/t/<token>``.
"""
from __future__ import annotations

import argparse
import json
import os
import secrets
from pathlib import Path


def sim_config(cell: dict, pool: dict, profiles: str, links: str, verification: str, seed: int) -> dict:
    provs = [{"id": p["id"], "owner": p["owner"], "device": p["device"],
              "mem_cap_gb": float(cell.get("mem_cap_gb", p["mem_cap_gb"])) if p["kind"] == "spark" else p["mem_cap_gb"],
              "link": None} for p in pool["providers"]]
    v = pool.get("verifier")
    if v:
        provs.append({"id": v["id"], "owner": v["owner"], "device": v["device"], "mem_cap_gb": v["mem_cap_gb"],
                      "link": None, "can_provide": False})
    return {"schema": "daps.simconfig/v1", "policy": cell["policy"], "pool": pool.get("name", "e5"),
            "link_profile": cell["link_profile"], "providers": provs, "profiles": profiles, "links": links,
            "verification": verification, "mix": {cell["workflow"]: 1}, "arrival_rate": 0.002, "horizon_s": 20000,
            "seed": seed, "trace": None, "settle_delay_s": 0.0}


def workers_file(pool: dict, addrs: dict, token: str, transport: str = "https") -> dict:
    """``transport`` "https" (recommended): pods through RunPod's HTTPS proxy, ``https://<pod_id>-<port>.proxy.runpod.net``
    (TLS ends at RunPod; the token never travels in clear; hand-offs go in chunks below the proxy's limits).
    "tcp" (fallback): the pods' public TCP ports, plain HTTP."""
    ws = []
    for p in pool["providers"]:
        a = addrs[p["id"]]
        w = {"id": p["id"], "owner": p["owner"], "device": p["device"], "mem_cap_gb": p["mem_cap_gb"]}
        if p["kind"] == "spark":
            w.update(url=a["url"], handoff=a["handoff"], public=False, net="sparks")
        elif transport == "https":
            w.update(url=f"https://{a['pod_id']}-47130.proxy.runpod.net/t/{token}",
                     handoff=f"https://{a['pod_id']}-47103.proxy.runpod.net/t/{token}")
        else:
            w.update(url=f"http://{a['host']}:{a['proxy_port']}/t/{token}",
                     handoff=f"http://{a['host']}:{a['handoff_port']}/t/{token}")
        ws.append(w)
    return {"workers": ws, "verifier": pool.get("verifier"), "transport": transport}


def write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(path, 0o600)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("configs")
    c.add_argument("--pool", type=Path, required=True)
    c.add_argument("--grid", type=Path, required=True)
    c.add_argument("--profiles", required=True, help="path as written into the configs (relative to them)")
    c.add_argument("--links", required=True, help="path as written into the configs (relative to them)")
    c.add_argument("--verification", required=True, help="path as written into the configs (relative to them)")
    c.add_argument("--seed", type=int, default=11)
    c.add_argument("--out-dir", type=Path, required=True)
    w = sub.add_parser("workers")
    w.add_argument("--pool", type=Path, required=True)
    w.add_argument("--addrs", type=Path, required=True)
    w.add_argument("--token-file", type=Path, required=True)
    w.add_argument("--out", type=Path, required=True)
    w.add_argument("--transport", choices=["https", "tcp"], default="https",
                   help="https: RunPod HTTPS proxy (addrs: pod_id); tcp: public TCP ports (addrs: host, proxy_port, handoff_port)")
    t = sub.add_parser("token")
    t.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "token":
        write_private(a.out, secrets.token_hex(24))
        print("token written (mode 600):", a.out)
        return 0
    pool = json.loads(a.pool.read_text())
    if a.cmd == "configs":
        a.out_dir.mkdir(parents=True, exist_ok=True)
        for cell in json.loads(a.grid.read_text())["cells"]:
            cfg = sim_config(cell, pool, a.profiles, a.links, a.verification, a.seed)
            (a.out_dir / f"{cell['name']}.json").write_text(json.dumps(cfg, indent=1) + "\n")
        print("configs in", a.out_dir)
        return 0
    if a.token_file.stat().st_mode & 0o077:
        raise SystemExit("the token file must be mode 600")
    token = a.token_file.read_text().strip()
    write_private(a.out, json.dumps(workers_file(pool, json.loads(a.addrs.read_text()), token, a.transport), indent=1) + "\n")
    print("workers file written (mode 600):", a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
