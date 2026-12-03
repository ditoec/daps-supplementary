#!/usr/bin/env python3
"""wpD3 figures from the analysis files (no run is read directly except the reclaim runs' latencies).

    python daps/tools/fig_wpd3.py --out-dir daps/docs/ops/figures

* ``fig_wpd3_makespan.png``: one panel per (workflow, worker cap) block; median request latency per policy
  with its bootstrap 95 % CI (placement.json); filled = test split, hollow = confirmatory run (H2/H7 cells).
* ``fig_wpd3_reclaim_sharing.png``: (a) time to yield from the host GPU memory log per reclaim point with the
  frozen H9 bar (10 s); (b) request latency of the reclaimed W4 requests per point, with the W4 / D median of
  the cap-24 block without reclaim as reference; (c) sharing throughput gain g_m against M0 (H10 bar g_m > 1).
Writes ``<name>.json`` next to each figure with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import paths  # noqa: E402

POL = ["P0", "P4", "D", "D-res", "D-ver"]
COL = {"P0": "#2a78d6", "P4": "#eb6834", "D": "#1baf7a", "D-res": "#eda100", "D-ver": "#e87ba4"}
MRK = {"P0": "o", "P4": "s", "D": "D", "D-res": "^", "D-ver": "v"}
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"


def style(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.spines["left"].set_color(MUTED)
    ax.spines["bottom"].set_color(MUTED)
    ax.tick_params(colors=MUTED, labelsize=7)
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.set_axisbelow(True)


def makespan(out: Path):
    pl = json.loads((paths.ANALYSIS / "placement.json").read_text())
    conf = pl.get("confirmatory", {}).get("rows", [])
    blocks = sorted({(r["workflow"], r["mem_cap_gb"]) for r in pl["rows"]}, key=lambda x: (x[0], x[1]))
    fig, axs = plt.subplots(2, 4, figsize=(9.2, 4.6))
    plotted = []
    for ax, (w, c) in zip(axs.flat, blocks):
        style(ax)
        for i, p in enumerate(POL):
            for rows, dx, hollow in ((pl["rows"], -0.12, False), (conf, 0.12, True)):
                r = next((x for x in rows if x["workflow"] == w and x["mem_cap_gb"] == c and x["policy"] == p), None)
                if r is None:
                    continue
                x = i + (dx if any(y["workflow"] == w and y["mem_cap_gb"] == c for y in conf) else 0)
                ax.errorbar(x, r["makespan_s_median"], yerr=[[r["makespan_s_median"] - r["ci_lo"]],
                            [r["ci_hi"] - r["makespan_s_median"]]], fmt="none", ecolor=MUTED, elinewidth=0.8, capsize=0)
                ax.plot(x, r["makespan_s_median"], MRK[p], ms=6, color=COL[p], mfc="white" if hollow else COL[p],
                        mew=1.4, zorder=3)
                plotted.append({"workflow": w, "cap_gb": c, "policy": p, "split": "confirmatory" if hollow else "test",
                                "median_s": r["makespan_s_median"], "ci": [r["ci_lo"], r["ci_hi"]], "n": r["n"]})
        ax.set_xticks(range(len(POL)), POL, fontsize=6.5)
        ax.set_title(f"{w}, {c} GB", fontsize=8, color=INK, loc="left")
    for ax in axs[:, 0]:
        ax.set_ylabel("median latency (s)", fontsize=7.5, color=INK)
    from matplotlib.lines import Line2D
    h = [Line2D([], [], marker=MRK[p], ls="", color=COL[p], label=p) for p in POL]
    h += [Line2D([], [], marker="o", ls="", color=MUTED, label="test split"),
          Line2D([], [], marker="o", ls="", color=MUTED, mfc="white", label="confirmatory (H2/H7 cells)")]
    fig.legend(handles=h, loc="lower center", ncol=7, frameon=False, fontsize=7, bbox_to_anchor=(0.5, -0.04))
    fig.suptitle("wpD3 testbed (Sparks 3–6, home100m40ms, one request at a time): median request latency, 95 % CI, "
                 "5 requests per cell", fontsize=8.5, x=0.01, ha="left", color=INK)
    fig.tight_layout(rect=(0, 0.04, 1, 0.97))
    fig.savefig(out / "fig_wpd3_makespan.png", dpi=300, bbox_inches="tight")
    (out / "fig_wpd3_makespan.json").write_text(json.dumps(plotted, indent=1))


def reclaim_sharing(out: Path):
    rc = json.loads((paths.ANALYSIS / "reclaim.json").read_text())
    sh = json.loads((paths.ANALYSIS / "sharing.json").read_text())
    pl = json.loads((paths.ANALYSIS / "placement.json").read_text())
    ref = next(r["makespan_s_median"] for r in pl["rows"] if r["workflow"] == "W4" and r["mem_cap_gb"] == 24
               and r["policy"] == "D")
    pts = ["mid-sampler", "mid-VAE", "mid-upscale"]
    fig, axs = plt.subplots(1, 3, figsize=(9.2, 2.9))
    data = {"yield_s": {}, "latency_s": {}, "g_m": {}, "w4_d_c24_median_s": ref}
    ax = axs[0]
    style(ax)
    for i, p in enumerate(pts):
        v = [r["yield_s"] for r in rc["memory_yield"]["rows"] if r["point"] == p]
        data["yield_s"][p] = v
        ax.plot([i] * len(v), v, "o", ms=5, color="#2a78d6", alpha=0.85)
    ax.axhline(10, color=INK, lw=0.8, ls="--")
    ax.text(2.4, 10, "H9 bar: p95 ≤ 10 s", fontsize=6.5, color=INK, ha="right", va="bottom")
    ax.set_ylim(0, 11)
    ax.set_xticks(range(3), pts, fontsize=7)
    ax.set_ylabel("time to yield (s)", fontsize=7.5)
    ax.set_title("(a) memory freed after reclaim", fontsize=8, loc="left")
    ax = axs[1]
    style(ax)
    for i, p in enumerate(pts):
        rid = next(r for r in rc["run_ids"] if p.lower() in r)
        s = json.loads((paths.RUNS / rid / "summary.json").read_text())
        v = [r["latency"] for r in s["requests"] if r.get("latency")]
        data["latency_s"][p] = v
        ax.plot([i] * len(v), v, "o", ms=5, color="#1baf7a", alpha=0.85)
    ax.axhline(ref, color=MUTED, lw=0.8, ls="--")
    ax.text(1.5, ref - 10, f"W4, D, no reclaim (24 GB): {ref:.1f} s", fontsize=6.5, color=MUTED, ha="center")
    ax.set_ylim(0, 180)
    ax.set_xticks(range(3), pts, fontsize=7)
    ax.set_ylabel("request latency (s)", fontsize=7.5)
    ax.set_title("(b) W4 requests with one reclaim", fontsize=8, loc="left")
    ax = axs[2]
    style(ax)
    labels = [f"{m['mode']}x{m['slots']}" for m in sh["modes"]]
    vals = [m["g_m"] for m in sh["modes"]]
    data["g_m"] = dict(zip(labels, vals))
    ax.bar(range(len(vals)), vals, width=0.5, color="#eb6834")
    for i, v in enumerate(vals):
        ax.text(i, v - 0.1, f"{v:.2f}", ha="center", fontsize=7, color="white")
    ax.axhline(1, color=INK, lw=0.8, ls="--")
    ax.set_ylim(0, 1.25)
    ax.set_xticks(range(len(vals)), labels, fontsize=7)
    ax.set_ylabel("throughput / M0", fontsize=7.5)
    ax.set_title("(c) W1 sharing gain g_m (H10: > 1)", fontsize=8, loc="left")
    fig.tight_layout()
    fig.savefig(out / "fig_wpd3_reclaim_sharing.png", dpi=300, bbox_inches="tight")
    (out / "fig_wpd3_reclaim_sharing.json").write_text(json.dumps(data, indent=1))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args()
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    makespan(a.out_dir)
    reclaim_sharing(a.out_dir)
    print(a.out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
