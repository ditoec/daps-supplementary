#!/usr/bin/env python3
"""Figure (wpD5, simulator, sensitivity only: not accepted by simval): median request makespan per policy and ablation, per pool size.

    python daps/tools/fig_wpd5_makespan.py docs/ops/2026-12-01-wpD5/wpd5_results.json --avail none --out docs/ops/figures/fig_wpd5_makespan.png

One panel per pool size; one row per policy (baselines, D, ablations); dot = mean over seeds of the per-run median
makespan, whisker = bootstrap 95 % CI; log scale, because saturated policies queue far past the arrival horizon.
D in blue, others in grey. Writes ``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.ticker import FuncFormatter, LogLocator, NullFormatter  # noqa: E402

ORDER = ["P0", "P1", "P2", "P3", "P4", "P5", "D", "D-res", "D-link", "D-ver", "D-set", "D-avail", "D-part"]
WRAP = 150
BLUE, GREYC, INK, MUTED, GRID = "#2a78d6", "#6b6a64", "#1f1f1e", "#6b6a64", "#e4e3de"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--avail", default="none")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    R = json.loads(a.results.read_text())
    pools = sorted({c["n"] for c in R["cells"]})
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8})
    fig, axes = plt.subplots(1, len(pools), figsize=(7.2, 3.6), sharey=True)
    out = {}
    for ax, n in zip(axes, pools):
        for i, pol in enumerate(ORDER):
            c = next((c for c in R["cells"] if c["n"] == n and c["avail"] == a.avail and c["policy"] == pol), None)
            if c is None:
                continue
            v = c["makespan_p50_s"]
            col = BLUE if pol == "D" else GREYC
            y = len(ORDER) - 1 - i
            ax.plot([v["lo"], v["hi"]], [y, y], color=col, lw=2, solid_capstyle="round")
            ax.plot([v["mean"]], [y], "o", color=col, ms=5, mec="white", mew=1)
            out[f"{n}|{pol}"] = v
        ax.set_xscale("log")
        lo_, hi_ = ax.get_xlim()
        ax.xaxis.set_major_locator(LogLocator(base=10, subs=(1.0, 3.0) if hi_ / lo_ < 300 else (1.0,)))
        ax.xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:g}"))
        ax.xaxis.set_minor_formatter(NullFormatter())
        ax.set_title(f"{n} providers", loc="left", color=INK, fontsize=8.5)
        ax.grid(axis="x", color=GRID, lw=0.6, which="major")
        ax.axhline(len(ORDER) - 7.5, color=GRID, lw=0.8)
        for sp in ("top", "right", "left"):
            ax.spines[sp].set_visible(False)
        ax.spines["bottom"].set_color(MUTED)
        ax.tick_params(colors=MUTED, length=0, axis="y")
        ax.set_xlabel("median makespan (s, log)")
    axes[0].set_yticks(range(len(ORDER)), ORDER[::-1])
    for t in axes[0].get_yticklabels():
        t.set_color(INK)
    fig.text(0.01, 0.0, textwrap.fill(width=WRAP, text=f"Simulator, SENSITIVITY ONLY (not accepted: simval p90 error 35 % > 20 %), availability: {a.avail}. Mean over seeds of each run's median request makespan "
             "(completion - arrival), over COMPLETED requests only: where a policy completes few requests (P2-P5 in the 6-provider "
             "pool: 3-21 %, see the capacity figure) its median describes the survivors. Whisker = bootstrap 95 % CI. Below the line: D's ablations."), fontsize=6.5, color=MUTED, va="top")
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"results": str(a.results), "avail": a.avail, "cells": out}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
