#!/usr/bin/env python3
"""Figure: DAPS two-layer architecture (manuscript Figure 1).

    python daps/tools/fig_architecture.py --out daps/docs/ops/figures/fig_architecture.png

Off-chain layer: the requester submits a ComfyUI workflow; the coordinator partitions it into sub-jobs (the sampler is
never split) and places them on providers' idle GPUs; providers pass committed hand-offs (digest in the sender's Merkle
root, recomputed by the receiver); independent verifiers re-execute sampled sub-jobs from committed inputs; an owner can
reclaim a GPU, and the sub-job is re-placed. On-chain layer: every sub-job is its own escrow job (create, commit,
verdict, release or slash + compensate). Drawn, not measured: no data.
"""
from __future__ import annotations

import argparse
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch  # noqa: E402

INK, MUTED, LINE = "#1f1f1e", "#6b6a64", "#9a988f"
BLUE, BLUE_BG = "#256abf", "#e8f1fd"
GREEN, GREEN_BG = "#2e7d4f", "#e6f3ea"
AMBER, AMBER_BG = "#a5650a", "#fbf0dc"
GREY_BG = "#f3f2ee"


def box(ax, x, y, w, h, title, lines=(), fc=GREY_BG, ec=LINE, tc=INK, fs=7.4, lh=0.036):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.008,rounding_size=0.014", fc=fc, ec=ec, lw=1.0))
    ax.text(x + w / 2, y + h - 0.022, title, ha="center", va="top", fontsize=fs, weight="bold", color=tc)
    for i, ln in enumerate(lines):
        ax.text(x + w / 2, y + h - 0.064 - i * lh, ln, ha="center", va="top", fontsize=fs - 1.3, color=INK)


def arrow(ax, p, q, text=None, color=INK, style="-|>", ls="-", tx=0.0, ty=0.008, fs=6.0, rad=0.0, ha="center"):
    ax.add_patch(FancyArrowPatch(p, q, arrowstyle=style, mutation_scale=8, color=color, lw=0.9, linestyle=ls,
                                 connectionstyle=f"arc3,rad={rad}"))
    if text:
        ax.text((p[0] + q[0]) / 2 + tx, (p[1] + q[1]) / 2 + ty, text, ha=ha, va="bottom", fontsize=fs, color=color)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    fig, ax = plt.subplots(figsize=(8.2, 4.9))
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.axis("off")
    dash = (0, (3, 2))

    ax.add_patch(FancyBboxPatch((0.005, 0.31), 0.99, 0.68, boxstyle="round,pad=0,rounding_size=0.01", fc="white",
                                ec=LINE, lw=0.8, ls=dash))
    ax.text(0.015, 0.978, "Off-chain: partition, place, execute, verify", fontsize=7, color=MUTED, va="top")
    ax.add_patch(FancyBboxPatch((0.005, 0.01), 0.99, 0.27, boxstyle="round,pad=0,rounding_size=0.01", fc="white",
                                ec=LINE, lw=0.8, ls=dash))
    ax.text(0.015, 0.03, "On-chain:\nsettlement\n(Solana)", fontsize=7, color=MUTED, va="bottom")

    box(ax, 0.02, 0.72, 0.13, 0.17, "Requester", ["ComfyUI workflow,", "prompt, payment"])
    box(ax, 0.185, 0.58, 0.20, 0.31, "Coordinator", ["Partition: cut at hand-offs;", "the sampler is never split",
                                                    "Place: list scheduler over", "compute, model residency,", "links, verification,",
                                                    "settlement, reclaim risk"], fc=BLUE_BG, ec=BLUE, tc=BLUE)
    arrow(ax, (0.155, 0.805), (0.183, 0.805))

    px, w = [0.43, 0.615, 0.80], 0.16
    labels = [("Provider A", ["idle GPU", "sub-job 1:", "text encoders"]), ("Provider B", ["idle GPU", "sub-job 2:", "sampler"]),
              ("Provider C", ["idle GPU", "sub-job 3:", "VAE decode, upscale"])]
    for x, (t, ls_) in zip(px, labels):
        box(ax, x, 0.69, w, 0.18, t, ls_, fc=GREEN_BG, ec=GREEN, tc=GREEN)
    arrow(ax, (px[0] + w + 0.004, 0.78), (px[1] - 0.004, 0.78))
    arrow(ax, (px[1] + w + 0.004, 0.78), (px[2] - 0.004, 0.78))
    ax.text(0.705, 0.888, "committed hand-offs: digest in the sender's Merkle root, recomputed by the receiver",
            ha="center", va="bottom", fontsize=6.0, color=GREEN)
    arrow(ax, (0.389, 0.78), (0.426, 0.78), "place", color=BLUE, fs=5.8)
    arrow(ax, (px[2] + w + 0.004, 0.78), (0.993, 0.78))
    ax.text(0.985, 0.80, "image", ha="center", va="bottom", fontsize=5.8, color=INK)

    # verifiers (dashed: sampled sub-jobs), owner reclaim (amber, right of Provider C's verifier arrow)
    box(ax, 0.43, 0.37, 0.53, 0.16, "Independent verifiers", ["re-execute sampled sub-jobs from committed inputs:",
                                                            "exact check for deterministic nodes,",
                                                            "calibrated tolerance for learned nodes"],
        fc=AMBER_BG, ec=AMBER, tc=AMBER)
    for x in px:
        arrow(ax, (x + w / 2, 0.69), (x + w / 2, 0.53), color=AMBER, ls=dash)
    ax.text(px[0] + w / 2 - 0.008, 0.61, "sampled", fontsize=5.8, color=AMBER, ha="right", va="center")
    ax.text(px[2] + w / 2 - 0.01, 0.61, "owner returns:\nreclaim, re-place", fontsize=5.6, color=AMBER, ha="right",
            va="center")
    arrow(ax, (px[2] + w - 0.002, 0.555), (px[2] + w - 0.002, 0.688), color=AMBER)

    for i, x in enumerate(px):
        box(ax, x, 0.04, w, 0.17, f"Escrow job {i + 1}", ["create, commit, verdict;", "release, or slash", "and compensate"],
            fc=GREY_BG, ec=INK)
        arrow(ax, (x + w / 2, 0.37), (x + w / 2, 0.212), color=INK)
    ax.text(px[0] + w / 2 - 0.008, 0.34, "verdicts", fontsize=5.8, color=INK, ha="right", va="center")
    box(ax, 0.185, 0.04, 0.20, 0.17, "Stakes and bonds", ["provider bond per sub-job;", "requester compensated", "after upstream fraud"],
        fc=GREY_BG, ec=INK)
    arrow(ax, (0.335, 0.58), (0.335, 0.212), color=BLUE)
    ax.text(0.342, 0.42, "one escrow job\nper sub-job", fontsize=5.8, color=BLUE, ha="left", va="center")
    arrow(ax, (0.085, 0.72), (0.235, 0.212), color=INK, rad=0.12)
    ax.text(0.03, 0.47, "payment", fontsize=5.8, color=INK, ha="left", va="center")

    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
