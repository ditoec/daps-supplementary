#!/usr/bin/env python3
"""wpD5: the runbook-10 analysis JSONs (capacity.json D1.1, placement.json D2.1) for the simulator grid.

    python daps/tools/wpd5_analysis.py --runs experiments/configs/wpD5/runs_main.txt --bound 120

One output folder per pool and availability, ``experiments/analysis/wpD5/mixed<n>-<avail>/``, so the testbed's
analysis files (wpD3) are not overwritten. ``daps.analysis.capacity.build`` and ``placement.build`` run on one seed
at a time (13 runs, the same request trace: placement pairs ablations with D by request_trace_sha256) to bound
memory; rows and terms are concatenated and written once through ``daps.analysis.write`` (schema-checked). The
latency bound is not set by the freeze (chosen post-freeze; logged).
"""
from __future__ import annotations

import argparse
import hashlib
import re
import sys
from collections import defaultdict
from pathlib import Path

D = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(D), str(D.parent / "artifact" / "code")]
from daps.analysis import capacity, placement, write  # noqa: E402

NAME = re.compile(r"-wpD5-sim-mixed(\d+)-(none|trace)-.+-s(\d+)-\d\d$")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--bound", type=float, required=True)
    a = ap.parse_args()
    fz = hashlib.sha256((D / "experiments" / "configs" / "freeze_wpD.json").read_bytes()).hexdigest()
    groups = defaultdict(lambda: defaultdict(list))
    for rid in sorted(set(a.runs.read_text().split())):
        n, av, seed = NAME.search(rid).groups()
        groups[(int(n), av)][int(seed)].append(rid)
    for (n, av), by_seed in sorted(groups.items()):
        cap = plc = None
        for seed in sorted(by_seed):
            c = capacity.build(by_seed[seed], a.bound, fz)
            p = placement.build(by_seed[seed], fz)
            if cap is None:
                cap, plc = c, p
            else:
                cap["run_ids"] += c["run_ids"]
                cap["rows"] += c["rows"]
                plc["run_ids"] += p["run_ids"]
                plc["rows"] += p["rows"]
                plc["terms"] += p["terms"]
        for d in (cap, plc):
            d["note"] = ("SENSITIVITY ONLY: simulator not accepted under the frozen bars (simval.json, commit 36b27a8: "
                         "median 3.4 %, p90 35.4 % > 20 %, best policy 18/20)")
            if d is cap:
                d["latency_bound_note"] = "not set by the freeze; chosen post-freeze (logged)"
        out = D / "experiments" / "analysis" / "wpD5" / f"mixed{n}-{av}"
        print(write("capacity.json", cap, out_dir=out), write("placement.json", plc, out_dir=out),
              len(cap["run_ids"]), "runs")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
