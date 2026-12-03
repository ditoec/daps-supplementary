#!/usr/bin/env python3
"""Figure (wpD5, simulator, sensitivity only: not accepted by simval): share of requests served within the latency bound vs pool size, per policy.

    python daps/tools/fig_wpd5_capacity.py docs/ops/2026-12-01-wpD5/wpd5_results.json --out docs/ops/figures/fig_wpd5_capacity.png

Two panels (availability none / synthetic trace). Lines: mean over repetitions of the per-run served share, with the
bootstrap 95 % CI as a band. D and the baselines P0, P1, P4, P5 in colour (fixed slot order); P2, P3 in grey; the
ablations are in the makespan figure. Writes ``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

COL = {"D": "#2a78d6", "P0": "#eb6834", "P1": "#1baf7a", "P4": "#eda100", "P5": "#e87ba4"}
GREY = {"P2": "#9a9993", "P3": "#c3c2b7"}
WRAP = 150
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    R = json.loads(a.results.read_text())
    bound = int(R["latency_bound_s"])
    key = f"served_{bound}s"
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8})
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 3.1), sharey=True)
    plotted = {}
    for ax, av in zip(axes, ["none", "trace"]):
        for pol in [*GREY, *COL]:
            pts = sorted((c["n"], c[key]) for c in R["cells"] if c["avail"] == av and c["policy"] == pol)
            if not pts:
                continue
            xs = [p[0] for p in pts]
            m = [p[1]["mean"] * 100 for p in pts]
            lo = [p[1]["lo"] * 100 for p in pts]
            hi = [p[1]["hi"] * 100 for p in pts]
            col = COL.get(pol, GREY.get(pol))
            ax.fill_between(xs, lo, hi, color=col, alpha=0.18, lw=0)
            ax.plot(xs, m, color=col, lw=2, marker="o", ms=4, ls="-" if pol in COL else "--", label=pol,
                    zorder=3 if pol == "D" else 2)
            plotted[f"{av}|{pol}"] = [{"n": x, "mean_pct": mm, "lo_pct": l, "hi_pct": h} for x, mm, l, h in zip(xs, m, lo, hi)]
        ax.set_xticks(sorted({c["n"] for c in R["cells"]}))
        ax.set_xlabel("providers in the pool")
        ax.set_title("no departures" if av == "none" else "synthetic availability trace", loc="left", color=INK, fontsize=8.5)
        ax.grid(axis="y", color=GRID, lw=0.6)
        ax.set_ylim(0, 102)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        for sp in ("left", "bottom"):
            ax.spines[sp].set_color(MUTED)
        ax.tick_params(colors=MUTED)
    axes[0].set_ylabel(f"requests served within {bound} s (%)")
    h, l = axes[0].get_legend_handles_labels()
    order = [l.index(p) for p in ["D", "P0", "P1", "P4", "P5", "P2", "P3"] if p in l]
    fig.legend([h[i] for i in order], [l[i] for i in order], loc="upper center", ncol=7, frameon=False,
               bbox_to_anchor=(0.5, 1.06))
    fig.text(0.01, 0.0, textwrap.fill(width=WRAP, text=f"Simulator, SENSITIVITY ONLY (not accepted: simval p90 error 35 % > 20 %). Mixed pools, RTX 3090/4090/5090 and GB10 in equal shares; W1-W5 equal mix; "
             f"0.03 requests/s per provider; mean over {min(c['reps'] for c in R['cells'])} seeds per cell, band = bootstrap 95 % CI. "
             f"Lines at 100 % overlap (D, P0, P1); P3 (HEFT) and P4 (HEFT-M) give identical results and overlap. "
             f"Requests a policy cannot place with a calibrated independent verifier count as not served."), fontsize=6.5, color=MUTED, va="top")
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"results": str(a.results), "latency_bound_s": bound,
                                                      "series": plotted}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
