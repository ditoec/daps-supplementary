#!/usr/bin/env python3
"""Figure: wpD0 link matrix between the Sparks (pre-freeze).

    python daps/tools/fig_links.py experiments/configs/links_measured.json --size 500MB --out docs/ops/figures/fig_links_goodput.png

One cell per Spark pair (upper triangle): median single-stream goodput at the given transfer size (mean of the
up and down medians, Gb/s, as the colour and first line) and median RTT (second line). Pairs marked
``blocked`` in the config (no research-port connectivity) are hatched. One sequential hue. Writes
``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, Normalize  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

RAMP = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95"]
INK, MUTED = "#1f1f1e", "#6b6a64"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("config", type=Path)
    ap.add_argument("--size", default="500MB")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    cfg = json.loads(a.config.read_text())
    nodes = sorted({n for k in cfg["pairs"] for n in k.split("|")}, key=lambda s: int(s.replace("spark", "")))
    vals = {}
    for k, v in cfg["pairs"].items():
        x, y = k.split("|")
        if v.get("blocked") or "goodput" not in v:
            vals[(x, y)] = {"blocked": True, "reason": v.get("reason") or v.get("blocked")}
            continue
        g = v["goodput"][a.size]
        gbps = (g["up_mbps"]["median"] + g["down_mbps"]["median"]) / 2 / 1000
        vals[(x, y)] = {"goodput_gbps": gbps, "up_gbps": g["up_mbps"]["median"] / 1000,
                        "down_gbps": g["down_mbps"]["median"] / 1000, "rtt_ms": v["rtt_ms"]["median"]}
    gmax = max(v["goodput_gbps"] for v in vals.values() if "goodput_gbps" in v)
    cmap, norm = LinearSegmentedColormap.from_list("blue", RAMP), Normalize(0, gmax)
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    n = len(nodes)
    fig, ax = plt.subplots(figsize=(5.2, 4.2))
    for i, x in enumerate(nodes):
        for j, y in enumerate(nodes):
            if j <= i:
                continue
            v = vals.get((x, y)) or vals.get((y, x))
            cx, cy = j, n - 1 - i
            if v is None:
                continue
            if v.get("blocked"):
                ax.add_patch(Rectangle((cx - 0.47, cy - 0.45), 0.94, 0.9, fc="white", ec=MUTED, hatch="///", lw=0.6))
                ax.text(cx, cy, "blocked", ha="center", va="center", fontsize=7, color=INK,
                        bbox={"fc": "white", "ec": "none", "pad": 1})
                continue
            f = norm(v["goodput_gbps"])
            ax.add_patch(Rectangle((cx - 0.47, cy - 0.45), 0.94, 0.9, fc=cmap(f), ec="white", lw=2))
            ax.text(cx, cy, (f"{v['goodput_gbps']:.0f}" if v['goodput_gbps'] >= 10 else f"{v['goodput_gbps']:.2f}") + f" Gb/s\n{v['rtt_ms']:.2f} ms", ha="center", va="center",
                    fontsize=7, color="white" if f > 0.55 else INK)
    labels = [s.replace("spark", "Spark-") for s in nodes]
    ax.set_xticks(range(n), labels, fontsize=8, rotation=30, ha="right")
    ax.set_yticks(range(n)[::-1], labels, fontsize=8)
    ax.set_xlim(0.5, n - 0.5)
    ax.set_ylim(0.5, n - 0.5)
    ax.tick_params(length=0)
    for sp in ax.spines.values():
        sp.set_visible(False)
    ax.set_title(f"Spark pairs: single-stream goodput ({a.size}) and RTT, medians (30 repetitions; cross-group 10)", fontsize=9, loc="left", color=INK)
    fig.text(0.01, -0.03, "Goodput: mean of the up and down medians. Spark-1/2 to Spark-3..6: SSH tunnel over the 1 Gb "
             "management LAN (only port 22 passes between the groups); others: 200 Gb fabrics. Blocked: no path.", fontsize=6.5, color=MUTED)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"config": str(a.config), "size": a.size,
                                                      "pairs": {"|".join(k): v for k, v in vals.items()}}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
