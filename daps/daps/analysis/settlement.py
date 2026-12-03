"""settlement.json (D4.1, first part): cost of per-sub-job settlement on chain.

    python -m daps.analysis.settlement --freeze <sha256> RUN_ID [RUN_ID ...]

Reads each run's ``escrow.jsonl`` written by ``RelayEscrow.dump`` ([op, job_id, subjob, {state, sig,
cu, fee, ms_confirmed}]). A sub-job's path is the last settling op (release, slash, refund,
timeout_refund), with "+compensate" when a compensate followed; a release after submit_verdict (the sub-job was
sampled for verification) is reported as "release (verified)". Per path: total fee per sub-job
(lamports, summed over its transactions), compute units per sub-job, median time to confirmed per
transaction, and n sub-jobs. The cluster (local or devnet) comes from the manifest's escrow_cluster.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict

from . import write
from .common import evidence, generated_by, load_run, median_ci

SETTLE = ("release", "slash", "refund", "timeout_refund")


def build(run_ids: list[str], freeze_sha256: str, runs=None) -> dict:
    per_sub = defaultdict(lambda: {"fee": 0, "cu": 0, "ms": [], "path": None, "comp": False, "cluster": None,
                                   "verified": False})
    mans = []
    for rid in run_ids:
        m, _, d = load_run(rid, runs)
        mans.append(m)
        p = d / "escrow.jsonl"
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            op, job, sub, info = json.loads(line)
            x = per_sub[(rid, job, sub)]
            x["cluster"] = m.get("escrow_cluster")
            x["fee"] += (info or {}).get("fee") or 0
            x["cu"] += (info or {}).get("cu") or 0
            if (info or {}).get("ms_confirmed") is not None:
                x["ms"].append(info["ms_confirmed"])
            if op in SETTLE:
                x["path"] = op
            if op == "compensate":
                x["comp"] = True
            if op == "submit_verdict":
                x["verified"] = True
    by_path = defaultdict(list)
    for x in per_sub.values():
        if x["path"]:
            # a release after verdicts (the sub-job was sampled for verification) costs more transactions than an
            # unsampled release, so the two are reported apart; slash paths are always verified
            path = x["path"] + ("+compensate" if x["comp"] else "")
            if x["path"] == "release" and x["verified"]:
                path = "release (verified)"
            by_path[(path, x["cluster"])].append(x)
    rows = []
    for (path, cluster), xs in sorted(by_path.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        rows.append({"path": path, "cluster": cluster, "fee_per_subjob": median_ci([x["fee"] for x in xs])[0],
                     "compute_units": median_ci([x["cu"] for x in xs])[0],
                     "confirm_latency_s": (median_ci([ms for x in xs for ms in x["ms"]])[0] or 0) / 1000.0,
                     "n": len(xs)})
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/settlement.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "rows": rows}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--freeze", required=True)
    a = ap.parse_args(argv)
    print(write("settlement.json", build(a.run_ids, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
