"""capacity_h2b.json (D1.4): the H2b addendum (runbook 8.4, ``prereg_wpD_h2b.md``).

    python -m daps.analysis.capacity_h2b --runs <dir with the wpD7 run folders> --addendum freeze_wpD_h2b.json \\
        [--status status.json] [--out-dir daps/experiments/analysis]

Per cell (pilot cells are excluded): served share within the frozen latency bound over the measured requests
(warm-up excluded; unserved and late requests count against it) with a Wilson 95 % interval, median latency
with a bootstrap 95 % interval (10,000 resamples, seed 20261204), p95 latency, throughput (open loop: measured
requests done / (last completion - first measured arrival); one at a time: done / sum of latencies).

H2b rule (pre-registered): at load (b), for W2 and W4, D serves at least 10 percentage points more requests
within the bound than P1, or cuts the median latency by at least 10 % against P1. Supported if it holds for at
least one workflow in the main grid and, for that workflow, the confirmatory block goes the same way (D's served
share above P1's when the share criterion was met, D's median below P1's when the latency criterion was met).
Missing load-(b) cells: "not tested"; missing confirmatory cells: "not confirmed".
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from . import write
from .common import generated_by, median_ci, quantile, rate_ci

SEED = 20261204
SHARE_PP, LAT_CUT = 0.10, 0.10


def _cell(d: Path) -> dict | None:
    s = json.loads((d / "summary.json").read_text())
    m = json.loads((d / "manifest.json").read_text())
    name = (m.get("cell") or {}).get("name") or s["run_id"]
    if "pilot" in name:
        return None
    reqs = [r for r in s["requests"] if not r.get("warmup")]
    bound = s.get("latency_bound_s")
    lat = [r["latency"] for r in reqs if r.get("latency") is not None]
    served = sum(1 for x in lat if bound is not None and x <= bound)
    share, lo, hi = rate_ci(served, len(reqs))
    med, mlo, mhi = median_ci(lat, seed=SEED)
    if s.get("closed_loop"):
        thr = len(lat) / sum(lat) if lat else None
    else:
        ends = [r["arrival_s"] + r["latency"] for r in reqs if r.get("latency") is not None]
        span = (max(ends) - min(r["arrival_s"] for r in reqs)) if ends else None
        thr = len(ends) / span if span else None
    load = name.rsplit("-", 1)[-1]
    return {"run_id": s["run_id"], "cell": name, "block": "confirm" if "-conf-" in name else "main",
            "workflow": s["workflow"], "policy": s["policy"], "load": load, "arrival_rate": s.get("arrival_rate"),
            "latency_bound_s": bound, "n": len(reqs), "n_done": len(lat), "served": served, "served_share": share,
            "ci_lo": lo, "ci_hi": hi, "latency_p50_s": med, "p50_ci_lo": mlo, "p50_ci_hi": mhi,
            "latency_p95_s": quantile(lat, 0.95), "throughput_per_s": thr}


def _pair(rows, wf, block):
    get = {r["policy"]: r for r in rows if r["workflow"] == wf and r["block"] == block and r["load"] == "b"}
    return get.get("P1"), get.get("D")


def _compare(p1, d) -> dict | None:
    if not (p1 and d) or p1["latency_p50_s"] is None or d["latency_p50_s"] is None:
        return None
    pp = d["served_share"] - p1["served_share"]
    ch = d["latency_p50_s"] / p1["latency_p50_s"] - 1
    return {"share_diff_pp": round(100 * pp, 2), "median_change_pct": round(100 * ch, 2),
            "share_rule": pp >= SHARE_PP, "latency_rule": ch <= -LAT_CUT, "rule_met": pp >= SHARE_PP or ch <= -LAT_CUT}


def build(run_dirs: list[Path], addendum: Path, status: Path | None = None) -> dict:
    rows = [c for d in run_dirs if (c := _cell(d))]
    comps, supported_by, tested = [], [], False
    for wf in ("W2", "W4"):
        main = _compare(*_pair(rows, wf, "main"))
        conf = _compare(*_pair(rows, wf, "confirm"))
        tested = tested or main is not None
        same = None
        if main and main["rule_met"] and conf:
            same = (main["share_rule"] and conf["share_diff_pp"] > 0) or (main["latency_rule"] and conf["median_change_pct"] < 0)
        comps.append({"workflow": wf, "load": "b", "main": main, "confirm": conf, "confirm_same_direction": same})
        if main and main["rule_met"] and same:
            supported_by.append(wf)
    if not tested:
        verdict = "not tested"
    elif supported_by:
        verdict = "supported"
    elif any(c["main"] and c["main"]["rule_met"] and c["confirm"] is None for c in comps):
        verdict = "not confirmed"
    else:
        verdict = "not supported"
    add = json.loads(addendum.read_text())
    st = json.loads(status.read_text()) if status and status.exists() else {}
    ran = {r["cell"] for r in rows}   # a cell skipped once but run later under the same addendum is not skipped
    skipped = [e["cell"] for e in st.get("steps", []) if e.get("step") == "skipped (time)" and e["cell"] not in ran]
    return {"run_ids": [r["run_id"] for r in rows], "generated_by": generated_by("daps/analysis/capacity_h2b.py"),
            "freeze_sha256": hashlib.sha256(addendum.read_bytes()).hexdigest(), "evidence_level": "testbed",
            "addendum": {"prereg_sha256": add["prereg"]["sha256"], "pool": add["pool"], "pilot": add["pilot"],
                         "deviations": add.get("deviations_from_prereg", [])},
            "rows": rows, "comparisons": comps, "verdict": verdict, "supported_by": supported_by,
            "skipped_cells": skipped, "lead_end": st.get("end")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--runs", type=Path, required=True, help="folder holding the wpD7 run folders")
    ap.add_argument("--addendum", type=Path, required=True)
    ap.add_argument("--status", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=None, help="default: daps/experiments/analysis")
    a = ap.parse_args(argv)
    dirs = sorted(p for p in a.runs.iterdir() if p.is_dir() and (p / "summary.json").exists() and "-wpD7-" in p.name)
    d = build(dirs, a.addendum, a.status)
    write("capacity_h2b.json", d, a.out_dir)
    print(json.dumps({"verdict": d["verdict"], "cells": len(d["rows"]), "skipped": d["skipped_cells"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
