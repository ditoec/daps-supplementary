#!/usr/bin/env python3
"""Per-sub-job escrow on Devnet with the DAPS program fork (runbook 3.8 Devnet part, gate G-D1 item 4).

    python daps/tools/escrow_devnet.py --payer daps/program/.anchor/devnet/keypair-payer.json \
        --n-honest 10 --n-sampled 3 --n-fraud 3 [--sol-per-node 0.12]

Two-sub-job W1 workflows (sampler side on provider pa, VAE side on pb) run through the DAPS
coordinator. **Compute is simulated** by the unit-test fake ComfyUI workers (they run the real DAPS
hand-off nodes on synthetic tensors); **settlement is real**, on Devnet, one escrow job per sub-job:

* honest, unsampled: create -> accept -> commit -> draw -> release, per sub-job;
* honest, sampled (p = 1): the verifier passes, release with the verifier fee;
* fraud upstream (p = 1): the upstream sub-job fails both verifiers and is slashed, the honest downstream
  sub-job is released, and the requester is compensated from the treasury with the downstream payment
  (C5 section 6); a second compensation is refused.

The payer (admin) funds every node by transfer (the Devnet faucet is closed) and gets the SOL back at the
end (``sweep``). Writes a DAPS run folder: manifest (evidence_level testbed, escrow_cluster devnet,
program_id), ``escrow.jsonl`` (one line per call with signature, fee, compute units and confirmation
time), ``summary.json``. Keys go to ``<run>/raw/keys`` (git-ignored). Mainnet is refused by the relay.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "artifact" / "code")]

from daps import manifest, memcap, workloads  # noqa: E402
from daps.coordinator import Coordinator, Worker  # noqa: E402
from daps.dag import DAG  # noqa: E402
from daps.escrow import RelayEscrow, start_relay  # noqa: E402
from daps.partition import build_plan  # noqa: E402
from daps.policies.base import Policy  # noqa: E402
from orchestrator.events import EventLog  # noqa: E402
from orchestrator.relay import RelayError  # noqa: E402
from tests.unit import synth  # noqa: E402
from tests.unit.fakecomfy import FakeComfy  # noqa: E402

PROGRAM_ID = "6FPrRqQCR3E5FKVb8mATvvYAH6BSGR2xtab5xT4GeRq6"
UNITS = 1_000_000
LAMPORTS = 1_000_000_000


class Split(Policy):
    """W1 sampler side on pa, decode side on pb (two sub-jobs)."""
    name = "split"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        assign = {n: ("pb" if n in ("8", "9") else "pa") for n in dag.compute_nodes()}
        return build_plan(self.name, dag, P, state, assign)


def keygen(path: Path) -> None:
    exe = shutil.which("solana-keygen") or str(Path.home() / ".local/share/solana/install/active_release/bin/solana-keygen")
    subprocess.run([exe, "new", "--no-bip39-passphrase", "-s", "-f", "-o", str(path)], check=True, capture_output=True)


def providers():
    return synth.pool([("pa", "o1", "fast", 24), ("pb", "o2", "fast", 24),
                       ("va", "o3", "fast", 24, {"can_provide": False}),
                       ("vb", "o4", "fast", 24, {"can_provide": False})])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--payer", required=True, type=Path)
    ap.add_argument("--n-honest", type=int, default=10)
    ap.add_argument("--n-sampled", type=int, default=3)
    ap.add_argument("--n-fraud", type=int, default=3)
    ap.add_argument("--sol-per-node", type=float, default=0.12)
    a = ap.parse_args()

    fields = manifest.daps_fields(policy="split", policy_params={"assign": "W1 nodes 8,9 on pb, rest on pa"},
                                  workflow_id="W1", workflow=workloads.template("W1"), evidence_level="testbed",
                                  escrow_cluster="devnet", program_id=PROGRAM_ID)
    d, man = manifest.start("wpD1", "escrow-devnet", "per-sub-job escrow on Devnet (runbook 3.8, G-D1 item 4)",
                            fields, escrow=True, compute="simulated (fake ComfyUI workers, real DAPS nodes)",
                            n_honest=a.n_honest, n_sampled=a.n_sampled, n_fraud=a.n_fraud)
    kd = d / "raw" / "keys"
    kd.mkdir(parents=True, exist_ok=True)
    keys = {"admin": str(a.payer.resolve())}
    for n in ["orchestrator", "requester", "pa", "pb", "va", "vb"]:
        keygen(kd / f"{n}.json")
        keys[n] = str(kd / f"{n}.json")
    (kd / "keys.json").write_text(json.dumps(keys))
    relay = start_relay("devnet", kd / "keys.json")
    summary = {"jobs": [], "errors": []}
    log = EventLog(d / "events.jsonl")
    try:
        pk = relay.call("pubkeys")["pubkeys"]
        cfg = dict(orchestrator=pk["orchestrator"], drawDelay=2, execTimeout=600, disputeTimeout=900,
                   verifiers=[pk["va"], pk["vb"]])
        relay.call("init", **{**cfg, "sampleProb": 0})
        sol = a.sol_per_node
        relay.call("setup_node", node="orchestrator", sol=sol)
        relay.call("setup_node", node="requester", sol=sol, tokens=10**13)
        for p in ("pa", "pb"):
            relay.call("setup_node", node=p, sol=sol, tokens=10**12, bond=10**11)
        for v in ("va", "vb"):
            relay.call("setup_node", node=v, sol=sol)
        memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
        prov = providers()
        tmp = Path(tempfile.mkdtemp(prefix="daps-devnet-"))
        fakes = {p.id: FakeComfy(tmp / p.id) for p in prov}
        base = int(time.time()) * 1000          # fresh job ids (PDAs of earlier runs persist on Devnet)
        k = 0
        try:
            workers = [Worker(p, fakes[p.id].url, fakes[p.id].handoff_ep) for p in prov]
            # 1. honest, unsampled, and 2. honest, sampled (verifier passes)
            for label, n, p in (("honest", a.n_honest, 0), ("sampled", a.n_sampled, 1)):
                relay.call("init", **{**cfg, "sampleProb": p})
                esc = RelayEscrow(relay, units=UNITS, id_base=base + 1000 * k,
                                  verdict=lambda job, sj, v, rnd: "pass")
                k += 1
                co = Coordinator(workers, Split(), synth.state("local", prov), log=log, escrow=esc,
                                 poll_s=0.05, job_timeout_s=900)
                for i in range(n):
                    jid = f"{label}-{i:02d}"
                    t0 = time.time()
                    try:
                        rec = co.run_job(jid, workloads.instantiate("W1", "x", i, jid), "W1")
                        summary["jobs"].append({"job": jid, "kind": label, "status": rec.status, "K": rec.plan.K,
                                                "s": round(time.time() - t0, 1)})
                    except Exception as e:  # noqa: BLE001
                        summary["errors"].append({"job": jid, "error": str(e)[:300]})
                esc.dump(d / "escrow.jsonl")
            # 3. fraud upstream: slash, release downstream, compensate once
            relay.call("init", **{**cfg, "sampleProb": 1})
            for i in range(a.n_fraud):
                jid = f"fraud-{i:02d}"
                dag = DAG.from_api(workloads.instantiate("W1", "x", 100 + i, jid), "W1")
                plan = Split().place(dag, prov, synth.state("local", prov))
                up, down = plan.subjobs
                esc = RelayEscrow(relay, units=UNITS, id_base=base + 1000 * k,
                                  verdict=lambda job, sj, v, rnd, up=up: "fail" if sj.id == up.id else "pass",
                                  second_verifier=lambda job, sj, first: "vb" if first == "va" else "va")
                k += 1
                t0 = time.time()
                try:
                    for sj in plan.subjobs:
                        sj.verifier = "va"
                        esc.create(jid, sj)
                        esc.accept(jid, sj)
                        esc.commit(jid, sj, f"{hash((jid, sj.id)) & (2**256 - 1):064x}")
                    out = esc.settle_workflow(jid, plan)
                    refused = False
                    try:
                        esc.compensate(jid, up, down.payment)
                    except RelayError:
                        refused = True
                    summary["jobs"].append({"job": jid, "kind": "fraud", "settle": out, "second_compensation_refused": refused,
                                            "s": round(time.time() - t0, 1)})
                except Exception as e:  # noqa: BLE001
                    summary["errors"].append({"job": jid, "error": str(e)[:300]})
                esc.dump(d / "escrow.jsonl")
        finally:
            for f in fakes.values():
                f.stop()
            memcap.reset()
    finally:
        summary["sweep_lamports"] = {}
        for n in ["orchestrator", "requester", "pa", "pb", "va", "vb"]:
            try:
                summary["sweep_lamports"][n] = relay.call("sweep", node=n)["swept"]
            except Exception as e:  # noqa: BLE001
                summary["errors"].append({"sweep": n, "error": str(e)[:300]})
        relay.close()
    summary["n_jobs"] = len(summary["jobs"])
    summary["n_errors"] = len(summary["errors"])
    manifest.finish(d, man, summary, escrow=True)
    print(json.dumps({k: v for k, v in summary.items() if k != "jobs"}, indent=1, default=str))
    print("run:", d)
    return 0 if not summary["errors"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
