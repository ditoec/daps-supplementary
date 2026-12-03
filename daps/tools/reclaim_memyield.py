#!/usr/bin/env python3
"""Time to yield from the host-side GPU memory log (H9), added to ``experiments/analysis/reclaim.json``.

    python daps/tools/reclaim_memyield.py --worker-run 20261201-wpD3-serve-c32-spark4-01 RECLAIM_RUN [...]

The coordinator's ``time_to_yield_s`` is how long its ``/interrupt`` + ``/free`` calls took to return
(ComfyUI acts on both asynchronously), so it is not when the memory was free. Here, per ``reclaimed`` event of
the given runs, the reclaimed worker's container memory (``gpu_mem_host.csv`` of its serve run, sampled every
0.5 s on the host) is read: memory just before the event, the minimum in the 60 s after it, and the time from
the event until memory first falls within 1 GiB of that minimum (resolution 0.5 s; the coordinator ran on the
same host, so the clocks agree). Writes the rows and per-point median / p95 / max under ``memory_yield``.
"""
from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import paths  # noqa: E402
from daps.analysis import write  # noqa: E402


def ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+")
    ap.add_argument("--worker-run", required=True)
    ap.add_argument("--window-s", type=float, default=60.0)
    ap.add_argument("--margin-mib", type=float, default=1024.0)
    a = ap.parse_args()
    mem = [(ts(r["utc"]), int(r["used_mib"])) for r in
           csv.DictReader((paths.RUNS / a.worker_run / "gpu_mem_host.csv").open())]
    rows, per = [], defaultdict(list)
    for rid in a.runs:
        d = paths.RUNS / rid
        point = json.loads((d / "summary.json").read_text()).get("reclaim_point")
        for line in (d / "events.jsonl").read_text().splitlines():
            e = json.loads(line)
            if e.get("event") != "reclaimed":
                continue
            t = ts(e["t"])
            pre = [m for u, m in mem if t - 1.0 <= u <= t]
            win = [(u, m) for u, m in mem if t < u <= t + a.window_s]
            if not win:
                continue
            mn = min(m for _, m in win)
            y = next((u - t for u, m in win if m <= mn + a.margin_mib), None)
            rows.append({"run_id": rid, "point": point, "provider": e.get("provider"), "t": e["t"],
                         "mem_before_mib": max(pre) if pre else None, "mem_min_after_mib": mn, "yield_s": y,
                         "api_time_to_yield_s": e.get("time_to_yield_s")})
            if y is not None:
                per[point].append(y)

    def p95(v):
        v = sorted(v)
        return v[min(len(v) - 1, int(round(0.95 * (len(v) - 1))))]
    summary = [{"point": p, "n": len(v), "yield_s_median": statistics.median(v), "yield_s_p95": p95(v),
                "yield_s_max": max(v)} for p, v in sorted(per.items())]
    allv = [x for v in per.values() for x in v]
    f = paths.ANALYSIS / "reclaim.json"
    d = json.loads(f.read_text())
    d["memory_yield"] = {"worker_run": a.worker_run, "method": __doc__.split("\n\n", 2)[2].strip(),
                         "rows": rows, "per_point": summary,
                         "all": {"n": len(allv), "p95": p95(allv) if allv else None, "max": max(allv) if allv else None}}
    print(write("reclaim.json", d))
    print(json.dumps(d["memory_yield"]["per_point"], indent=1), d["memory_yield"]["all"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
