"""attacks_nodes.json (D3.2): detection per attack at the frozen checks, honest false rejection.

    python -m daps.analysis.attacks_nodes --freeze <sha256> RUN_ID [RUN_ID ...]

Each attack-study run folder holds the verifier's label-free ``verdicts.jsonl`` (job_id, subjob,
verdict: pass | fail | inconclusive) and, written apart by the worker, ``labels.jsonl``
(``daps.attacks.write_label``). Labels are joined to verdicts only here, after verification. A job
without a label is an honest control; the run summary's ``split`` (true/false) says whether its jobs
were partitioned. Sensitivity = fail / attacked jobs (Wilson 95 %); FPR = fail / honest jobs, split and
unsplit separately (H6). Inconclusive counts as not detected and not falsely rejected.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict

from . import write
from .common import evidence, generated_by, load_run, rate_ci


def _jsonl(p):
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def build(run_ids: list[str], freeze_sha256: str, runs=None) -> dict:
    att = defaultdict(lambda: [0, 0])          # (attack, workflow) -> [detected, n]
    honest = {"split": [0, 0], "unsplit": [0, 0]}
    mans = []
    for rid in run_ids:
        m, s, d = load_run(rid, runs)
        mans.append(m)
        labels = {(x["job_id"], x["subjob"]): x["attack"] for x in _jsonl(d / "labels.jsonl")}
        wf = s.get("workflow_id", m.get("workflow_id"))
        for v in _jsonl(d / "verdicts.jsonl"):
            if "attack" in v:
                raise ValueError(f"{rid}: verdicts.jsonl carries a label; verifier inputs must be label-free")
            a = labels.get((v["job_id"], v["subjob"]))
            fail = v["verdict"] == "fail"
            if a is None:
                h = honest["split" if s.get("split", True) else "unsplit"]
                h[0] += fail
                h[1] += 1
            else:
                att[(a, wf)][0] += fail
                att[(a, wf)][1] += 1
    rows = []
    for (a, wf), (k, n) in sorted(att.items()):
        r, lo, hi = rate_ci(k, n)
        rows.append({"attack": a, "workflow": wf, "n": n, "detected": k, "sensitivity": r, "ci_lo": lo, "ci_hi": hi})
    fpr = {}
    for kind, (k, n) in honest.items():
        r, lo, hi = rate_ci(k, n)
        fpr[kind] = r
        fpr[f"{kind}_ci"] = [lo, hi]
        fpr[f"{kind}_n"] = n
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/attacks_nodes.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "rows": rows, "fpr": fpr}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--freeze", required=True)
    a = ap.parse_args(argv)
    print(write("attacks_nodes.json", build(a.run_ids, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
