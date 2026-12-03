"""economics.json (D4.2): energy per image, requester cost per image, provider earnings per idle hour,
cloud comparison, from run IDs and the dated price file (``daps.economics``).

    python -m daps.analysis.economics_json --prices experiments/configs/prices.json --electricity <id> \
        --cloud <id> --freeze <sha256> RUN_ID [RUN_ID ...]

Rows per workflow (the run manifest's workflow_id): medians over the runs' jobs.
"""
from __future__ import annotations

import argparse
from collections import defaultdict

from .. import economics as E
from . import write
from .common import evidence, generated_by, load_run, median_ci


def build(run_ids: list[str], prices_path, electricity: str, cloud: str | None, freeze_sha256: str, runs=None) -> dict:
    eco = E.economics_for_runs(run_ids, prices_path, electricity, cloud, runs=runs)
    by_wf = defaultdict(list)
    mans = []
    for rid, r in zip(run_ids, eco["runs"]):
        m, _, _ = load_run(rid, runs)
        mans.append(m)
        by_wf[m.get("workflow_id")] += r["jobs"]
    rows = []
    for wf, jobs in sorted(by_wf.items(), key=lambda kv: str(kv[0])):
        earn = [e for j in jobs for e in j["provider_earnings_per_idle_hour"]]
        rows.append({"workflow": wf, "energy_j_per_image": median_ci([j["energy_j"] for j in jobs])[0],
                     "requester_cost_per_image": median_ci([j["requester_cost"] for j in jobs])[0],
                     "provider_earnings_per_idle_hour": median_ci(earn)[0],
                     "cloud_cost_per_image": median_ci([j.get("cloud_cost") for j in jobs])[0], "n": len(jobs)})
    prices = E.load_prices(prices_path)
    used = [p for k, p in prices.items() if k in (electricity, cloud)]
    return {"run_ids": list(run_ids), "generated_by": generated_by("daps/analysis/economics_json.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "rows": rows,
            "prices": [{"id": p.id, "kind": p.kind, "value": p.value, "currency": p.currency, "source_url": p.source_url,
                        "date": p.date} for p in used]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_ids", nargs="+")
    ap.add_argument("--prices", required=True)
    ap.add_argument("--electricity", required=True)
    ap.add_argument("--cloud")
    ap.add_argument("--freeze", required=True)
    a = ap.parse_args(argv)
    print(write("economics.json", build(a.run_ids, a.prices, a.electricity, a.cloud, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
