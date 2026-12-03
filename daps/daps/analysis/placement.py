"""placement.json (D2.1): makespan, model loads and transfer per policy and ablation; the contribution
of each placement term as the paired difference between an ablation and D on the same requests.

    python -m daps.analysis.placement --freeze <sha256> RUN_ID [RUN_ID ...]

Makespan of a request = completion − arrival. Rows per (policy, workflow, link profile): median with a
bootstrap 95 % CI, model loads and bytes moved per request (run totals / requests). Terms: for every
ablation run whose request trace is identical to a D run's (same request_trace_sha256), the median of
the per-request difference (ablation − D), bootstrap 95 % CI.
"""
from __future__ import annotations

import argparse
from collections import defaultdict

from . import write
from .common import evidence, generated_by, load_run, median_ci


def _cap(m: dict, s: dict):
    """Memory cap of a run: the summary's, else the testbed cell's (manifest), else one value of the
    per-provider caps; None if the providers differ."""
    if s.get("mem_cap_gb") is not None:
        return s["mem_cap_gb"]
    if isinstance(m.get("cell"), dict) and m["cell"].get("mem_cap_gb") is not None:
        return m["cell"]["mem_cap_gb"]
    caps = set((m.get("mem_cap_gb") or {}).values()) if isinstance(m.get("mem_cap_gb"), dict) else set()
    return caps.pop() if len(caps) == 1 else None


def build(run_ids: list[str], freeze_sha256: str | None, runs=None) -> dict:
    loaded = [(rid, *load_run(rid, runs)[:2]) for rid in run_ids]
    rows = []
    for rid, m, s in loaded:
        reqs = [r for r in s["requests"] if r.get("latency") is not None]
        n_all = max(1, len(s["requests"]))
        by_wf = defaultdict(list)
        for r in reqs:
            by_wf[r.get("workflow_id") or r.get("workflow")].append(r["latency"])
        for wf, lat in sorted(by_wf.items()):
            med, lo, hi = median_ci(lat)
            rows.append({"run_id": rid, "policy": s.get("policy"), "workflow": wf, "link_profile": s.get("link_profile"),
                         "mem_cap_gb": _cap(m, s),
                         "makespan_s_median": med, "ci_lo": lo, "ci_hi": hi,
                         "model_loads": s.get("loads", 0) / n_all, "bytes_transferred": s.get("bytes", 0) / n_all,
                         "n": len(lat)})
    terms = []
    # pair on the same requests AND the same memory cap (testbed cap blocks reuse one request trace)
    d_runs = {(m.get("request_trace_sha256"), _cap(m, s)): s for _, m, s in loaded if s.get("policy") == "D"}
    for rid, m, s in loaded:
        pol = s.get("policy", "")
        if not pol.startswith("D-"):
            continue
        base = d_runs.get((m.get("request_trace_sha256"), _cap(m, s)))
        if base is None:
            continue
        b = {r["id"]: r["latency"] for r in base["requests"] if r.get("latency") is not None}
        diffs = [r["latency"] - b[r["id"]] for r in s["requests"] if r.get("latency") is not None and r["id"] in b]
        med, lo, hi = median_ci(diffs)
        terms.append({"ablation": pol, "workflow": s.get("workflow"), "mem_cap_gb": _cap(m, s),
                      "makespan_delta_s_median": med, "ci_lo": lo, "ci_hi": hi, "n": len(diffs)})
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/placement.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence([m for _, m, _ in loaded]),
            "rows": rows, "terms": terms}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--freeze", required=True)
    a = ap.parse_args(argv)
    print(write("placement.json", build(a.run_ids, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
