#!/usr/bin/env python3
"""Figure: per-instruction cost of sub-job escrow on Devnet (pre-freeze, evidence level testbed).

    python daps/tools/fig_settlement.py <escrow run dir> [<escrow run dir> ...] --out docs/ops/figures/fig_settlement_devnet.png

Reads each run's ``escrow.jsonl`` (one line per call: instruction, job, sub-job, {cu, fee, ms_confirmed, sig})
and draws two panels on one row, one measure each (no shared or dual axis):
(a) compute units per instruction (median, with min-max whisker), (b) time to confirmed per call (every call
as a dot, median as a tick). Instructions are in lifecycle order; the release path and the dispute path
(verdicts, escalation, slash, compensation) are two series. Also writes ``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ORDER = ["create_job", "accept_job", "commit_result", "draw_sample", "release",
         "submit_verdict", "escalate", "final_verdict", "slash", "compensate"]
DISPUTE = {"submit_verdict", "escalate", "final_verdict", "slash", "compensate"}
BLUE, ORANGE = "#2a78d6", "#eb6834"          # categorical slots 1 and 2 (dataviz reference palette)
INK, MUTED, GRID = "#1f1f1e", "#6b6a64", "#e4e3de"


def load(dirs):
    rows = defaultdict(list)
    for d in dirs:
        for line in (Path(d) / "escrow.jsonl").read_text().splitlines():
            ix, _job, _sj, m = json.loads(line)
            rows[ix].append(m)
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    rows = load(a.runs)
    ixs = [i for i in ORDER if i in rows]
    stats = {}
    for i in ixs:
        cu = [m["cu"] for m in rows[i] if m.get("cu") is not None]
        ms = [m["ms_confirmed"] for m in rows[i] if m.get("ms_confirmed") is not None]
        stats[i] = {"n": len(rows[i]), "cu_median": statistics.median(cu), "cu_min": min(cu), "cu_max": max(cu),
                    "fee_lamports": sorted({m.get("fee") for m in rows[i]}),
                    "confirm_ms_median": statistics.median(ms), "confirm_ms": ms,
                    "path": "dispute" if i in DISPUTE else "release"}

    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 9, "axes.edgecolor": MUTED,
                         "axes.labelcolor": INK, "xtick.color": MUTED, "ytick.color": INK})
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 3.4), sharey=True, gridspec_kw={"wspace": 0.08})
    y = list(range(len(ixs)))[::-1]
    for yi, i in zip(y, ixs):
        s = stats[i]
        c = ORANGE if s["path"] == "dispute" else BLUE
        ax1.barh(yi, s["cu_median"] / 1000, height=0.55, color=c, edgecolor="white", linewidth=1)
        ax1.plot([s["cu_min"] / 1000, s["cu_max"] / 1000], [yi, yi], color=INK, lw=1)
        ax1.text(s["cu_max"] / 1000 + 0.8, yi, f"{s['cu_median'] / 1000:.1f}k", va="center", fontsize=8, color=MUTED)
        xs = [v / 1000 for v in s["confirm_ms"]]
        jitter = [((k * 37) % 11 - 5) * 0.035 for k in range(len(xs))]
        ax2.scatter(xs, [yi + j for j in jitter], s=9, color=c, alpha=0.55, linewidths=0)
        ax2.plot([s["confirm_ms_median"] / 1000] * 2, [yi - 0.32, yi + 0.32], color=INK, lw=2)
    ax1.set_yticks(y, [f"{i} (n={stats[i]['n']})" for i in ixs])
    ax1.set_xlabel("compute units (thousands)")
    ax2.set_xlabel("time to confirmed (s)")
    ax1.set_title("(a) compute units per instruction", fontsize=9, loc="left", color=INK)
    ax2.set_title("(b) confirmation time per call", fontsize=9, loc="left", color=INK)
    for ax in (ax1, ax2):
        ax.grid(axis="x", color=GRID, lw=0.8)
        ax.set_axisbelow(True)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    ax1.set_xlim(0, max(s["cu_max"] for s in stats.values()) / 1000 * 1.25)
    from matplotlib.patches import Patch
    fig.legend(handles=[Patch(color=BLUE, label="release path"), Patch(color=ORANGE, label="dispute path")],
               loc="upper center", ncol=2, frameon=False, bbox_to_anchor=(0.55, 1.03), fontsize=8)
    fee = sorted({f for s in stats.values() for f in s["fee_lamports"]})
    fig.text(0.01, -0.07, f"Solana Devnet, DAPS escrow fork; every call paid a {', '.join(map(str, fee))}-lamport fee. "
             "Bars: median; whiskers: min-max; ticks: median.", fontsize=7, color=MUTED)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"runs": [Path(r).name for r in a.runs],
                                                      "instructions": {k: {kk: vv for kk, vv in v.items() if kk != "confirm_ms"}
                                                                       for k, v in stats.items()}}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
