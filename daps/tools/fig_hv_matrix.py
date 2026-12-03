#!/usr/bin/env python3
"""Figure: unit-to-unit and cross-generation honest variation of non-sampler nodes (pre-freeze).

    python daps/tools/fig_hv_matrix.py --spark W1=<hv-w1 unit_digest_compare_vs_spark4.json> [--spark W3=...] \
        [--pair W1=<w1-spark4-vs-rtx4090.pair.json> ...] --out docs/ops/figures/fig_hv_matrix.png

Rows: workflow and node type; columns: devices. A cell gives the share of that node's outputs that are
bitwise equal to the reference device's output for the same committed inputs (the reference column says
"ref"), with ``k/n`` in the cell; where not all are equal, the median PSNR (images) or relative L2 (tensors)
is printed under it. One sequential hue (light = few equal, dark = all equal). Empty cell: not measured.
Sources: ``tools/hv_hash_compare.py`` digest comparisons for Sparks (``--spark``) and ``tools/hv_pair.py``
outputs from the RunPod pods (``--pair``, labels from the file). Writes ``<out>.json`` with the cell values.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

RAMP = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95"]   # blue ramp, steps 100..600
INK, MUTED = "#1f1f1e", "#6b6a64"
SAMPLERS = {"KSampler", "KSamplerAdvanced", "SamplerCustom", "SamplerCustomAdvanced"}
COLS = ["spark1", "spark2", "spark3", "spark4", "spark5", "spark6", "rtx4090", "rtx3090", "rtx5090"]
NICE = {**{f"spark{i}": f"Spark-{i}" for i in range(1, 7)}, "rtx4090": "RTX 4090", "rtx3090": "RTX 3090", "rtx5090": "RTX 5090"}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spark", action="append", default=[], help="WORKFLOW=unit_digest_compare json")
    ap.add_argument("--pair", action="append", default=[], help="WORKFLOW=hv_pair json")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--note", default="", help="extra caption text (e.g. which reference each block uses)")
    a = ap.parse_args()
    cells, refs = {}, {}
    for spec in a.spark:
        wf, p = spec.split("=", 1)
        d = json.loads(Path(p).read_text())
        refs.setdefault(wf, set()).add(d["reference"])
        for dev, nodes in d["pairs"].items():
            for nt, v in nodes.items():
                if nt in SAMPLERS:
                    continue
                cells[(wf, nt, dev)] = {"equal": v["equal"], "n": v["n"], "ref": d["reference"]}
    for spec in a.pair:
        wf, p = spec.split("=", 1)
        d = json.loads(Path(p).read_text())
        for r in d["rows"]:
            if r["node_type"] in SAMPLERS or not r["n"]:
                continue
            refs.setdefault(wf, set()).add(r["device_a"])
            psnr, rl2 = r.get("psnr") or {}, r.get("rel_l2") or {}
            cells[(wf, r["node_type"], r["device_b"])] = {
                "equal": round(r["bitwise_equal_fraction"] * r["n"]), "n": r["n"], "ref": r["device_a"],
                "psnr_median": psnr.get("median"), "rel_l2_median": rl2.get("median")}
    rows = sorted({(wf, nt) for wf, nt, _ in cells})
    cols = [c for c in COLS if any(k[2] == c for k in cells) or any(c in r for r in refs.values())]
    cmap = LinearSegmentedColormap.from_list("blue", RAMP)
    fig, ax = plt.subplots(figsize=(1.0 + 0.78 * len(cols), 0.9 + 0.42 * len(rows)))
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    for i, (wf, nt) in enumerate(rows):
        for j, dev in enumerate(cols):
            c = cells.get((wf, nt, dev))
            x, y = j, len(rows) - 1 - i
            if dev in refs.get(wf, ()) and c is None:
                ax.add_patch(Rectangle((x - 0.47, y - 0.45), 0.94, 0.9, fc="white", ec=MUTED, lw=0.8, ls="--"))
                ax.text(x, y, "ref", ha="center", va="center", fontsize=7.5, color=MUTED)
                continue
            if c is None:
                continue
            f = c["equal"] / c["n"]
            ax.add_patch(Rectangle((x - 0.47, y - 0.45), 0.94, 0.9, fc=cmap(f), ec="white", lw=2))
            txt_c = "white" if f > 0.55 else INK
            sub = ""
            if c["equal"] < c["n"]:
                if c.get("psnr_median") is not None:
                    sub = f"\n{c['psnr_median']:.0f} dB"
                elif c.get("rel_l2_median") is not None:
                    sub = f"\nL2 {100 * c['rel_l2_median']:.2g}%"
            ax.text(x, y, f"{c['equal']}/{c['n']}{sub}", ha="center", va="center", fontsize=6.5, color=txt_c)
    ax.set_xlim(-0.6, len(cols) - 0.4)
    ax.set_ylim(-0.6, len(rows) - 0.4)
    ax.set_xticks(range(len(cols)), [NICE.get(c, c) for c in cols], fontsize=7.5, rotation=30, ha="right")
    ax.set_yticks(range(len(rows))[::-1], [f"{wf} · {nt}" for wf, nt in rows], fontsize=7.5)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_title("Non-sampler outputs bitwise equal to the reference device", fontsize=9, loc="left", color=INK)
    fig.text(0.01, -0.02, "Cells: equal/n on the same committed inputs (sampler outputs replayed, not re-sampled); "
             "under the count, median PSNR or relative L2 where not all are equal." + (" " + a.note if a.note else ""),
             fontsize=6.5, color=MUTED, wrap=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps(
        {"references": {k: sorted(v) for k, v in refs.items()},
         "cells": [{"workflow": wf, "node_type": nt, "device": dev, **v} for (wf, nt, dev), v in sorted(cells.items())]},
        indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
