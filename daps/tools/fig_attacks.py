#!/usr/bin/env python3
"""Figure: wpD4 attack study at the frozen checks (H6).

    python daps/tools/fig_attacks.py experiments/analysis/attacks_nodes.json --out docs/ops/figures/fig_attacks_detection.png

Left: detection rate (sensitivity) per attack with its Wilson 95 % interval, one row per attack and workflow,
with the H6 bar (0.9) as a reference line; AD8 (tolerance-exploiting perturbation, reported separately) is
drawn in a muted colour. Right: honest false-rejection rate, split vs unsplit, with Wilson intervals. Writes
``<out>.json`` with the plotted numbers (taken unchanged from attacks_nodes.json).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, MUTED, INK, GRID = "#256abf", "#9a9890", "#1f1f1e", "#e4e2dc"
SHORT = {"AD1": "tiny VAE decoder", "AD2": "Lanczos for ESRGAN", "AD3": "hires pass at half steps",
         "AD4": "ControlNet skipped", "AD5": "refiner skipped", "AD6": "hand-off replay (rebound)",
         "AD7": "fabricated hand-off", "AD8": "perturbation inside tolerance", "AD9": "fp8 text encoder"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("analysis", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    d = json.loads(a.analysis.read_text())
    rows = sorted(d["rows"], key=lambda r: (r["attack"], r["workflow"]), reverse=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8})
    fig, (ax, bx) = plt.subplots(1, 2, figsize=(7.2, 3.4), gridspec_kw={"width_ratios": [2.4, 1]})
    for i, r in enumerate(rows):
        c = MUTED if r["attack"] == "AD8" else BLUE
        ax.plot([r["ci_lo"], r["ci_hi"]], [i, i], color=c, lw=2, solid_capstyle="butt")
        ax.plot(r["sensitivity"], i, "o", color=c, ms=5)
        ax.text(1.03, i, f"{r['detected']}/{r['n']}", va="center", fontsize=7, color=INK,
                transform=ax.get_yaxis_transform())
    ax.axvline(0.9, color=INK, lw=0.8, ls=(0, (3, 3)))
    ax.text(0.885, len(rows) - 0.45, "H6 bar 0.9", fontsize=7, color=INK, ha="right", va="bottom")
    ax.set_yticks(range(len(rows)), [f"{r['attack']} {SHORT.get(r['attack'], '')} ({r['workflow']})" for r in rows])
    ax.set_xlim(-0.02, 1.02)
    ax.set_ylim(-0.6, len(rows) - 0.1)
    ax.set_xlabel("detection rate (Wilson 95 % interval)")
    f = d["fpr"]
    kinds = [k for k in ("split", "unsplit") if f.get(f"{k}_n")]
    for j, k in enumerate(kinds):
        lo, hi = f[f"{k}_ci"]
        bx.plot([j, j], [lo, hi], color=BLUE, lw=2, solid_capstyle="butt")
        bx.plot(j, f[k], "o", color=BLUE, ms=5)
        bx.text(j, hi, f"{f[k]:.2f}\n(n={f[f'{k}_n']})\n", fontsize=7, color=INK, ha="center", va="bottom")
    bx.set_xticks(range(len(kinds)), kinds)
    bx.set_xlim(-0.5, len(kinds) - 0.3)
    top = max([f[f"{k}_ci"][1] for k in kinds] + [0.05])
    bx.set_ylim(-0.005, min(1.0, top * 1.45))
    bx.set_ylabel("honest false-rejection rate")
    for x in (ax, bx):
        x.grid(axis="x" if x is ax else "y", color=GRID, lw=0.6)
        x.set_axisbelow(True)
        for s in ("top", "right"):
            x.spines[s].set_visible(False)
        x.tick_params(length=0)
    ax.set_title("Attacks AD1–AD9 at the frozen checks", loc="left", fontsize=9, color=INK)
    bx.set_title("Honest controls", loc="left", fontsize=9, color=INK)
    fig.text(0.01, -0.04, f"Test split, 20 jobs per attack; provider Spark-1, verifier Spark-2 (same device class). "
             f"Freeze {d['freeze_sha256'][:8]}…; honest rates per sub-job.", fontsize=6.5, color=MUTED)
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"source": str(a.analysis), "rows": rows, "fpr": f}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
