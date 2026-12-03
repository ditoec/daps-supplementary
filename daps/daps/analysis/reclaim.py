"""reclaim.json (D2.2): time to yield, work lost and re-placement delay under owner reclaim; whether
finished sub-jobs were paid.

    python -m daps.analysis.reclaim --freeze <sha256> RUN_ID [RUN_ID ...]

Reads each run's ``events.jsonl`` (the coordinator's ESJ-format event log) and, if present,
``escrow.jsonl`` (one escrow call per line: [op, job_id, subjob, ...]). The reclaim point
(mid-sampler, mid-VAE, mid-upscale, or spark_run) is the run summary's ``reclaim_point``.
payments_correct_fraction: share of jobs in which every sub-job that finished was released.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict

from . import write
from .common import evidence, generated_by, load_run, median_ci, quantile


def _events(d):
    p = d / "events.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def build(run_ids: list[str], freeze_sha256: str | None, runs=None) -> dict:
    per_point = defaultdict(lambda: {"tty": [], "lost": [], "delay": [], "jobs": 0, "paid_ok": 0})
    mans = []
    for rid in run_ids:
        m, s, d = load_run(rid, runs)
        mans.append(m)
        acc = per_point[s.get("reclaim_point", "unlabelled")]
        ev = _events(d)
        for e in ev:
            if e["event"] == "reclaimed":
                acc["tty"].append(e["time_to_yield_s"])
                acc["lost"] += list(e.get("work_lost_s", {}).values())
            if e["event"] == "subjob_dispatched" and "replacement_delay_s" in e:
                acc["delay"].append(e["replacement_delay_s"])
        done = defaultdict(set)
        for e in ev:
            if e["event"] == "subjob_done":
                done[e["job_id"]].add(e["subjob"])
        released = defaultdict(set)
        esc = d / "escrow.jsonl"
        if esc.exists():
            for line in esc.read_text().splitlines():
                c = json.loads(line)
                if c[0] == "release":
                    released[c[1]].add(c[2])
            for job, subs in done.items():
                acc["jobs"] += 1
                acc["paid_ok"] += subs <= released[job]
    rows = []
    for point, a in sorted(per_point.items()):
        rows.append({"point": point, "time_to_yield_s_median": median_ci(a["tty"])[0],
                     "time_to_yield_s_p95": quantile(a["tty"], 0.95), "work_lost_s_median": median_ci(a["lost"])[0],
                     "replacement_delay_s_median": median_ci(a["delay"])[0],
                     "payments_correct_fraction": (a["paid_ok"] / a["jobs"]) if a["jobs"] else None,
                     "n": len(a["tty"])})
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/reclaim.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--freeze", required=True)
    a = ap.parse_args(argv)
    print(write("reclaim.json", build(a.run_ids, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
