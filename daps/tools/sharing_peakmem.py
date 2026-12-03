#!/usr/bin/env python3
"""Fill ``peak_mem_gb`` of the modes (and M0) in ``experiments/analysis/sharing.json`` from each sharing run's
host-side GPU memory log (``gpu_mem_host.csv``, container memory sampled every 0.5 s; GB = 1e9 bytes).

    python daps/tools/sharing_peakmem.py
"""
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import paths  # noqa: E402
from daps.analysis import write  # noqa: E402


def peak(rid: str):
    f = paths.RUNS / rid / "gpu_mem_host.csv"
    if not f.exists():
        return None
    v = [int(r["used_mib"]) for r in csv.DictReader(f.open())]
    return round(max(v) * 1048576 / 1e9, 2) if v else None


d = json.loads((paths.ANALYSIS / "sharing.json").read_text())
for m in d["modes"]:
    m["peak_mem_gb"] = peak(m["run_id"])
m0 = d["run_ids"][0]
d["m0"] = {"run_id": m0, "peak_mem_gb": peak(m0)}
print(write("sharing.json", d))
print([(m["mode"], m["slots"], m["peak_mem_gb"]) for m in d["modes"]], d["m0"])
