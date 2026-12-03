#!/usr/bin/env python3
"""Figure: whole-workflow cost per device from the per-node profiles (pre-freeze).

    python daps/tools/fig_profiles.py --run spark=<prof run dir> ... --run rtx4090=<prof run dir> ... \
        --out docs/ops/figures/fig_profiles_devices.png

Each ``--run`` is LABEL=a ``daps.profile`` run folder (one workflow on one device and cap). For each run, the
sum over its placement units of the warm median execution time and of the energy per execution
(nvidia-smi power, 100 ms) is one bar. Two panels, one measure each: (a) time, (b) energy; workflows as
groups, devices in a fixed colour order. A device without a run for a workflow gets no bar (named in the
caption line). Writes ``<out>.json`` with the plotted numbers and the source run IDs.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Patch  # noqa: E402

COLORS = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]   # categorical slots 1-4, fixed order
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"
NICE = {"spark": "DGX Spark (GB10)", "rtx3090": "RTX 3090", "rtx4090": "RTX 4090", "rtx5090": "RTX 5090"}


def totals(run: Path) -> dict:
    p = json.loads((run / "profiles.json").read_text())
    dev = p["device"]
    wf = next(iter(p["nodes"])).split("/")[0]
    rows = [v[dev] for v in p["nodes"].values() if "cold_s" in v[dev]]
    return {"workflow": wf, "device": dev, "run_id": p["run_id"], "mem_cap_gb": p.get("mem_cap_gb"),
            "units": len(rows), "warm_s": sum(r["exec_s"] for r in rows),
            "energy_j": sum(r["energy_j"] for r in rows if r.get("energy_j") is not None)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", action="append", required=True, help="LABEL=profile run folder")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    data = {}
    for spec in a.run:
        label, path = spec.split("=", 1)
        t = totals(Path(path))
        data[(label, t["workflow"])] = t
    labels = [k for k in NICE if any(l == k for l, _ in data)] + sorted({l for l, _ in data} - set(NICE))
    wfs = sorted({w for _, w in data})
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": MUTED,
                         "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": INK})
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 3.6), sharey=True, gridspec_kw={"wspace": 0.08})
    h = 0.8 / len(labels)
    missing = []
    for gi, w in enumerate(wfs):
        y0 = len(wfs) - 1 - gi
        for li, lab in enumerate(labels):
            t = data.get((lab, w))
            y = y0 + 0.4 - h * (li + 0.5)
            if t is None:
                missing.append(f"{NICE.get(lab, lab)} {w}")
                continue
            for ax, v, fmt in ((ax1, t["warm_s"], "{:.1f}"), (ax2, t["energy_j"] / 1000, "{:.1f}")):
                ax.barh(y, v, height=h * 0.9, color=COLORS[li % 4], edgecolor="white", linewidth=0.8)
                ax.text(v, y, " " + fmt.format(v), va="center", fontsize=6.5, color=MUTED)
    ax1.set_yticks(range(len(wfs))[::-1], wfs)
    ax1.set_xlabel("sum of warm node times (s)")
    ax2.set_xlabel("energy per execution (kJ)")
    ax1.set_title("(a) time", fontsize=9, loc="left", color=INK)
    ax2.set_title("(b) energy", fontsize=9, loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        ax.margins(x=0.12)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    fig.legend(handles=[Patch(color=COLORS[i % 4], label=NICE.get(l, l)) for i, l in enumerate(labels)],
               loc="upper center", ncol=len(labels), frameon=False, bbox_to_anchor=(0.55, 1.05), fontsize=8)
    note = "Per-node profiles (daps.profile), whole workflow on one device; nvidia-smi power.draw every 100 ms, as each platform reports it (GB10 and GeForce boards do not measure the same rail)."
    if missing:
        note += " Not measured: " + ", ".join(missing) + "."
    fig.text(0.01, -0.08, note, fontsize=6.5, color=MUTED, wrap=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps([{"label": l, **t} for (l, _), t in sorted(data.items())], indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
