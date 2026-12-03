#!/usr/bin/env python3
"""attacks_nodes.json with a separate confirmatory block (wpD4, H6).

    python tools/attacks_nodes_assemble.py --freeze <sha256> --main RUN_ID ... [--confirm RUN_ID ...]

The main block is exactly ``daps.analysis.attacks_nodes.build`` over the test-split verify runs (the same as
``python -m daps.analysis.attacks_nodes``). The confirmatory block is the same function over the
confirmatory-split verify runs, stored under ``confirmatory`` (``freeze_wpD.json`` -> ``confirmatory``). Also adds,
per block, the H6 decision as pre-registered (sensitivity >= 0.9 for AD1-AD7 and AD9, the Wilson lower bound
reported; honest false rejection split <= unsplit + 0.02; AD8 apart) and the honest false-rejection rate per job
(a job is falsely rejected if any of its honest sub-jobs fails), next to attacks_nodes' per-sub-job rate.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from daps.analysis import attacks_nodes  # noqa: E402
from daps.analysis.common import load_run, rate_ci  # noqa: E402
from daps.analysis.schema import write  # noqa: E402

H6_ATTACKS = ("AD1", "AD2", "AD3", "AD4", "AD5", "AD6", "AD7", "AD9")


def _per_job(run_ids):
    out = {"split": {}, "unsplit": {}}
    for rid in run_ids:
        m, s, d = load_run(rid)
        lab = {(x["job_id"], x["subjob"]) for x in map(json.loads, filter(str.strip, (d / "labels.jsonl").read_text().splitlines()))} \
            if (d / "labels.jsonl").exists() else set()
        kind = "split" if s.get("split", True) else "unsplit"
        for x in filter(str.strip, (d / "verdicts.jsonl").read_text().splitlines()):
            v = json.loads(x)
            if (v["job_id"], v["subjob"]) in lab:
                continue
            key = (s.get("workflow_id", m.get("workflow_id")), v["job_id"])
            out[kind][key] = out[kind].get(key, False) or v["verdict"] == "fail"
    res = {}
    for kind, jobs in out.items():
        k, n = sum(jobs.values()), len(jobs)
        r, lo, hi = rate_ci(k, n)
        res[kind] = {"jobs": n, "falsely_rejected": k, "rate": r, "ci": [lo, hi]}
    return res


def _h6(b: dict) -> dict:
    rows = {r["attack"]: r for r in b["rows"]}
    sens = {a: {"sensitivity": rows[a]["sensitivity"], "wilson_lo": rows[a]["ci_lo"], "n": rows[a]["n"],
                "meets_0.9": rows[a]["sensitivity"] >= 0.9, "lower_bound_meets_0.9": rows[a]["ci_lo"] >= 0.9}
            for a in H6_ATTACKS if a in rows}
    f = b["fpr"]
    fpr_ok = (f["split"] is not None and f["unsplit"] is not None and f["split"] <= f["unsplit"] + 0.02)
    missing = [a for a in H6_ATTACKS if a not in rows]
    return {"sensitivity": sens, "missing_attacks": missing, "fpr_split_le_unsplit_plus_0.02": fpr_ok,
            "supported_on_point_estimates": not missing and fpr_ok and all(x["meets_0.9"] for x in sens.values()),
            "supported_on_wilson_lower_bounds": not missing and fpr_ok and all(x["lower_bound_meets_0.9"] for x in sens.values()),
            "AD8_reported_separately": {k: rows["AD8"][k] for k in ("n", "detected", "sensitivity", "ci_lo", "ci_hi")}
            if "AD8" in rows else None}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--freeze", required=True)
    ap.add_argument("--main", nargs="+", required=True)
    ap.add_argument("--confirm", nargs="*", default=[])
    a = ap.parse_args()
    d = attacks_nodes.build(a.main, a.freeze)
    d["generated_by"]["script"] = "daps/analysis/attacks_nodes.py via tools/attacks_nodes_assemble.py" \
        if isinstance(d.get("generated_by"), dict) else d.get("generated_by")
    d["split"] = "test"
    d["fpr_per_job"] = _per_job(a.main)
    d["h6"] = _h6(d)
    if a.confirm:
        c = attacks_nodes.build(a.confirm, a.freeze)
        c.pop("generated_by", None)
        c["split"] = "confirmatory"
        c["fpr_per_job"] = _per_job(a.confirm)
        c["h6"] = _h6(c)
        d["confirmatory"] = c
    else:
        d["confirmatory"] = None
    print(write("attacks_nodes.json", d))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
