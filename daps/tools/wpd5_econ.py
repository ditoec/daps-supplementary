#!/usr/bin/env python3
"""wpD5 economics from measured profiles and read prices only (C5 §9; D4.2 without a site tariff).

    python daps/tools/wpd5_econ.py --out docs/ops/2026-12-01-wpD5

Per workflow (W1-W5) and device: single-GPU time per image from the merged profiles (sum of the workflow's warm
node exec_s; cold adds every model's profiled load_s once), measured energy per image (sum of node energy_j), and
the cloud rental cost per image at the Runpod prices read on 2026-12-01 (community and secure, prices.json). GB10
has no rental price and gets none. NOT computed, because no price was read: electricity cost and US$ settlement
fees. Both are given as SENSITIVITY SWEEPS over stated grids (not prices): electricity 0.05-0.30 US$/kWh on the
measured energy; SOL 50-300 US$ on the measured Devnet fee per sub-job (lamports). Writes ``economics_wpd5.json``
(all devices, sweeps) next to --out, and the schema-valid ``economics.json`` (D4.2) into ``experiments/analysis/``
through ``daps.analysis.write``: one row per workflow at the reference device (RTX 4090), the per-device rows in
``rows_by_device``, and every column defined in ``definitions``. No marketplace price is assumed: the requester
cost uses the community rental rate of the same card class as a labelled REFERENCE payment, and provider earnings
per idle hour are null (they need a marketplace payment and an electricity tariff, neither of which exists).
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

D = Path(__file__).resolve().parents[1]
PROF = D / "experiments" / "configs" / "wpD5" / "profiles_mixed.json"
PRICES = D / "experiments" / "configs" / "prices.json"
SETTLE = D / "docs" / "ops" / "2026-12-01-gd2-prep" / "escrow" / "settlement_devnet.json"
DEV = ["rtx3090", "rtx4090", "rtx5090", "spark"]
ELEC_GRID = [0.05, 0.10, 0.15, 0.20, 0.30]
SOL_GRID = [50, 100, 150, 200, 300]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    prof = json.loads(PROF.read_text())
    pr = {p["id"]: p for p in json.loads(PRICES.read_text())["prices"]}
    st = json.loads(SETTLE.read_text())
    import sys
    sys.path[:0] = [str(D), str(D.parent / "artifact" / "code")]
    from daps import workloads
    rows = []
    for wf in ["W1", "W2", "W3", "W4", "W5"]:
        dag = workloads.load(wf)
        models = sorted({f for n in dag.nodes for _, f in dag.model_files_of(n)}) if hasattr(dag, "model_files_of") else []
        for dv in DEV:
            ex = en = 0.0
            nodes = 0
            for k, v in prof["nodes"].items():
                if k.split("/")[0] == wf and dv in v:
                    ex += v[dv].get("exec_s") or 0.0
                    en += v[dv].get("energy_j") or 0.0
                    nodes += 1
            load = sum(prof["models"][m]["load_s"].get(dv, 0.0) for m in models if m in prof["models"])
            r = {"workflow": wf, "device": dv, "nodes_profiled": nodes, "warm_s": ex, "cold_s": ex + load,
                 "energy_j_warm": en, "energy_kwh_warm": en / 3.6e6}
            for tier in ("community", "secure"):
                p = pr.get(f"cloud-{dv}-{tier}")
                r[f"usd_per_image_warm_{tier}"] = ex / 3600 * p["value"] if p else None
                r[f"usd_per_image_cold_{tier}"] = (ex + load) / 3600 * p["value"] if p else None
            r["electricity_sweep_usd_per_image"] = {str(e): en / 3.6e6 * e for e in ELEC_GRID}
            rows.append(r)
    fee = {x["path"]: x["fee_per_subjob"] for x in st["rows"]}
    sol = {path: {str(s): lam / 1e9 * s for s in SOL_GRID} for path, lam in fee.items()}
    out = {"generated_by": {"script": "daps/tools/wpd5_econ.py"}, "evidence_level": "profiles (testbed measurements) x read prices",
           "profiles": str(PROF.relative_to(D)), "rows": rows,
           "settlement_fee_lamports_per_subjob": fee, "settlement_fee_usd_sweep_by_sol_price": sol,
           "sweeps_note": "electricity and SOL values are a sensitivity grid, NOT prices; no tariff or SOL price was read",
           "prices": [pr[k] for k in sorted(pr)]}
    import hashlib
    from daps.analysis import write
    from daps.analysis.common import generated_by
    fz = hashlib.sha256((D / "experiments" / "configs" / "freeze_wpD.json").read_bytes()).hexdigest()
    p_rate = json.loads((D / "experiments" / "configs" / "freeze_wpD.json").read_text())["verification"]["sampling_rate"]["default"]
    REF = "rtx4090"

    def econ_row(r):
        cc = r["usd_per_image_warm_community"]
        return {"workflow": r["workflow"], "device": r["device"], "energy_j_per_image": r["energy_j_warm"],
                "requester_cost_per_image": None if cc is None else cc * (1 + p_rate),
                "provider_earnings_per_idle_hour": None,
                "cloud_cost_per_image": cc, "cloud_cost_per_image_secure": r["usd_per_image_warm_secure"],
                "cloud_cost_per_image_cold": r["usd_per_image_cold_community"], "warm_s": r["warm_s"],
                "cold_s": r["cold_s"], "settlement_lamports_per_subjob": fee.get("release")}
    run_ids = sorted({v[dv]["run_id"] for k, v in prof["nodes"].items() for dv in DEV if dv in v and v[dv].get("run_id")}
                     | set(st["run_ids"]))
    econ = {"run_ids": run_ids, "generated_by": generated_by("daps/tools/wpd5_econ.py"), "freeze_sha256": fz,
            "evidence_level": "testbed",
            "evidence_note": "measured profiles (testbed: Sparks and RunPod RTX passes) x prices read 2026-12-01; no "
                             "simulator numbers; no marketplace price, electricity tariff or SOL price was read",
            "reference_device": REF,
            "rows": [econ_row(r) for r in rows if r["device"] == REF],
            "rows_by_device": [econ_row(r) for r in rows],
            "definitions": {
                "energy_j_per_image": "measured GPU energy of one warm execution of the workflow on the device: sum of "
                                      "the profiled nodes' energy_j (J); single device, no hand-offs",
                "cloud_cost_per_image": "warm single-GPU time (sum of profiled node exec_s) x the Runpod COMMUNITY "
                                        "on-demand price of the same card (US$); null for GB10 (no rental price)",
                "cloud_cost_per_image_secure": "the same at the Runpod SECURE price",
                "cloud_cost_per_image_cold": "cold time (warm + every model's profiled load_s once) x community price",
                "requester_cost_per_image": f"REFERENCE, not a marketplace price: payment = cloud_cost_per_image (the "
                                            f"community rate of the same card class), plus the expected verification "
                                            f"fee p x v with p = {p_rate} (freeze) and v = one re-execution at the same "
                                            f"rate (rho = 1, v0 = 0); excludes the settlement fee, which has no US$ value "
                                            f"without a SOL price (see settlement_lamports_per_subjob)",
                "provider_earnings_per_idle_hour": "null: (P_j - E_j x electricity price) / d_j needs a marketplace "
                                                   "payment P_j and an electricity tariff; neither was read. The "
                                                   "electricity term alone is in economics_wpd5.json as a sweep",
                "settlement_lamports_per_subjob": "Devnet fee per sub-job, release path (lamports), "
                                                  "docs/ops/2026-12-01-gd2-prep/escrow/settlement_devnet.json",
                "warm_s": "sum of profiled node exec_s (s)", "cold_s": "warm_s + model load_s (s)"},
            "prices": [{"id": p["id"], "kind": p["kind"], "value": p["value"], "currency": p["currency"],
                        "source_url": p["source_url"], "date": p["date"]} for p in (pr[k] for k in sorted(pr))]}
    print(write("economics.json", econ))
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "economics_wpd5.json").write_text(json.dumps(out, indent=1) + "\n")
    for r in rows:
        print(r["workflow"], r["device"], round(r["warm_s"], 1), round(r["cold_s"], 1), round(r["energy_j_warm"]),
              r["usd_per_image_warm_community"] and round(r["usd_per_image_warm_community"], 5),
              r["usd_per_image_warm_secure"] and round(r["usd_per_image_warm_secure"], 5))
    print(sol)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
