#!/usr/bin/env python3
"""Figure: L1-S honest variation of W1 under GPU sharing, against the exclusive run M0 (pre-freeze).

    python daps/tools/fig_l1s.py <l1s report dir> --out docs/ops/figures/fig_l1s_w1_sharing.png

Inputs (from ``tools/l1s_compare.py`` and ``tools/l1s_metrics.py``): ``l1s_compare_vs_m0.json`` (bitwise
counts per mode) and ``<mode>_vs_m0.metrics.jsonl`` (per-job image PSNR and final-latent relative L2).
Two panels, one measure each: (a) image PSNR per job, (b) final-latent relative L2 per job (log scale).
Modes that are bitwise equal to M0 on every job (PSNR infinite) are named in the caption line, not plotted.
Writes ``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import matplotlib.ticker  # noqa: E402

COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]   # categorical slots 1-4, fixed order
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"
LABEL = {"m3x2": "M3, 2 co-tenants", "m3x4": "M3, 4 co-tenants", "m1x2": "M1, 2 slices", "m1x3": "M1, 3 slices"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    cmp_ = json.loads((a.dir / "l1s_compare_vs_m0.json").read_text())
    exact = [m for m, v in cmp_.items() if v["n"] and v["image_equal"] == v["n"] and v["trajectory_equal"] == v["n"]]
    modes = sorted(p.name.split("_vs_m0")[0] for p in a.dir.glob("*_vs_m0.metrics.jsonl"))
    data = {m: [json.loads(x) for x in (a.dir / f"{m}_vs_m0.metrics.jsonl").read_text().splitlines()] for m in modes}

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": MUTED,
                         "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": INK})
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.6), sharey=True, gridspec_kw={"wspace": 0.08})
    out = {"modes": {}, "bitwise_equal_modes": {m: cmp_[m]["n"] for m in exact}}
    y = list(range(len(modes)))[::-1]
    for k, (yi, m) in enumerate(zip(y, modes)):
        c = COLORS[k]
        ps = [r["psnr_db"] for r in data[m]]
        rl = [100 * r["x_last_rel_l2"] for r in data[m]]
        jit = [((i * 37) % 11 - 5) * 0.04 for i in range(len(ps))]
        ax1.scatter(ps, [yi + j for j in jit], s=12, color=c, alpha=0.6, linewidths=0)
        ax2.scatter(rl, [yi + j for j in jit], s=12, color=c, alpha=0.6, linewidths=0)
        for ax, v in ((ax1, ps), (ax2, rl)):
            md = statistics.median(v)
            ax.plot([md, md], [yi - 0.32, yi + 0.32], color=INK, lw=2)
        ax1.text(statistics.median(ps), yi + 0.38, f"{statistics.median(ps):.1f} dB", ha="center", fontsize=7.5, color=MUTED)
        ax2.text(statistics.median(rl), yi + 0.38, f"{statistics.median(rl):.1f} %", ha="center", fontsize=7.5, color=MUTED)
        out["modes"][m] = {"n": len(ps), "bitwise_equal": cmp_.get(m, {}).get("image_equal"),
                           "psnr_db": {"min": min(ps), "median": statistics.median(ps), "max": max(ps)},
                           "x_last_rel_l2_pct": {"min": min(rl), "median": statistics.median(rl), "max": max(rl)}}
    ax1.set_yticks(y, [f"{LABEL.get(m, m)} (n={len(data[m])})" for m in modes])
    ax1.set_ylim(min(y) - 0.6, max(y) + 0.75)
    ax2.set_xscale("log")
    ax2.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    ax1.set_xlabel("image PSNR against M0 (dB)")
    ax2.set_xlabel("final latent, relative L2 against M0 (%)")
    ax1.set_title("(a) decoded image", fontsize=9, loc="left", color=INK)
    ax2.set_title("(b) sampler output", fontsize=9, loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.grid(axis="x", color=GRID, lw=0.8, which="both")
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    note = "W1 (SDXL), 50 calibration prompts, one DGX Spark; dots: jobs, ticks: medians."
    if exact:
        note += " Bitwise equal to M0 on every job and every trajectory step: " + ", ".join(
            f"{LABEL.get(m, m)} ({cmp_[m]['n']}/{cmp_[m]['n']})" for m in exact) + "."
    fig.text(0.01, -0.1, note, fontsize=7, color=MUTED)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps(out, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
