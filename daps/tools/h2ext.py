#!/usr/bin/env python3
"""Helpers of the H2 extension (exploratory, after the freeze, DEV split; docs/ops/2026-12-02-h2-ext/).

    python tools/h2ext.py grids --out-dir docs/ops/2026-12-02-h2-ext          # the three block grids (committed)
    python tools/h2ext.py workers --addrs addrs.local.json --out workers.local.json   # at launch; git-ignored

``grids``: block c12 (W2, W4 at an emulated 12 GB card), c16 (W2, W4 at 16 GB) and c24 (W5 on the natural 24 GB
card: the FLUX sampler needs 23.78 GB, so no smaller cap can place it). Per block: P0 (whole workflow, frozen), D
(frozen), D-ver (frozen ablation) and D-cal (the post-freeze variant with measured overheads), 10 requests per cell,
``link_profile: fabric`` = the links measured on the pool.

``workers``: ``addrs.local.json`` maps the pod labels to their private addresses
(``{"pod1": "<ip>", ...}``; written by hand from ``h2_pod.sh netinfo``, never committed) and becomes the workers file
of ``testbed_run.py`` (plain HTTP on the private network; no token, because no port is reachable from outside it).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

POLICIES = [("p0", "P0"), ("d", "D"), ("dver", "D-ver"), ("dcal", "D-cal")]
BLOCKS = {"c12": {"cap": 12, "workflows": ["W2", "W4"]}, "c16": {"cap": 16, "workflows": ["W2", "W4"]},
          "c24": {"cap": 24, "workflows": ["W5"]}}
REPS = 10


def grids(out_dir: Path, reps: int = REPS) -> list[Path]:
    out = []
    for blk, b in BLOCKS.items():
        cells = [{"name": f"h2x-{wf.lower()}-{blk}-{pn}", "workflow": wf, "policy": pol, "link_profile": "fabric",
                  "reps": reps, "mem_cap_gb": b["cap"]} for wf in b["workflows"] for pn, pol in POLICIES]
        d = {"note": "H2 extension (exploratory, DEV split, after the freeze; not part of the pre-registered grid). "
                     f"Block {blk}: planner cap {b['cap']} GB; the pods' workers run with the same emulated cap "
                     "(c24: the natural 24 GB card). Closed loop, every cell starts cold. Frozen D and D-ver unchanged; "
                     "D-cal is the post-freeze variant with measured overheads (dcal_params.json).",
             "cells": cells}
        p = out_dir / f"grid_h2_{blk}.json"
        p.write_text(json.dumps(d, indent=1) + "\n")
        out.append(p)
    return out


def workers(addrs: dict, out: Path) -> None:
    ws = []
    for i, label in enumerate(sorted(k for k in addrs if k.startswith("pod")), start=1):
        ip = addrs[label]
        ws.append({"id": label, "owner": f"o{i}", "device": "rtx4090", "mem_cap_gb": 24,
                   "url": f"http://{ip}:47130", "handoff": f"{ip}:47103"})
    out.write_text(json.dumps({"workers": ws, "verifier": {"id": "vfy", "owner": "ov", "device": "spark"}}, indent=1))
    out.chmod(0o600)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("grids")
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--reps", type=int, default=REPS)
    p = sub.add_parser("workers")
    p.add_argument("--addrs", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "grids":
        for f in grids(a.out_dir, a.reps):
            print(f)
        return 0
    workers(json.loads(a.addrs.read_text()), a.out)
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
