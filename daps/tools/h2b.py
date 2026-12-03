#!/usr/bin/env python3
"""H2b grids and pilot numbers (runbook 8.4). Cells are run by ``tools/testbed_run.py`` (open loop when a cell has
``arrival_rate``).

    python daps/tools/h2b.py pilot-grid --out pilot_grid.json
    python daps/tools/h2b.py pilot-numbers --runs <pilot run dirs...> --out pilot_numbers.json
    python daps/tools/h2b.py grid --pilot pilot_numbers.json --out-dir <dir>      # main + confirmatory grids

Pilot (dev prompts only, never a result): P0 one request at a time for W2 and W4 (sets the latency bound,
3 x the P0 median), and P1 at a saturating Poisson rate (sets P1's throughput on this pool: completed requests
over the time from the first arrival to the last completion). Main grid per workflow: load (a) one at a time
P0, P1, D (10 measured requests after 2 warm-up, secondary); load (b) Poisson at 0.7 x P1 throughput, P1 and D; load (c) at 1.0 x, P1 and D. 30 measured requests
per open-loop cell after 3 warm-up requests. Confirmatory: load (b), P1 and D, new trace seed, confirmatory prompts.
"""
from __future__ import annotations

import argparse
import json
import statistics
from pathlib import Path

WORKFLOWS = ("W2", "W4")
LINK = "home100m40ms"
CAP = 12
BOUND_FACTOR = 3.0
LOADS = {"b": 0.7, "c": 1.0}
REPS, WARMUP = 30, 3
REPS_A, WARMUP_A = 10, 2
# saturating pilot rates: about twice the whole-job throughput of four workers, from the extension's P0 latencies
# on RTX 4090 at 12 GB (W2 8.1 s, W4 31.7 s); only to measure P1's throughput, which then sets the real loads
PILOT_SAT = {"W2": 1.0, "W4": 0.25}


def cell(name, wf, pol, **kw) -> dict:
    return {"name": name, "workflow": wf, "policy": pol, "link_profile": LINK, "mem_cap_gb": CAP, **kw}


def pilot_grid() -> dict:
    cells = []
    for wf in WORKFLOWS:
        lw = wf.lower()
        cells.append(cell(f"pilot-{lw}-p0-a", wf, "P0", reps=10))
        cells.append(cell(f"pilot-{lw}-p1-sat", wf, "P1", reps=16, warmup=2, arrival_rate=PILOT_SAT[wf]))
    return {"schema": "daps.grid/v1", "purpose": "H2b pilot (dev prompts; sizing only)", "cells": cells}


def pilot_numbers(runs: list[Path]) -> dict:
    out: dict = {}
    for d in runs:
        s = json.loads((d / "summary.json").read_text())
        wf, pol = s["workflow"], s["policy"]
        meas = [r for r in s["requests"] if not r.get("warmup")]
        lat = [r["latency"] for r in meas if r["latency"] is not None]
        o = out.setdefault(wf, {})
        if pol == "P0" and s.get("closed_loop"):
            o["p0_median_s"] = statistics.median(lat)
            o["latency_bound_s"] = round(BOUND_FACTOR * o["p0_median_s"], 2)
            o["p0_run"] = s["run_id"]
        elif pol == "P1" and not s.get("closed_loop"):
            ends = [r["arrival_s"] + r["latency"] for r in meas if r["latency"] is not None]
            span = max(ends) - min(r["arrival_s"] for r in meas)
            o["p1_throughput_per_s"] = round(len(ends) / span, 5)
            o["p1_sat_run"] = s["run_id"]
    for wf, o in out.items():
        if "p1_throughput_per_s" in o:
            o["rates_per_s"] = {k: round(f * o["p1_throughput_per_s"], 5) for k, f in LOADS.items()}
    return {"schema": "daps.h2b_pilot/v1", "bound_factor": BOUND_FACTOR, "loads": LOADS, "workflows": out}


def grids(pilot: dict) -> tuple[dict, dict]:
    main, conf = [], []
    for wf in WORKFLOWS:
        p = pilot["workflows"][wf]
        lw, b = wf.lower(), p["latency_bound_s"]
        for pol in ("P0", "P1", "D"):   # load (a) is secondary: 10 measured requests (budget, addendum)
            main.append(cell(f"h2b-{lw}-{pol.lower()}-a", wf, pol, reps=REPS_A + WARMUP_A, warmup=WARMUP_A,
                             latency_bound_s=b))
        for ld, rate in p["rates_per_s"].items():
            for pol in ("P1", "D"):
                main.append(cell(f"h2b-{lw}-{pol.lower()}-{ld}", wf, pol, reps=REPS + WARMUP, warmup=WARMUP,
                                 latency_bound_s=b, arrival_rate=rate))
        for pol in ("P1", "D"):
            conf.append(cell(f"h2b-conf-{lw}-{pol.lower()}-b", wf, pol, reps=REPS + WARMUP, warmup=WARMUP,
                             latency_bound_s=b, arrival_rate=p["rates_per_s"]["b"], trace_seed=20261204))
    return ({"schema": "daps.grid/v1", "purpose": "H2b main grid", "cells": main},
            {"schema": "daps.grid/v1", "purpose": "H2b confirmatory block", "cells": conf})


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="c", required=True)
    a1 = sub.add_parser("pilot-grid")
    a1.add_argument("--out", type=Path, required=True)
    a2 = sub.add_parser("pilot-numbers")
    a2.add_argument("--runs", type=Path, nargs="+", required=True)
    a2.add_argument("--out", type=Path, required=True)
    a3 = sub.add_parser("grid")
    a3.add_argument("--pilot", type=Path, required=True)
    a3.add_argument("--out-dir", type=Path, required=True)
    a = ap.parse_args()
    if a.c == "pilot-grid":
        a.out.write_text(json.dumps(pilot_grid(), indent=1) + "\n")
    elif a.c == "pilot-numbers":
        a.out.write_text(json.dumps(pilot_numbers(a.runs), indent=1) + "\n")
    else:
        m, c = grids(json.loads(a.pilot.read_text()))
        a.out_dir.mkdir(parents=True, exist_ok=True)
        (a.out_dir / "grid_h2b_main.json").write_text(json.dumps(m, indent=1) + "\n")
        (a.out_dir / "grid_h2b_confirm.json").write_text(json.dumps(c, indent=1) + "\n")
        print(len(m["cells"]), "main cells,", len(c["cells"]), "confirmatory cells")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
