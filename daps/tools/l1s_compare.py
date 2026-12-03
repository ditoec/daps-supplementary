#!/usr/bin/env python3
"""Compare W1 L1-S runs (``worker_smoke.py share``) with the M0 run, job by job.

    python3 daps/tools/l1s_compare.py m0.jobs.jsonl m1x2.jobs.jsonl [m3x2.jobs.jsonl ...] [--json out.json]

Per mode: jobs compared, image bitwise equal (PNG sha256; workers run with --disable-metadata, so the
PNG depends on pixels only), trajectory bitwise equal (tensor-only hash; element 0 for M3). A pre-check
for the ops report; the tolerance metrics come from the trajectories themselves.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def load(p: str) -> dict:
    return {r["job_id"]: r for r in map(json.loads, Path(p).read_text().splitlines()) if r.get("ok")}


def main(argv: list[str]) -> int:
    out = None
    if "--json" in argv:
        i = argv.index("--json")
        out, argv = Path(argv[i + 1]), argv[:i] + argv[i + 2:]
    ref = load(argv[0])
    res = {}
    for p in argv[1:]:
        o = load(p)
        common = sorted(set(ref) & set(o))
        img = sum(ref[j]["image0_sha256"] == o[j]["image0_sha256"] for j in common)
        trj = sum(ref[j].get("traj0_sha256") == o[j].get("traj0_sha256") for j in common)
        res[Path(p).name.split(".")[0]] = {"n": len(common), "image_equal": img, "trajectory_equal": trj,
                                           "differ_jobs": [j for j in common if ref[j]["image0_sha256"] != o[j]["image0_sha256"]]}
        print(f"{Path(p).name:22s} vs M0: n={len(common)} image bitwise-equal={img} trajectory bitwise-equal={trj}")
    if out:
        out.write_text(json.dumps(res, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
