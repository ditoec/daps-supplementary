#!/usr/bin/env python3
"""wpD4 end-to-end escrow on Devnet: settle attack-study sub-jobs by their real verdicts (freeze grid
``wpD4_attacks.escrow_end_to_end``: W2 and W4, 5 honest and 5 attacked jobs each).

    python daps/tools/escrow_attack_devnet.py --payer daps/program/.anchor/devnet/keypair-payer.json \
        --job W2:honest:<verify-run>:<provider-run>:0-4 --job W2:attacked:<verify-run>:<provider-run>:5-9 ...

Each job is two sub-jobs on two providers: ``s0`` is the studied unit (W2 refiner, W4 ControlNet+base
sampler / hires sampler / ESRGAN), whose compute ran on Spark-1 in the attack study and was re-executed by
the verifier on Spark-2; ``s1`` is the rest of the workflow downstream of it. What is real: the escrow
program on Devnet (every transaction), the committed output digest of ``s0`` (sha256 of the provider's
committed hand-off) and the verdict for ``s0`` (the label-free ``verdicts.jsonl`` of the verify run, both
verifier rounds). What is not: ``s1`` is not executed here (its commitment is a stand-in, its verdict
"pass"), and the settlement runs after the compute, not interleaved with it. Sampling rate 1 (the freeze's
attack-study rate). The labels are read only after settlement, to score the outcome.

Expected by the C5 settlement rule: honest -> both released; attacked and detected -> ``s0`` slashed,
``s1`` released, the requester compensated once with ``s1``'s payment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "artifact" / "code")]

from daps import manifest, paths  # noqa: E402
from daps.escrow import RelayEscrow, start_relay  # noqa: E402
from daps.partition import SubJobPlan  # noqa: E402
from orchestrator.relay import RelayError  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from escrow_devnet import LAMPORTS, PROGRAM_ID, UNITS, keygen  # noqa: E402,F401

FREEZE_SHA256 = "7014c5d1bff7227453c954c9cc562cbacf77c21a64bb8f24269470507de384b8"


class _Plan:
    def __init__(self, subjobs):
        self.subjobs = subjobs


def _jsonl(p: Path) -> list[dict]:
    return [json.loads(x) for x in p.read_text().splitlines() if x.strip()] if p.exists() else []


def _jobs(spec: str):
    wf, kind, ver, prov, rng, *only = spec.split(":")
    lo, hi = (int(x) for x in rng.split("-"))
    verdicts = _jsonl(paths.RUNS / ver / "verdicts.jsonl")
    pidx = {(r["job"], r["subjob"]): r
            for r in json.loads((paths.RUNS / prov / "outputs" / "index.json").read_text())["items"]}
    out = []
    for v in verdicts:
        i = int(v["job_id"].split("-p")[1])
        if lo <= i <= hi and (not only or v["subjob"] == only[0]):
            pr = pidx[(v["job_id"], v["subjob"])]
            dig = next(iter(pr.get("outputs", {}).values()), {}).get("sha256") or hashlib.sha256(b"none").hexdigest()
            out.append({"workflow": wf, "kind": kind, "job": v["job_id"], "subjob": v["subjob"], "verdict": v["verdict"],
                        "verify_run": ver, "provider_run": prov, "output_sha256": dig})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--payer", required=True, type=Path)
    ap.add_argument("--job", action="append", required=True, help="WF:honest|attacked:VERIFY_RUN:PROVIDER_RUN:lo-hi[:subjob]")
    ap.add_argument("--sol-per-node", type=float, default=0.12)
    ap.add_argument("--name", default="escrow-e2e-devnet")
    a = ap.parse_args()
    jobs = [j for s in a.job for j in _jobs(s)]
    fields = manifest.daps_fields(policy="split", policy_params={"subjobs": "s0 studied unit on pa, s1 rest on pb"},
                                  workflow_id="W2+W4", evidence_level="testbed", escrow_cluster="devnet",
                                  program_id=PROGRAM_ID)
    d, man = manifest.start("wpD4", a.name, "wpD4 end-to-end escrow: attack-study verdicts settled on Devnet",
                            fields, escrow=True, freeze_sha256=FREEZE_SHA256,
                            compute="s0 real (attack study, Spark-1 provider / Spark-2 verifier); s1 not executed (stand-in)",
                            jobs_spec=a.job)
    kd = d / "raw" / "keys"
    kd.mkdir(parents=True, exist_ok=True)
    keys = {"admin": str(a.payer.resolve())}
    for n in ["orchestrator", "requester", "pa", "pb", "va", "vb"]:
        keygen(kd / f"{n}.json")
        keys[n] = str(kd / f"{n}.json")
    (kd / "keys.json").write_text(json.dumps(keys))
    relay = start_relay("devnet", kd / "keys.json")
    summary = {"jobs": [], "errors": []}
    try:
        pk = relay.call("pubkeys")["pubkeys"]
        cfg = dict(orchestrator=pk["orchestrator"], drawDelay=2, execTimeout=600, disputeTimeout=900,
                   verifiers=[pk["va"], pk["vb"]])
        relay.call("init", **{**cfg, "sampleProb": 1})
        for n, extra in (("orchestrator", {}), ("requester", {"tokens": 10**13}), ("pa", {"tokens": 10**12, "bond": 10**11}),
                         ("pb", {"tokens": 10**12, "bond": 10**11}), ("va", {}), ("vb", {})):
            relay.call("setup_node", node=n, sol=a.sol_per_node, **extra)
        base = int(time.time()) * 1000
        for k, j in enumerate(jobs):
            s0 = SubJobPlan("s0", "pa", [], payment=1.0, bond=2.0, bond_floor=1.0, p=1.0, verify_cost=0.1,
                            verifier="va", downstream=["s1"])
            s1 = SubJobPlan("s1", "pb", [], payment=1.0, bond=1.0, bond_floor=0.0, p=1.0, verify_cost=0.1,
                            verifier="va", upstream=["s0"])
            esc = RelayEscrow(relay, units=UNITS, id_base=base + 100 * k,
                              verdict=lambda job, sj, v, rnd, j=j: j["verdict"] if sj.id == "s0" else "pass",
                              second_verifier=lambda job, sj, first: "vb" if first == "va" else "va")
            jid = f"{j['workflow']}-{j['job']}-{j['kind']}"
            t0 = time.time()
            try:
                for sj, root in ((s0, j["output_sha256"]), (s1, hashlib.sha256(f"standin|{jid}".encode()).hexdigest())):
                    esc.create(jid, sj)
                    esc.accept(jid, sj)
                    esc.commit(jid, sj, root)
                out = esc.settle_workflow(jid, _Plan([s0, s1]))
                refused = None
                if out.get("s0") == "slashed":
                    try:
                        esc.compensate(jid, s0, s1.payment)
                        refused = False
                    except RelayError:
                        refused = True
                summary["jobs"].append({**j, "escrow_job": jid, "settle": out, "second_compensation_refused": refused,
                                        "s": round(time.time() - t0, 1)})
            except Exception as e:  # noqa: BLE001
                summary["errors"].append({"job": jid, "error": str(e)[:300]})
            esc.dump(d / "escrow.jsonl")
            print(jid, summary["jobs"][-1]["settle"] if summary["jobs"] and summary["jobs"][-1]["escrow_job"] == jid else "ERROR",
                  flush=True)
    finally:
        summary["sweep_lamports"] = {}
        for n in ["orchestrator", "requester", "pa", "pb", "va", "vb"]:
            try:
                summary["sweep_lamports"][n] = relay.call("sweep", node=n)["swept"]
            except Exception as e:  # noqa: BLE001
                summary["errors"].append({"sweep": n, "error": str(e)[:300]})
        relay.close()
    # score after settlement: honest jobs should be released, attacked ones slashed
    tab = {}
    for r in summary["jobs"]:
        key = f"{r['workflow']}:{r['kind']}"
        t = tab.setdefault(key, {"n": 0, "s0_released": 0, "s0_slashed": 0, "s0_other": 0, "s1_released": 0})
        t["n"] += 1
        t["s0_" + (r["settle"].get("s0") if r["settle"].get("s0") in ("released", "slashed") else "other")] += 1
        t["s1_released"] += r["settle"].get("s1") == "released"
    summary.update(by_kind=tab, n_jobs=len(summary["jobs"]), n_errors=len(summary["errors"]), freeze_sha256=FREEZE_SHA256)
    manifest.finish(d, man, summary, escrow=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "jobs"}, indent=1, default=str))
    print("run:", d)
    return 0 if not summary["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
