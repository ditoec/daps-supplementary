#!/usr/bin/env python3
"""Figure + table: simulator-predicted vs testbed-measured median request latency per configuration
(runbook 6.4; D2.3), with the error statistics against the acceptance bars in the freeze.

    python daps/tools/fig_simval.py PAIRS.json --runs daps/experiments/runs --freeze daps/experiments/configs/freeze_wpD.json \
        --out docs/ops/figures/fig_simval.png

``PAIRS.json``: ``[{"cell": "sv-w1-d-home", "workflow": "W1", "policy": "D", "link_profile": "home100m40ms",
"testbed": RUN_ID, "simulator": RUN_ID}, ...]``. Writes ``<out>`` (scatter, log-log, 1:1 line, ±20 % band) and
``<out>.json`` (per configuration: medians, error; median / p90 / max error; best-policy agreement per
(workflow, link profile) group: the policy with the lowest median on the testbed vs in the simulator).
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

COLORS = {"P0": "#2a78d6", "P4": "#eb6834", "D": "#1baf7a", "D-res": "#eda100", "D-ver": "#e87ba4"}
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"


def lat(run: Path, n: int | None):
    """Latencies of the first ``n`` requests (by job id, i.e. arrival order; all if ``n`` is None)."""
    rs = sorted(json.loads((run / "summary.json").read_text())["requests"], key=lambda r: r["id"])
    rs = rs[:n] if n else rs
    return [r["latency"] for r in rs if r.get("latency") is not None], len(rs)


def spread(v: list[float]) -> float:
    """Interquartile range / median of one testbed cell (0 with fewer than 2 values)."""
    if len(v) < 2:
        return 0.0
    q = statistics.quantiles(v, n=4, method="inclusive")
    return (q[2] - q[0]) / statistics.median(v)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pairs", type=Path)
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--freeze", type=Path, default=None)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    pairs = json.loads(a.pairs.read_text())
    rows = []
    for p in pairs:
        n = p.get("reps")
        tv, Nt = lat(a.runs / p["testbed"], n)
        sv, Ns = lat(a.runs / p["simulator"], n)
        t = statistics.median(tv) if tv else None
        s = statistics.median(sv) if sv else None
        err = abs(s - t) / t if t and s is not None else None
        rows.append({**p, "testbed_median_s": t, "sim_median_s": s, "error": err, "testbed_latencies_s": tv,
                     "sim_latencies_s": sv, "n_testbed_done": len(tv), "n_testbed": Nt, "n_sim": len(sv),
                     "testbed_iqr_over_median": spread(tv)})
    errs = sorted(r["error"] for r in rows if r["error"] is not None)
    q = lambda xs, f: xs[min(len(xs) - 1, int(round(f * (len(xs) - 1))))] if xs else None  # noqa: E731
    groups = {}
    for r in rows:
        groups.setdefault((r["workflow"], r["link_profile"]), []).append(r)
    # Best policy (runbook 6.4, freeze "best_policy_agreement_min"): within a (workflow, link profile) group,
    # a configuration is "best" if its median is within tol of the group's lowest median, tol = the larger
    # testbed spread (IQR / median) of the group's cells, at least 5 % ("ties within the testbed's own spread
    # count as agreement"); the same tol is applied to the simulator. A configuration agrees when it is best in
    # both or in neither; a group agrees when the simulator's best set contains the testbed's best policy.
    agree, n_groups, ranking = 0, 0, []
    for (w, lp), rs in sorted(groups.items()):
        rs = [r for r in rs if r["testbed_median_s"] and r["sim_median_s"] is not None]
        if len(rs) < 2:
            continue
        n_groups += 1
        tol = max([0.05] + [r["testbed_iqr_over_median"] for r in rs])
        tb_min, sim_min = min(r["testbed_median_s"] for r in rs), min(r["sim_median_s"] for r in rs)
        for r in rs:
            r["best_testbed"] = r["testbed_median_s"] <= tb_min * (1 + tol)
            r["best_sim"] = r["sim_median_s"] <= sim_min * (1 + tol)
            r["best_agree"] = r["best_testbed"] == r["best_sim"]
            r["tie_tol"] = tol
        bt = min(rs, key=lambda r: r["testbed_median_s"])["policy"]
        ok = any(r["best_sim"] and r["policy"] == bt for r in rs)
        agree += ok
        ranking.append({"workflow": w, "link_profile": lp, "tol": tol, "best_testbed": bt,
                        "best_testbed_set": [r["policy"] for r in rs if r["best_testbed"]],
                        "best_sim_set": [r["policy"] for r in rs if r["best_sim"]], "agree": ok})
    cfg_agree = sum(1 for r in rows if r.get("best_agree"))
    stats = {"n_configs": len(errs), "median_error": statistics.median(errs) if errs else None,
             "p90_error": q(errs, 0.9), "max_error": max(errs) if errs else None,
             "best_policy_groups": n_groups, "best_policy_agreement_groups": agree,
             "best_policy_agreement_configs": cfg_agree,
             "configs_in_groups": sum(1 for r in rows if "best_agree" in r)}
    if a.freeze:
        acc = json.loads(a.freeze.read_text())["simulator_acceptance"]
        stats["acceptance"] = acc
        stats["passes"] = {"median": stats["median_error"] is not None and stats["median_error"] <= acc["median_makespan_error"],
                           "p90": stats["p90_error"] is not None and stats["p90_error"] <= acc["p90_makespan_error"],
                           "best_policy": cfg_agree >= acc["best_policy_agreement_min"]}
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": MUTED})
    fig, ax = plt.subplots(figsize=(5.2, 4.6))
    vals = [v for r in rows for v in (r["testbed_median_s"], r["sim_median_s"]) if v]
    lo, hi = min(vals) * 0.7, max(vals) * 1.4
    xs = [lo, hi]
    ax.fill_between(xs, [x * 0.8 for x in xs], [x * 1.2 for x in xs], color=GRID, alpha=0.7, lw=0, label="±20 %")
    ax.plot(xs, xs, color=MUTED, lw=1)
    marks = {"fabric": "o", "home100m40ms": "s"}
    for r in rows:
        if r["testbed_median_s"] and r["sim_median_s"] is not None:
            ax.scatter(r["testbed_median_s"], r["sim_median_s"], s=36, color=COLORS.get(r["policy"], INK),
                       marker=marks.get(r["link_profile"], "^"), edgecolor="white", linewidth=0.6, zorder=3)
            ax.annotate(r["workflow"], (r["testbed_median_s"], r["sim_median_s"]), xytext=(4, -3),
                        textcoords="offset points", fontsize=6.5, color=MUTED)
    ax.set_xscale("log"); ax.set_yscale("log")
    ax.set_xlim(lo, hi); ax.set_ylim(lo, hi)
    ax.set_xlabel("testbed: median request latency (s)")
    ax.set_ylabel("simulator: median request latency (s)")
    from matplotlib.lines import Line2D
    handles = [Line2D([], [], marker="o", ls="", color=c, label=k) for k, c in COLORS.items()
               if any(r["policy"] == k for r in rows)]
    handles += [Line2D([], [], marker=m, ls="", color=MUTED, label=lp) for lp, m in marks.items()
                if any(r["link_profile"] == lp for r in rows)]
    ax.legend(handles=handles, frameon=False, fontsize=7, loc="upper left")
    ax.set_title("Simulator vs testbed: median request latency per configuration (Sparks 3–6)", fontsize=8.5, loc="left")
    fig.text(0.01, -0.04, f"{stats['n_configs']} configurations; error median {stats['median_error']:.1%}, "
             f"p90 {stats['p90_error']:.1%}, max {stats['max_error']:.1%}; best policy agrees in "
             f"{cfg_agree}/{stats['configs_in_groups']} configurations ({agree}/{n_groups} groups).", fontsize=6.5, color=MUTED)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"stats": stats, "ranking": ranking, "configs": rows}, indent=1, default=str))
    print(json.dumps(stats, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
