#!/usr/bin/env python3
"""wpD5: C5 parameters (``daps.c5_params/v1``) for the closed-form vs Monte Carlo checks, then the checks.

    python daps/tools/wpd5_c5.py --out docs/ops/2026-12-01-wpD5 [--n 200000]

Every value carries its source. MEASURED: sub-job durations (merged profiles, RTX 4090 warm exec and GB10 warm
exec), the frozen sampling rate p = 0.1 and frozen check types, the honest exceedance at the frozen tolerances
(0 in every calibration comparison, freeze ``checks_rationale``), Devnet settlement fees (lamports), the departure
rate and available-interval lengths of the availability trace used by the simulator. READ: the Runpod
community price of an RTX 4090 (prices.json) to turn seconds into US$. PROVISIONAL / ILLUSTRATIVE (not measured):
the attack parameters (β, r_A) are the two illustrative attacks of mc_params_provisional.json, because the wpD4
attack study had not reported when this ran; c/P = 0.5 is that file's provisional cost share; B/P is set to the
D6 floor. The availability trace is SYNTHETIC (exponential by construction), so D9-D11 check the Monte Carlo
against the closed form, not the exponential fit of a real trace.

The sub-jobs are W4's sampler chain as D places it: s3 (ControlNet sampler, ESJ check), s23 (hires KSampler,
exact, same class), s8 (VAE decode, tolerance), s26 (ESRGAN upscale, tolerance); downstream s3→s23→s8→s26.
Writes ``c5_params.json`` and (through daps.analysis.theory_checks.build) ``theory_checks.json`` next to it and
into ``experiments/analysis/`` (the paper's input), with ``evidence_note`` stating what is provisional.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from pathlib import Path

D = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(D), str(D.parent / "artifact" / "code")]
from daps import availability, theory  # noqa: E402
from daps.analysis import theory_checks, write  # noqa: E402

FREEZE = D / "experiments" / "configs" / "freeze_wpD.json"
PROF = D / "experiments" / "configs" / "wpD5" / "profiles_mixed.json"
TRACE = D / "experiments" / "configs" / "wpD5" / "availability_synthetic.json"
PRICES = D / "experiments" / "configs" / "prices.json"
ESJ_MC = D.parent / "artifact" / "experiments" / "configs" / "mc_params_provisional.json"
SETTLE = D / "docs" / "ops" / "2026-12-01-gd2-prep" / "escrow" / "settlement_devnet.json"
CHAIN = [("s3", "W4/3", "sampler"), ("s23", "W4/23", "exact"), ("s8", "W4/8", "tolerance"), ("s26", "W4/26", "tolerance")]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--n", type=int, default=200_000)
    a = ap.parse_args()
    import hashlib
    fz_sha = hashlib.sha256(FREEZE.read_bytes()).hexdigest()
    fz = json.loads(FREEZE.read_text())
    prof = json.loads(PROF.read_text())
    price = {p["id"]: p for p in json.loads(PRICES.read_text())["prices"]}["cloud-rtx4090-community"]
    esj = json.loads(ESJ_MC.read_text())
    atk = [x for x in esj["attacks"] if x["r_A"]["value"] is not None]
    p_rate = fz["verification"]["sampling_rate"]["default"]
    k, T = 3, 30
    cP = esj["c"]["value"] / esj["P"]["value"]

    c, d_gb10 = {}, {}
    for sid, key, _ in CHAIN:
        c[sid] = prof["nodes"][key]["rtx4090"]["exec_s"] * price["value"] / 3600
        d_gb10[sid] = prof["nodes"][key]["spark"]["exec_s"]
    P = {sid: c[sid] / cP for sid in c}
    down = {"s3": ["s23"], "s23": ["s8"], "s8": ["s26"], "s26": []}
    B = {sid: theory.bond_floor(down, P, sid) for sid in P}
    L = {sid: P[sid] + B[sid] for sid in P}

    subjobs, attacks_of = [], {}
    for sid, key, kind in CHAIN:
        attacks_of[sid] = []
        for x in atk:
            r, beta = x["r_A"]["value"], x["beta_A"]["value"]
            if kind == "sampler":
                q, alpha = 1 - (1 - r) ** k, 0.0
            elif kind == "exact":
                q, alpha = theory.q_alpha_exact(True)
            else:
                q, alpha = theory.q_alpha_tolerance(r, 0.0)
            attacks_of[sid].append(theory.Attack(x["name"], beta, q, alpha))
            subjobs.append({"name": f"{sid} ({key}, {kind}) x {x['name']}", "beta": beta, "c": c[sid], "p": p_rate,
                            "q": q, "alpha": alpha, "L": L[sid]})
    members = {sid: [s for s in subjobs if s["name"].startswith(sid + " ")][0] for sid, _, _ in CHAIN}
    coal = [[members["s8"], members["s26"]], [members["s23"], members["s8"], members["s26"]]]
    coal = [[{k2: m[k2] for k2 in ("beta", "c", "p", "q", "alpha", "L")} for m in co] for co in coal]

    def v(sid, kind):
        return theory.v_sampler(c[sid], k, 0.0, T) if kind == "sampler" else theory.v_reexec(c[sid], 1.0, 0.0)
    three = CHAIN[1:]
    a_j = [theory.a_coeff(v(sid, kind), c[sid], attacks_of[sid]) for sid, _, kind in three]
    Lam = sum(L[sid] for sid, _, _ in three)

    tr = availability.Trace.load(TRACE)
    hist = availability.history(tr)
    lens = [x for h in hist.values() for x in h["intervals"]]
    deps = sum(h["departures"] for h in hist.values())
    lam = availability.rate_mle(lens, deps)
    d_w4 = sum(prof["nodes"][k2]["spark"]["exec_s"] for k2 in ("W4/3", "W4/23", "W4/8", "W4/26", "W4/9"))

    st = json.loads(SETTLE.read_text())
    params = {
        "schema": "daps.c5_params/v1",
        "run_ids": sorted(set(st["run_ids"]) | {prof["nodes"][k2]["rtx4090"]["run_id"] for _, k2, _ in CHAIN}
                          | {prof["nodes"][k2]["spark"]["run_id"] for _, k2, _ in CHAIN}),
        "sources": {
            "c": f"RTX 4090 warm exec_s (profiles_mixed.json, sha256 {hashlib.sha256(PROF.read_bytes()).hexdigest()[:12]}) x "
                 f"{price['value']} US$/h ({price['id']}, {price['date']})",
            "p": "freeze verification.sampling_rate.default",
            "q_alpha": "check types from the freeze; alpha = 0: no honest exceedance at the frozen tolerances in calibration "
                       "(freeze checks_rationale); sampler q = 1-(1-r)^k with k = 3 (verification_wpD5.json), alpha_s not "
                       "measured here (taken as 0)",
            "beta_r": "ILLUSTRATIVE attacks of artifact/experiments/configs/mc_params_provisional.json (not measured; "
                      "wpD4 attack results pending)",
            "P": f"c / P = {cP} (provisional, mc_params_provisional.json)", "B": "D6 floor (sum of downstream P)",
            "departure": f"SYNTHETIC trace {TRACE.name}: lambda = MLE over all providers' available intervals; d = W4 warm "
                         "exec on GB10 (sum of the profiled nodes); delta = 0 (replace_delay_s of the simulator config)",
            "settlement_fee_lamports": {r["path"]: r["fee_per_subjob"] for r in st["rows"]},
        },
        "subjobs": subjobs,
        "coalitions": coal,
        "stakes": {"a": a_j, "Lambda": Lam, "subjobs": [s for s, _, _ in three]},
        "settlement": {"subjobs": [s for s, _, _ in CHAIN], "downstream": down, "P": P, "B": B},
        "departure": {"lambda": lam, "d": d_w4, "delta": 0.0, "intervals": lens, "n_intervals": len(lens),
                      "departures": deps},
        "derived": {"c_usd": c, "d_gb10_s": d_gb10, "L": L,
                    "p_star": {sid: dataclasses.asdict(theory.p_star(c[sid], L[sid], attacks_of[sid]))
                               for sid, _, _ in CHAIN},
                    "sqrt_rule_L": theory.stakes_sqrt_rule(a_j, Lam), "V_star": theory.v_star(a_j, Lam),
                    "overhead_K_lamports": {K: K * st["rows"][0]["fee_per_subjob"] for K in range(1, 6)}},
    }
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / "c5_params.json").write_text(json.dumps(params, indent=1, default=str) + "\n")
    res = theory_checks.build(params, fz_sha, a.n)
    res["run_ids"] = params["run_ids"]
    res["evidence_note"] = ("analytical: closed forms against Monte Carlo; attack parameters PROVISIONAL "
                            "(illustrative, mc_params_provisional.json; wpD4 not yet reported), availability trace "
                            "SYNTHETIC; costs from measured profiles x read prices")
    p = write("theory_checks.json", res, out_dir=a.out)
    print(p, write("theory_checks.json", res))
    for r in res["rows"]:
        print(r["result"], r["check"], r["closed_form"], r["estimate"], r["inside"])
    print("skipped", res["skipped"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
