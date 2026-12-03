#!/usr/bin/env python3
"""wpD5 simulator results: one row per run, cell aggregates, paired policy comparisons, simulator analogues
of the frozen hypotheses. SENSITIVITY ONLY: the simulator failed the frozen acceptance (simval p90 35.4 % > 20 %).

    python daps/tools/wpd5_results.py --runs experiments/configs/wpD5/runs_main.txt --bound 120 \
        --out docs/ops/2026-12-01-wpD5

Reads only the run folders' ``summary.json`` and ``manifest.json``. Writes ``runs_table.csv`` (every run, with
its summary and request-trace sha256; ``summary_content_sha256`` hashes the summary without its run_id, sorted
keys, so a re-run of the same config reproduces it: the simulator is deterministic, checked 2026-12-01) and
``wpd5_results.json`` (cells, comparisons, hypotheses, the cloud-price economics of the simulated pools).

Metrics per run
* makespan of a request = completion − arrival (the simulator's ``latency``); median, p90 over completed requests;
* served share = requests completed within the latency bound / all requests (bound not set by the freeze: given
  here, plus a sweep of 60/120/300 s);
* throughput = requests completed by the end of the arrival horizon (3600 s) per hour;
* model-load time = sum of the profiled load times of every model load (``load_s``, engine counter);
* work lost = seconds of sub-job execution discarded by departures (``work_lost_s``).
Paired comparisons use the same seed (identical request trace, checked by request_trace_sha256): per-seed
difference, mean with a percentile-bootstrap 95 % CI over seeds (10 000 resamples, seed 20261201).
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

D = Path(__file__).resolve().parents[1]
RUNS = D / "experiments" / "runs"
DEVICES = ["rtx3090", "rtx4090", "rtx5090", "spark"]
BOUNDS = (60.0, 120.0, 300.0)
HORIZON = 3600.0
NAME = re.compile(r"-wpD5-sim-mixed(\d+)-(none|trace)-(.+)-s(\d+)-\d\d$")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def q(x, p):
    return float(np.quantile(x, p)) if len(x) else None


def one(rid: str) -> dict:
    d = RUNS / rid
    s, m = json.loads((d / "summary.json").read_text()), json.loads((d / "manifest.json").read_text())
    n, av, pol, seed = NAME.search(rid).groups()
    reqs = s["requests"]
    lat = np.array([r["latency"] for r in reqs if r.get("latency") is not None])
    done_h = sum(1 for r in reqs if r.get("complete") is not None and r["complete"] <= HORIZON)
    busy = defaultdict(float)
    for pid, v in s["providers"].items():
        busy[DEVICES[int(pid[1:]) % 4]] += v["busy_s"]
    by_wf = defaultdict(list)
    for r in reqs:
        if r.get("latency") is not None:
            by_wf[r["workflow_id"]].append(r["latency"])
    row = {"run_id": rid, "n": int(n), "avail": av, "policy": s["policy"], "seed": int(seed),
           "requests": len(reqs), "completed": int(len(lat)), "completed_by_horizon": done_h,
           "throughput_per_h": done_h / HORIZON * 3600,
           "makespan_p50_s": q(lat, 0.5), "makespan_p90_s": q(lat, 0.9), "makespan_mean_s": float(lat.mean()) if len(lat) else None,
           **{f"served_{int(b)}s": float((lat <= b).sum()) / max(1, len(reqs)) for b in BOUNDS},
           "subjobs": len(s["subjobs"]), "subjobs_per_request": len(s["subjobs"]) / max(1, len(reqs)),
           **{k: s.get(k) for k in ("loads", "load_s", "evictions", "bytes", "work_lost_s", "replacements",
                                    "verifications", "unserved", "reclaims")},
           **{f"busy_s_{dv}": busy[dv] for dv in DEVICES},
           "verify_s": sum(v.get("verify_s", 0.0) for v in s["providers"].values()),
           **{f"makespan_p50_{w}_s": q(np.array(v), 0.5) for w, v in sorted(by_wf.items())},
           "request_trace_sha256": m.get("request_trace_sha256"), "summary_sha256": sha(d / "summary.json"),
           "summary_content_sha256": hashlib.sha256(json.dumps({k: v for k, v in s.items() if k != "run_id"},
                                                               sort_keys=True).encode()).hexdigest(),
           "checks_freeze_sha256": m.get("checks_freeze_sha256")}
    return row


def boot_mean(x, n_boot=10000, seed=20261201):
    x = np.asarray([v for v in x if v is not None and np.isfinite(v)], float)
    if len(x) == 0:
        return None, None, None
    rng = np.random.default_rng(seed)
    b = rng.choice(x, (n_boot, len(x)), replace=True).mean(1)
    return float(x.mean()), float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--bound", type=float, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--prices", type=Path, default=D / "experiments" / "configs" / "prices.json")
    ap.add_argument("--workers", type=int, default=6)
    a = ap.parse_args()
    rids = sorted(set(a.runs.read_text().split()))
    with ProcessPoolExecutor(a.workers) as ex:
        rows = list(ex.map(one, rids, chunksize=8))
    a.out.mkdir(parents=True, exist_ok=True)
    cols = sorted({k for r in rows for k in r}, key=lambda k: list(rows[0]).index(k) if k in rows[0] else 999)
    with (a.out / "runs_table.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)
    freeze = {r["checks_freeze_sha256"] for r in rows}
    bkey = f"served_{int(a.bound)}s"

    # ---- cells
    cell = defaultdict(list)
    for r in rows:
        cell[(r["n"], r["avail"], r["policy"])].append(r)
    cells = []
    for (n, av, pol), rr in sorted(cell.items()):
        c = {"n": n, "avail": av, "policy": pol, "reps": len(rr)}
        for k in ("makespan_p50_s", "makespan_p90_s", "makespan_mean_s", "served_60s", "served_120s", "served_300s",
                  "throughput_per_h", "load_s", "loads", "work_lost_s", "replacements", "bytes", "subjobs_per_request",
                  "verify_s", "completed", "requests"):
            m, lo, hi = boot_mean([x[k] for x in rr])
            c[k] = {"mean": m, "lo": lo, "hi": hi}
        cells.append(c)

    # ---- paired comparisons (same seed = same request trace)
    idx = {(r["n"], r["avail"], r["policy"], r["seed"]): r for r in rows}
    pools = sorted({r["n"] for r in rows})
    avs = sorted({r["avail"] for r in rows})

    def paired(n, av, a_pol, b_pol, metric, rel=False):
        diffs, mism = [], 0
        for (nn, aa, pp, sd), ra in idx.items():
            if (nn, aa, pp) != (n, av, a_pol):
                continue
            rb = idx.get((n, av, b_pol, sd))
            if rb is None:
                continue
            if ra["request_trace_sha256"] != rb["request_trace_sha256"]:
                mism += 1
                continue
            x, y = ra[metric], rb[metric]
            if x is None or y is None:
                continue
            diffs.append((x - y) / y if rel and y else (x - y) if not rel else np.nan)
        m, lo, hi = boot_mean(diffs)
        return {"a": a_pol, "b": b_pol, "metric": metric, "relative": rel, "mean_diff": m, "lo": lo, "hi": hi,
                "pairs": len(diffs), "trace_mismatch": mism}

    comps = []
    for n in pools:
        for av in avs:
            for a_pol, b_pol, met, rel in [
                    ("D", "P0", bkey, False), ("D", "P0", "makespan_p50_s", True),
                    ("P0", "D", "throughput_per_h", True), ("P1", "D", "throughput_per_h", True),
                    ("D", "D-res", "load_s", True), ("D", "D-res", "makespan_p50_s", True),
                    ("D", "D-ver", "makespan_p50_s", False), ("D", "D-set", "makespan_p50_s", False),
                    ("D", "D-avail", "work_lost_s", True), ("D", "D-avail", "work_lost_s", False),
                    ("D", "D-link", "makespan_p50_s", True), ("D", "D-part", "makespan_p50_s", True),
                    ("D", "P4", "makespan_p50_s", True), ("D", "P5", "makespan_p50_s", True)]:
                c = paired(n, av, a_pol, b_pol, met, rel)
                comps.append({"n": n, "avail": av, **c})

    def get(n, av, a_pol, b_pol, met, rel):
        for c in comps:
            if (c["n"], c["avail"], c["a"], c["b"], c["metric"], c["relative"]) == (n, av, a_pol, b_pol, met, rel):
                return c

    def cellv(n, av, pol, k):
        for c in cells:
            if (c["n"], c["avail"], c["policy"]) == (n, av, pol):
                return c[k]["mean"]

    # ---- hypotheses, simulator analogues (indicative; the testbed tests are wpD3's)
    hyp = []
    for n in pools:
        for av in avs:
            s_pp = get(n, av, "D", "P0", bkey, False)
            mk = get(n, av, "D", "P0", "makespan_p50_s", True)
            h2 = (s_pp["mean_diff"] is not None and s_pp["mean_diff"] >= 0.10) or (mk["mean_diff"] is not None and mk["mean_diff"] <= -0.10)
            t0, t1 = get(n, av, "P0", "D", "throughput_per_h", True), get(n, av, "P1", "D", "throughput_per_h", True)
            h3 = all(t["mean_diff"] is not None and 1 + t["mean_diff"] >= 0.95 for t in (t0, t1))
            ld = get(n, av, "D", "D-res", "load_s", True)
            h4 = ld["mean_diff"] is not None and ld["mean_diff"] <= -0.10
            med_d = cellv(n, av, "D", "makespan_p50_s")
            cv, cs = get(n, av, "D", "D-ver", "makespan_p50_s", False), get(n, av, "D", "D-set", "makespan_p50_s", False)
            cost = max(0.0, cv["mean_diff"] or 0.0) + max(0.0, cs["mean_diff"] or 0.0)
            gain_s = -(mk["mean_diff"] or 0.0) * (cellv(n, av, "P0", "makespan_p50_s") or 0.0)
            h7 = med_d is not None and cost <= 0.05 * med_d and gain_s > cost
            wl, wl_abs = get(n, av, "D", "D-avail", "work_lost_s", True), get(n, av, "D", "D-avail", "work_lost_s", False)
            h8 = None if av == "none" else (wl["mean_diff"] is not None and wl["mean_diff"] <= -0.10)
            hyp.append({"n": n, "avail": av,
                        "H2_sim": {"served_pp_D_minus_P0": s_pp, "median_makespan_rel_D_vs_P0": mk, "support": bool(h2)},
                        "H3_sim": {"P0_over_D": t0, "P1_over_D": t1, "support": bool(h3)},
                        "H4_sim": {"load_time_rel_D_vs_Dres": ld, "support": bool(h4)},
                        "H7_sim": {"D_minus_Dver_s": cv, "D_minus_Dset_s": cs, "cost_s": cost,
                                   "median_makespan_D_s": med_d, "cost_share": cost / med_d if med_d else None,
                                   "H2_gain_s": gain_s, "support": bool(h7)},
                        "H8_sim": {"work_lost_rel_D_vs_Davail": wl, "work_lost_diff_s": wl_abs,
                                   "support": h8 if h8 is None else bool(h8)}})

    # ---- cloud-price economics of the simulated pools (RTX busy time only; GB10 has no rental price)
    pr = {p["id"]: p for p in json.loads(a.prices.read_text())["prices"]}
    eco = []
    for (n, av, pol), rr in sorted(cell.items()):
        for tier in ("community", "secure"):
            per = []
            for r in rr:
                usd = sum(r[f"busy_s_{dv}"] / 3600 * pr[f"cloud-{dv}-{tier}"]["value"] for dv in DEVICES[:3])
                per.append(usd / max(1, r["completed"]))
            m, lo, hi = boot_mean(per)
            eco.append({"n": n, "avail": av, "policy": pol, "tier": tier, "usd_per_request_rtx_busy": m, "lo": lo, "hi": hi,
                        "spark_busy_s_per_request": float(np.mean([r["busy_s_spark"] / max(1, r["completed"]) for r in rr]))})

    out = {"generated_by": {"script": "daps/tools/wpd5_results.py"}, "freeze_sha256": sorted(f for f in freeze if f),
           "evidence_level": "simulator", "reporting": "sensitivity only",
           "acceptance": {"simval": "experiments/analysis/simval.json (commit 36b27a8)", "median_error": 0.034,
                          "p90_error": 0.354, "best_policy_agreement": "18/20", "accepted": False,
                          "rule": "freeze simulator_acceptance: above either bar, simulator-only results are shown only as sensitivity"},
           "latency_bound_s": a.bound, "bound_note": "not set by the freeze; chosen post-freeze",
           "runs": len(rows), "pools": pools, "availability": avs, "cells": cells, "comparisons": comps,
           "hypotheses_sim": hyp, "economics_cloud": eco,
           "prices": [pr[k] for k in sorted(pr)]}
    (a.out / "wpd5_results.json").write_text(json.dumps(out, indent=1) + "\n")
    print(a.out / "wpd5_results.json", len(rows), "runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
