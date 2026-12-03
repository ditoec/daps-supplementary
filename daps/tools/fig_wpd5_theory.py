#!/usr/bin/env python3
"""Figure (wpD5, analytical): every C5 closed form against its Monte Carlo estimate (D1-D3, D9-D11).

    python daps/tools/fig_wpd5_theory.py docs/ops/2026-12-01-wpD5/theory_checks.json --out docs/ops/figures/fig_wpd5_theory.png

One row per check with a Monte Carlo CI: the standardized difference z = (estimate - closed form) / SE, with
SE = CI half-width / 1.96 (relative errors blow up where a gain is near 0, so they are not plotted). Dashed lines at
z = ±1.96: the closed form lies inside the 95 % CI between them (filled dot). D3 (grid search, no CI) and D4 (ledger
identity, no number) are reported in the note. Writes ``<out>.json``.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, INK, MUTED, GRID = "#2a78d6", "#1f1f1e", "#6b6a64", "#e4e3de"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("checks", type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    R = json.loads(a.checks.read_text())
    rows = [r for r in R["rows"] if r["closed_form"] is not None and r["ci_lo"] is not None and r["ci_hi"] > r["ci_lo"]]
    other = [r for r in R["rows"] if r not in rows]
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 7.5})
    fig, ax = plt.subplots(figsize=(6.4, 0.28 * len(rows) + 1.0))
    out = []
    for i, r in enumerate(rows):
        cf = r["closed_form"]
        se = (r["ci_hi"] - r["ci_lo"]) / (2 * 1.96)
        z = (r["estimate"] - cf) / se
        y = len(rows) - 1 - i
        ax.plot([z], [y], "o", ms=5, mfc=BLUE if r["inside"] else "white", mec=BLUE, mew=1.2)
        out.append({"label": f"{r['result']} {r['check']}", "closed_form": cf, "estimate": r["estimate"],
                    "ci": [r["ci_lo"], r["ci_hi"]], "z": z, "inside": r["inside"]})
    ax.axvline(0, color=INK, lw=0.8)
    for v in (-1.96, 1.96):
        ax.axvline(v, color=MUTED, lw=0.8, ls="--")
    ax.set_xlim(min(-3, min(o["z"] for o in out) - 0.5), max(3, max(o["z"] for o in out) + 0.5))
    ax.set_yticks(range(len(rows)), [f"{r['result']}  {r['check']}" for r in rows][::-1])
    ax.set_xlabel("(Monte Carlo − closed form) / standard error")
    ax.grid(axis="x", color=GRID, lw=0.6)
    for sp in ("top", "right", "left"):
        ax.spines[sp].set_visible(False)
    ax.tick_params(length=0, colors=INK)
    ax.tick_params(axis="x", colors=MUTED)
    inside = sum(1 for r in R["rows"] if r["inside"])
    note = (f"n = {R['n_sim']:,} draws per check, seed {R['seed']}. Closed form inside the 95 % CI: {inside} of {len(R['rows'])} "
            f"checks (filled dots). " + "; ".join(f"{r['result']} {r['check']}: " + (f"closed {r['closed_form']:.4g} vs search {r['estimate']:.4g}, "
            if r['closed_form'] is not None else "") + ("holds" if r['inside'] else "fails") for r in other)
            + ". Attack parameters ILLUSTRATIVE (not measured); departure trace SYNTHETIC.")
    fig.text(0.01, -0.02, note, fontsize=6, color=MUTED, wrap=True)
    fig.tight_layout()
    a.out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(a.out, dpi=300, bbox_inches="tight")
    a.out.with_suffix(".json").write_text(json.dumps({"checks": str(a.checks), "rows": out,
                                                      "other": [{"result": r["result"], "check": r["check"], "inside": r["inside"]} for r in other]}, indent=1))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
