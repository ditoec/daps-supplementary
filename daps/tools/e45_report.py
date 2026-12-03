#!/usr/bin/env python3
"""Gaps E4/E5 (exploratory, after the freeze, dev split): results files and figures.

    # E4: figure of the plain-KSampler cross-generation variation
    python daps/tools/e45_report.py e4 --in docs/ops/2026-12-01-e4-ksampler/hv_sampler_xgen.json \
        --out docs/ops/2026-12-01-gaps/fig_e4_ksampler_xgen.png

    # E5: mixed-pool testbed vs simulator (same pairing and error as daps.analysis.simval), events summary, figure
    python daps/tools/e45_report.py e5 --pair e5-w2-p0:<testbed run>:<sim run>[:N] [...] \
        --freeze experiments/configs/freeze_wpD.json --out-dir docs/ops/2026-12-01-gaps

E5 writes ``e5_results.json``: the simval-style comparison (``daps.analysis.simval.build``; the frozen acceptance
bars are applied for reference only, since this is not the pre-registered validation), plus per cell the testbed's
requests done, sub-job counts, providers used, and the coordinator-relayed hand-offs (count, bytes, seconds) from
``events.jsonl``. Nothing here is written to ``experiments/analysis`` (runbook §10 families only).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "artifact" / "code")]

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from daps import paths  # noqa: E402
from daps.analysis import simval  # noqa: E402
from daps.analysis.common import generated_by  # noqa: E402

INK, MUTED = "#1f1f1e", "#6b6a64"
PAIR_COLORS = {"rtx3090": "#9ec5f4", "rtx4090": "#3987e5", "rtx5090": "#3987e5", "spark1": "#184f95", "spark4": "#184f95"}
POL_COLORS = {"P0": "#9ec5f4", "D": "#184f95", "D-ver": "#3987e5"}
NAMES = {"rtx3090": "RTX 3090", "rtx4090": "RTX 4090", "rtx5090": "RTX 5090", "spark1": "GB10 (Spark-1)",
         "spark4": "GB10 (Spark-4)"}


def e4(inp: Path, out: Path) -> dict:
    d = json.loads(inp.read_text())
    rows = d["rows"]
    wfs = sorted({r["workflow"] for r in rows})
    others = sorted({r["device_b"] for r in rows})
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    fig, ax = plt.subplots(figsize=(5.6, 3.2))
    w = 0.8 / max(1, len(others))
    plotted = []
    for j, dev in enumerate(others):
        xs, med, lo, hi = [], [], [], []
        for i, wf in enumerate(wfs):
            r = next((x for x in rows if x["workflow"] == wf and x["device_b"] == dev), None)
            if r is None or r["rel_l2_median"] is None:
                continue
            xs.append(i - 0.4 + w * (j + 0.5))
            med.append(r["rel_l2_median"])
            hi.append((r.get("rel_l2_max") or r["rel_l2_median"]) - r["rel_l2_median"])
            lo.append(0)
            plotted.append({"workflow": wf, "device_b": dev, "rel_l2_median": r["rel_l2_median"],
                            "rel_l2_max": r.get("rel_l2_max"), "n": r["n"], "bitwise": r["bitwise_equal_fraction"]})
        ax.bar(xs, med, width=w * 0.9, color=PAIR_COLORS.get(dev, MUTED), label=f"{NAMES.get(rows[0]['device_a'], rows[0]['device_a'])} vs {NAMES.get(dev, dev)}",
               yerr=[lo, hi], error_kw={"elinewidth": 0.8, "capsize": 2, "ecolor": INK})
    ax.set_yscale("log")
    ax.set_xticks(range(len(wfs)), [f"{w} plain KSampler" for w in wfs], fontsize=8)
    ax.set_ylabel("relative L2 of the output latent", fontsize=8)
    ax.tick_params(labelsize=8)
    for sp in ("top", "right"):
        ax.spines[sp].set_visible(False)
    ax.legend(fontsize=7, frameon=False)
    ax.set_title("Plain KSampler across GPU generations (dev split, exploratory): median, bar to max",
                 fontsize=8.5, loc="left", color=INK)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=300, bbox_inches="tight")
    out.with_suffix(".json").write_text(json.dumps({"source": inp.name, "bars": plotted}, indent=1))
    return {"figure": str(out), "bars": len(plotted)}


def _events(run: Path) -> dict:
    ev = [json.loads(x) for x in (run / "events.jsonl").read_text().splitlines() if x.strip()] \
        if (run / "events.jsonl").exists() else []
    rel = [e for e in ev if e.get("event") == "handoff_resent" and e.get("relay")]
    prov = sorted({e["provider"] for e in ev if e.get("event") == "subjob_dispatched"})
    return {"providers_used": prov, "relayed_handoffs": len(rel), "relayed_bytes": sum(e.get("bytes", 0) for e in rel),
            "relay_s_median": statistics.median([e["relay_s"] for e in rel]) if rel else None,
            "subjobs_failed": sum(1 for e in ev if e.get("event") in ("subjob_failed", "handoff_rejected"))}


def e5(pairs: list[str], freeze: Path | None, out_dir: Path, runs: Path | None = None) -> dict:
    runs = runs or paths.RUNS
    triples, cells = [], {}
    for p in pairs:
        cell, tb, sim, *n = p.split(":")
        triples.append((tb, sim, n[0] if n else None))
        cells[tb] = cell
    out = simval.build(triples, runs=runs, freeze=freeze)
    out.update({"schema": "daps.e5_mixed_pool/v1", "gap": "E5", "exploratory": True, "split": "dev",
                "generated_by_report": generated_by("daps/tools/e45_report.py"),
                "note": "Mixed pool: Sparks 1-2 (GB10) + RTX 4090/3090/5090 on Runpod through the HTTPS proxy (token). "
                        "Not the pre-registered simulator validation; the frozen bars are applied for reference only."})
    for r in out["configs"]:
        r["cell"] = cells[r["testbed_run"]]
        s = json.loads((runs / r["testbed_run"] / "summary.json").read_text())
        rq = s.get("requests", [])
        r["testbed_done"] = sum(1 for x in rq if x.get("status") == "done")
        r["testbed_n"] = len(rq)
        r["K"] = sorted({x.get("K") for x in rq if x.get("K") is not None})
        r.update(_events(runs / r["testbed_run"]))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "e5_results.json").write_text(json.dumps(out, indent=1, default=float) + "\n")
    # figure: per workflow, testbed median with IQR (filled) and simulator median (open) per policy
    wfs = sorted({r["workflow"] for r in out["configs"]})
    plt.rcParams.update({"font.family": "DejaVu Sans"})
    fig, axes = plt.subplots(1, len(wfs), figsize=(2.9 * len(wfs), 3.0), squeeze=False)
    for ax, wf in zip(axes[0], wfs):
        rs = [r for r in out["configs"] if r["workflow"] == wf]
        rs.sort(key=lambda r: ["P0", "D", "D-ver"].index(r["policy"]) if r["policy"] in ("P0", "D", "D-ver") else 9)
        for i, r in enumerate(rs):
            tv = r["testbed_latencies_s"]
            if tv:
                q = statistics.quantiles(tv, n=4, method="inclusive") if len(tv) > 1 else [tv[0]] * 3
                ax.errorbar(i - 0.08, r["testbed_median_s"], yerr=[[r["testbed_median_s"] - q[0]], [q[2] - r["testbed_median_s"]]],
                            fmt="o", color=POL_COLORS.get(r["policy"], INK), ms=6, capsize=3, lw=1)
            if r["sim_median_s"] is not None:
                ax.plot(i + 0.08, r["sim_median_s"], marker="o", mfc="white", mec=INK, ms=6, ls="none")
            if r.get("error") is not None:
                ax.text(i, (r["testbed_median_s"] or 0) * 1.12,
                        f"{100 * r['error']:.0f}%", ha="center", fontsize=6.5, color=MUTED)
        ax.set_xticks(range(len(rs)), [r["policy"] for r in rs], fontsize=8)
        ax.set_title(wf, fontsize=9, loc="left", color=INK)
        ax.set_ylabel("latency per request (s)" if wf == wfs[0] else "", fontsize=8)
        ax.tick_params(labelsize=8)
        ax.set_ylim(bottom=0)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    fig.text(0.01, -0.06, "Filled: testbed median and IQR (Sparks 1-2 + RTX 4090/3090/5090 over the internet, 10 requests). "
             "Open: simulator median. Label: simulator error. Dev split, exploratory.", fontsize=6.5, color=MUTED)
    f = out_dir / "fig_e5_mixed_pool.png"
    fig.savefig(f, dpi=300, bbox_inches="tight")
    f.with_suffix(".json").write_text(json.dumps({"source": "e5_results.json", "configs": [
        {k: r.get(k) for k in ("cell", "workflow", "policy", "testbed_median_s", "sim_median_s", "error")}
        for r in out["configs"]]}, indent=1, default=float))
    return {"results": str(out_dir / "e5_results.json"), "figure": str(f), "median_error": out["median_error"],
            "p90_error": out["p90_error"], "best_policy_agreement": out["best_policy_agreement"]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a4 = sub.add_parser("e4")
    a4.add_argument("--in", dest="inp", type=Path, required=True)
    a4.add_argument("--out", type=Path, required=True)
    a5 = sub.add_parser("e5")
    a5.add_argument("--pair", action="append", required=True, help="CELL:TESTBED_RUN:SIM_RUN[:N]")
    a5.add_argument("--freeze", type=Path, default=None)
    a5.add_argument("--runs", type=Path, default=None)
    a5.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "e4":
        print(json.dumps(e4(a.inp, a.out)))
    else:
        print(json.dumps(e5(a.pair, a.freeze, a.out_dir, a.runs)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
