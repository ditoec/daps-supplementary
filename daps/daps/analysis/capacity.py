"""capacity.json (D1.1): share of demand served within the latency bound, per policy, pool and mix.

    python -m daps.analysis.capacity --bound 120 --freeze <sha256> RUN_ID [RUN_ID ...]

A request counts as served if it completed within ``latency_bound_s`` of its arrival (unserved and
late requests count against the share). Wilson 95 % interval; latency quantiles over completed requests.
The bound is fixed at the freeze (plan §6 metrics); it is an argument here, never a default.
"""
from __future__ import annotations

import argparse
import json

from . import write
from .common import evidence, generated_by, load_run, quantile, rate_ci


def build(run_ids: list[str], latency_bound_s: float, freeze_sha256: str | None, runs=None) -> dict:
    rows, mans = [], []
    for rid in run_ids:
        m, s, _ = load_run(rid, runs)
        mans.append(m)
        reqs = s["requests"]
        ok = [r for r in reqs if r.get("latency") is not None and r["latency"] <= latency_bound_s]
        share, lo, hi = rate_ci(len(ok), len(reqs))
        lat = [r["latency"] for r in reqs if r.get("latency") is not None]
        rows.append({"run_id": rid, "policy": s.get("policy", m.get("policy")), "pool": s.get("pool"),
                     "mix": json.dumps(s.get("mix"), sort_keys=True), "served_share": share, "ci_lo": lo, "ci_hi": hi,
                     "latency_p50_s": quantile(lat, 0.5), "latency_p95_s": quantile(lat, 0.95), "n": len(reqs)})
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/capacity.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "latency_bound_s": latency_bound_s,
            "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--bound", type=float, required=True, help="latency bound (s), from the freeze")
    ap.add_argument("--freeze", required=True, help="sha256 of freeze_wpD.json")
    a = ap.parse_args(argv)
    print(write("capacity.json", build(a.run_ids, a.bound, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
