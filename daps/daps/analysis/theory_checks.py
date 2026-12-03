"""theory_checks.json (D4.1, second part): every C5 closed form against its Monte Carlo (spec §10).

    python -m daps.analysis.theory_checks --params c5_params.json --freeze <sha256> [--n 200000]

``c5_params.json`` (``daps.c5_params/v1``) holds the *estimated* parameters (spec §1 item 2), each
with the run IDs it was estimated from: per sub-job (β, c, p, q, α, L), coalitions, a stake-allocation
case (a_j, Λ), a settlement case (sub-jobs, downstream, P, B) and a departure case (λ, d, δ, trace
interval lengths or a trace run). Nothing is assumed here: a missing section is skipped and listed.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from .. import montecarlo as MC
from .. import theory as T
from . import write
from .common import generated_by


def _row(result, check, e: MC.Estimate):
    return {"result": result, "check": check, "closed_form": e.closed, "estimate": e.mean, "ci_lo": e.lo,
            "ci_hi": e.hi, "inside": e.inside}


def build(params: dict, freeze_sha256: str, n: int = 200_000, seed: int = 20270201) -> dict:
    rng = np.random.default_rng(seed)
    rows, skipped = [], []
    for i, sj in enumerate(params.get("subjobs", [])):
        rows.append(_row("D1", f"gain, sub-job {sj.get('name', i)}",
                         MC.subjob_gain(rng, **{k: sj[k] for k in ("beta", "c", "p", "q", "alpha", "L")}, n=n)))
    for i, co in enumerate(params.get("coalitions", [])):
        rows.append(_row("D2", f"coalition {i} of {len(co)}", MC.coalition(rng, co, n)))
    st = params.get("stakes")
    if st:
        Lg, vg = MC.stake_grid_search(st["a"], st["Lambda"])
        vs = T.v_star(st["a"], st["Lambda"])
        rows.append({"result": "D3", "check": "square-root rule vs grid search", "closed_form": vs, "estimate": vg,
                     "ci_lo": None, "ci_hi": None, "inside": vs <= vg + 1e-12 and abs(vg - vs) <= 0.01 * vs})
    else:
        skipped.append("stakes")
    se = params.get("settlement")
    if se:
        rr = MC.fraud_every_position(se["subjobs"], se["downstream"], se["P"], se["B"])
        ok = all(r["requester_pays_once"] and r["honest_paid"] for r in rr if r["floor_met"])
        rows.append({"result": "D4", "check": "fraud at every position", "closed_form": None, "estimate": None,
                     "ci_lo": None, "ci_hi": None, "inside": ok})
    else:
        skipped.append("settlement")
    dp = params.get("departure")
    if dp:
        pc, lost, cost = MC.departures_exponential(rng, dp["lambda"], dp["d"], dp["delta"], n)
        rows += [_row("D9", "P(complete)", pc), _row("D10", "work lost | departure", lost), _row("D11", "departure cost", cost)]
        if dp.get("intervals"):
            pc2, lost2 = MC.departures_trace(rng, dp["intervals"], dp["d"], n)
            rows += [_row("D9", "P(complete), trace replay", pc2), _row("D10", "work lost, trace replay", lost2)]
    else:
        skipped.append("departure")
    return {"run_ids": list(params.get("run_ids", [])), "generated_by": generated_by("daps/analysis/theory_checks.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": "analytical", "rows": rows, "skipped": skipped,
            "n_sim": n, "seed": seed}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--params", required=True, type=Path)
    ap.add_argument("--freeze", required=True)
    ap.add_argument("--n", type=int, default=200_000)
    a = ap.parse_args(argv)
    params = json.loads(a.params.read_text())
    if params.get("schema") != "daps.c5_params/v1":
        raise SystemExit("params schema must be daps.c5_params/v1")
    print(write("theory_checks.json", build(params, a.freeze, a.n)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
