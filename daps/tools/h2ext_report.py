#!/usr/bin/env python3
"""Results of the H2 extension (exploratory, DEV split, after the freeze): table, intervals, the frozen H2 rule per cell.

    python tools/h2ext_report.py RUN_DIR [RUN_DIR ...] --freeze experiments/configs/freeze_wpD.json \
        --dcal docs/ops/2026-12-02-h2-ext/dcal_params.json --out docs/ops/2026-12-02-h2-ext/results_h2ext.json \
        --figure docs/ops/2026-12-02-h2-ext/fig_h2ext_makespan.png

Reads the cell runs written by ``tools/testbed_run.py`` (``summary.json`` with per-request latency, K, status and
the manifest's cell). Per workflow, memory cap and policy: n, requests done, median latency over all requests
(as ``analysis/placement.py`` does, the first request starts cold) and over the warm ones (first request dropped),
bootstrap 95 % intervals (10,000 resamples, seed 20261202), mean K. Per workflow and cap, D, D-ver and D-cal against
P0: relative change of the median with a bootstrap interval, and the frozen H2 rule for one cell ("D serves at least
10 percentage points more requests within the latency bound, or cuts median makespan by at least 10 %"): served
share is read within the job timeout of the testbed driver (1,800 s; the freeze names no bound), so the makespan
branch decides. The frozen verdict of H2 is NOT changed by this file; it is a labelled exploratory extension.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import statistics
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "artifact" / "code")]

POL_ORDER = ["P0", "D", "D-ver", "D-cal"]
BOOT, SEED = 10_000, 20261202
H2_CUT = 0.10


def boot_median(xs: list[float], rng: random.Random) -> tuple[float, float]:
    if len(xs) < 2:
        return (xs[0], xs[0]) if xs else (float("nan"), float("nan"))
    ms = sorted(statistics.median(rng.choices(xs, k=len(xs))) for _ in range(BOOT))
    return ms[int(0.025 * BOOT)], ms[int(0.975 * BOOT)]


def boot_rel(a: list[float], b: list[float], rng: random.Random) -> tuple[float, float]:
    """95 % interval of median(b) / median(a) - 1 (independent resampling of each cell)."""
    out = []
    for _ in range(BOOT):
        ma = statistics.median(rng.choices(a, k=len(a)))
        mb = statistics.median(rng.choices(b, k=len(b)))
        out.append(mb / ma - 1.0)
    out.sort()
    return out[int(0.025 * BOOT)], out[int(0.975 * BOOT)]


def load_cells(runs: list[Path]) -> list[dict]:
    cells = []
    for r in runs:
        try:
            s = json.loads((r / "summary.json").read_text())
            m = json.loads((r / "manifest.json").read_text())
        except (OSError, json.JSONDecodeError):
            continue
        cell = m.get("cell") or {}
        if not str(cell.get("name", "")).startswith("h2x-"):
            continue
        reqs = s["requests"]
        done = [x for x in reqs if x["status"] == "done" and x.get("latency") is not None]
        cells.append({"run_id": s["run_id"], "name": cell["name"], "workflow": s["workflow"], "policy": s["policy"],
                      "cap_gb": cell.get("mem_cap_gb", s.get("mem_cap_gb")), "n": len(reqs), "n_done": len(done),
                      "lat": [x["latency"] for x in done], "K": [x.get("K") for x in done],
                      "est": [x.get("est_makespan_s") for x in done],
                      "freeze_sha256": m.get("freeze_sha256")})
    return cells


def build(cells: list[dict], dcal: dict | None, freeze: Path | None) -> dict:
    rng = random.Random(SEED)
    rows = []
    for c in sorted(cells, key=lambda c: (c["workflow"], c["cap_gb"], POL_ORDER.index(c["policy"]) if c["policy"] in POL_ORDER else 9)):
        lat = c["lat"]
        warm = lat[1:] if len(lat) > 1 else lat
        lo, hi = boot_median(lat, rng) if lat else (None, None)
        wlo, whi = boot_median(warm, rng) if warm else (None, None)
        ks = [k for k in c["K"] if k is not None]
        est = [e for e in c.get("est", []) if e is not None]
        rows.append({"run_id": c["run_id"], "workflow": c["workflow"], "mem_cap_gb": c["cap_gb"], "policy": c["policy"],
                     "n": c["n"], "n_done": c["n_done"], "served_share": c["n_done"] / c["n"] if c["n"] else None,
                     "makespan_median_s": statistics.median(lat) if lat else None, "ci_lo": lo, "ci_hi": hi,
                     "warm_median_s": statistics.median(warm) if warm else None, "warm_ci_lo": wlo, "warm_ci_hi": whi,
                     "latency_s": lat, "K_mean": statistics.mean(ks) if ks else None, "K": ks[0] if ks else None,
                     "planned_makespan_median_s": statistics.median(est) if est else None})
    by = {(r["workflow"], r["mem_cap_gb"], r["policy"]): r for r in rows}
    cmp_rows = []
    for (wf, cap) in sorted({(r["workflow"], r["mem_cap_gb"]) for r in rows}):
        p0 = by.get((wf, cap, "P0"))
        for pol in ("D", "D-ver", "D-cal"):
            x = by.get((wf, cap, pol))
            if not p0 or not x or not p0["latency_s"] or not x["latency_s"]:
                continue
            rel = x["makespan_median_s"] / p0["makespan_median_s"] - 1.0
            lo, hi = boot_rel(p0["latency_s"], x["latency_s"], rng)
            wrel = (x["warm_median_s"] / p0["warm_median_s"] - 1.0) if p0["warm_median_s"] and x["warm_median_s"] else None
            served_gain_pp = 100 * ((x["served_share"] or 0) - (p0["served_share"] or 0))
            cmp_rows.append({"workflow": wf, "mem_cap_gb": cap, "policy": pol, "rel_change_median": rel,
                             "rel_ci_lo": lo, "rel_ci_hi": hi, "rel_change_warm_median": wrel,
                             "served_gain_pp": served_gain_pp,
                             "h2_rule_met": bool(rel <= -H2_CUT or served_gain_pp >= 10.0),
                             "h2_rule_met_ci_upper_below_cut": bool(hi <= -H2_CUT)})
    summary = {}
    for pol in ("D", "D-cal"):
        rs = [r for r in cmp_rows if r["policy"] == pol]
        summary[pol] = {"cells": len(rs), "rule_met_cells": sum(r["h2_rule_met"] for r in rs),
                        "rule_met_with_ci_cells": sum(r["h2_rule_met_ci_upper_below_cut"] for r in rs)}
    for r in rows:
        r.pop("latency_s")
    return {"schema": "daps.h2ext_results/v1", "exploratory": True, "split": "dev", "evidence_level": "testbed",
            "note": "H2 extension, after the freeze: a pool of RTX 4090 pods on a private network with emulated 12 and 16 GB "
                    "caps (ComfyUI reserve-VRAM plus a per-process CUDA allocation cap), W5 on the natural 24 GB card. "
                    "The frozen H2 verdict (not supported on the pre-registered Spark grid) is not changed by this file.",
            "freeze_sha256": hashlib.sha256(freeze.read_bytes()).hexdigest() if freeze else None,
            "dcal": (dcal or {}).get("params"), "rows": rows, "vs_p0": cmp_rows, "h2_rule_summary": summary,
            "run_ids": sorted(c["run_id"] for c in cells), "bootstrap": {"resamples": BOOT, "seed": SEED},
            "rule": "per cell: median makespan cut >= 10 % vs P0, or served share +10 pp (served within the 1,800 s job "
                    "timeout: the freeze names no latency bound)"}


def figure(res: dict, out: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    colors = {"P0": "#3987e5", "D": "#2e7d4f", "D-ver": "#6b6a64", "D-cal": "#a5650a"}
    cells = sorted({(r["workflow"], r["mem_cap_gb"]) for r in res["rows"]})
    fig, axes = plt.subplots(1, len(cells), figsize=(2.3 * len(cells) + 0.8, 3.2), squeeze=False)
    for ax, (wf, cap) in zip(axes[0], cells):
        for i, pol in enumerate(POL_ORDER):
            r = next((x for x in res["rows"] if x["workflow"] == wf and x["mem_cap_gb"] == cap and x["policy"] == pol), None)
            if not r or r["makespan_median_s"] is None:
                continue
            ax.errorbar(i, r["makespan_median_s"], yerr=[[r["makespan_median_s"] - r["ci_lo"]], [r["ci_hi"] - r["makespan_median_s"]]],
                        fmt="o", color=colors[pol], capsize=3)
        ax.set_title(f"{wf}, {cap} GB", fontsize=8.5, loc="left")
        ax.set_xticks(range(len(POL_ORDER)), POL_ORDER, fontsize=7, rotation=30)
        ax.tick_params(labelsize=7)
        ax.set_ylim(bottom=0)
    axes[0][0].set_ylabel("median request latency (s)", fontsize=8)
    fig.text(0.01, -0.02, "H2 extension (exploratory, dev prompts, RTX 4090 pods on a private network, emulated caps). "
             "Bars: bootstrap 95 % CI; n = 10 requests per cell, the first starts cold. P0 whole workflow; D, D-ver frozen; "
             "D-cal post-freeze.", fontsize=6, color="#6b6a64")
    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, bbox_inches="tight")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--freeze", type=Path, default=None)
    ap.add_argument("--dcal", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--figure", type=Path, default=None)
    a = ap.parse_args(argv)
    cells = load_cells(a.runs)
    if not cells:
        raise SystemExit("no h2x cell runs found")
    res = build(cells, json.loads(a.dcal.read_text()) if a.dcal else None, a.freeze)
    a.out.write_text(json.dumps(res, indent=1) + "\n")
    if a.figure:
        figure(res, a.figure)
    print(json.dumps(res["h2_rule_summary"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
