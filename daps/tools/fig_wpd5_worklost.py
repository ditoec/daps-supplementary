#!/usr/bin/env python3
"""Figure (wpD5, simulator, sensitivity only: not accepted by simval): work lost to provider departures, D vs D-avail (no departure term),
under the synthetic availability trace, per pool size (H8's simulator part).

    python daps/tools/fig_wpd5_worklost.py docs/ops/2026-12-01-wpD5/wpd5_results.json --out docs/ops/figures/fig_wpd5_worklost.png

Bars: mean over seeds of the run's discarded execution seconds; whisker = bootstrap 95 % CI; above each pair the
paired relative difference (D vs D-avail, same request trace) with its CI. Writes ``<out>.json``.
"""
from __future__ import annotations

import argparse
import json
import textwrap
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

COL = {"D": "#2a78d6", "D-avail": "#eb6834"}
WRAP = 100
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("results", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    R = json.loads(a.results.read_text())
    pools = sorted({c["n"] for c in R["cells"]})
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8})
    fig, ax = plt.subplots(figsize=(4.6, 3.0))
    w, out = 0.36, {}
    for i, n in enumerate(pools):
        top = 0
        for j, pol in enumerate(["D", "D-avail"]):
            c = next(c for c in R["cells"] if c["n"] == n and c["avail"] == "trace" and c["policy"] == pol)
            v = c["work_lost_s"]
            x = i + (j - 0.5) * (w + 0.02)
            ax.bar(x, v["mean"], w, color=COL[pol], label=pol if i == 0 else None, zorder=2)
            ax.plot([x, x], [v["lo"], v["hi"]], color=INK, lw=1, zorder=3)
            top = max(top, v["hi"])
            out[f"{n}|{pol}"] = v
        cmp = next(c for c in R["comparisons"] if c["n"] == n and c["avail"] == "trace" and c["a"] == "D"
                   and c["b"] == "D-avail" and c["metric"] == "work_lost_s" and c["relative"])
        out[f"{n}|rel"] = cmp
        if cmp["mean_diff"] is not None:
            ax.text(i, top * 1.04, f"{cmp['mean_diff'] * 100:+.0f} %\n[{cmp['lo'] * 100:+.0f}, {cmp['hi'] * 100:+.0f}]",
                    ha="center", va="bottom", fontsize=7, color=INK)
    ax.set_xticks(range(len(pools)), [f"{n} providers" for n in pools])
    ax.set_ylabel("work lost per run (s of execution)")
    ax.grid(axis="y", color=GRID, lw=0.6, zorder=0)
    ax.margins(y=0.25)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    for sp in ("left", "bottom"):
        ax.spines[sp].set_color(MUTED)
    ax.tick_params(colors=MUTED)
    ax.legend(frameon=False, loc="upper left")
    fig.text(0.01, 0.0, textwrap.fill(width=WRAP, text="Simulator, SENSITIVITY ONLY (not accepted: simval p90 error 35 % > 20 %), SYNTHETIC trace (exponential, available 1800 s / off 300 s). "
             "Label: paired difference D vs D-avail, mean [95 % CI]."), fontsize=6.3, color=MUTED, va="top")
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"results": str(a.results), "cells": out}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
