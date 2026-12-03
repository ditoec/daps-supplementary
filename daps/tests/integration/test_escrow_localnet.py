"""Per-sub-job escrow on a local validator with the DAPS program fork (runbook 3.8, local part).

* A two-sub-job W1 job through the coordinator (fake ComfyUI workers, real DAPS nodes) and the
  RelayEscrow backend: create -> accept -> commit -> draw -> release, per sub-job.
* Fraud upstream: the first sub-job is failed by both verifiers and slashed, the honest downstream
  sub-job is still paid, and the requester is compensated from the treasury with the downstream
  payment (C5 §6); a second compensation is refused.

Opt-in (it rewrites the program's singleton Config, like the ESJ localnet test):

    solana-test-validator --reset --bpf-program <fork id> daps/program/target/deploy/trajescrow.so &
    DAPS_LOCALNET=1 pytest daps/tests/integration/test_escrow_localnet.py
"""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from daps import memcap, policies, workloads
from daps.coordinator import Coordinator, Worker
from daps.dag import DAG
from daps.escrow import RelayEscrow, start_relay
from daps.partition import build_plan
from daps.policies.base import Policy
from orchestrator.events import EventLog
from orchestrator.relay import RelayError
from tests.unit import synth
from tests.unit.fakecomfy import FakeComfy

pytestmark = [pytest.mark.localnet,
              pytest.mark.skipif(os.environ.get("DAPS_LOCALNET") != "1", reason="set DAPS_LOCALNET=1")]
URL = os.environ.get("DAPS_RPC", "http://127.0.0.1:8899")
UNITS = 1_000_000


def keygen(path: Path):
    exe = shutil.which("solana-keygen") or str(Path.home() / ".local/share/solana/install/active_release/bin/solana-keygen")
    subprocess.run([exe, "new", "--no-bip39-passphrase", "-s", "-f", "-o", str(path)], check=True, capture_output=True)


class Split(Policy):
    """Test policy: W1 sampler side on pa, decode side on pb (two sub-jobs)."""
    name = "split"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        assign = {n: ("pb" if n in ("8", "9") else "pa") for n in dag.compute_nodes()}
        return build_plan(self.name, dag, P, state, assign)


@pytest.fixture(scope="module")
def chain(tmp_path_factory):
    d = tmp_path_factory.mktemp("keys")
    names = ["orchestrator", "requester", "pa", "pb", "va", "vb"]
    keys = {"admin": str(Path.home() / ".config/solana/id.json")}
    for n in names:
        keygen(d / f"{n}.json")
        keys[n] = str(d / f"{n}.json")
    (d / "keys.json").write_text(json.dumps(keys))
    relay = start_relay(URL, d / "keys.json")
    pk = relay.call("pubkeys")["pubkeys"]
    cfg = dict(orchestrator=pk["orchestrator"], drawDelay=2, execTimeout=40, disputeTimeout=150,
               verifiers=[pk["va"], pk["vb"]])
    relay.call("init", **{**cfg, "sampleProb": 0})
    relay.call("setup_node", node="orchestrator")
    relay.call("setup_node", node="requester", tokens=10**13)
    for p in ("pa", "pb"):
        relay.call("setup_node", node=p, tokens=10**12, bond=10**11)
    for v in ("va", "vb"):
        relay.call("setup_node", node=v)
    yield relay, cfg
    relay.close()


def providers():
    return synth.pool([("pa", "o1", "fast", 24), ("pb", "o2", "fast", 24), ("va", "o3", "fast", 24, {"can_provide": False}),
                       ("vb", "o4", "fast", 24, {"can_provide": False})])


def tok(relay, node):
    return int(relay.call("token_balance", node=node)["amount"])


def test_two_subjob_w1_through_coordinator_create_to_release(chain, tmp_path):
    relay, cfg = chain
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    prov = providers()
    fakes = {p.id: FakeComfy(tmp_path / p.id) for p in prov}
    try:
        workers = [Worker(p, fakes[p.id].url, fakes[p.id].handoff_ep) for p in prov]
        esc = RelayEscrow(relay, units=UNITS, id_base=int.from_bytes(os.urandom(4), "little") * 1000)
        co = Coordinator(workers, Split(), synth.state("local", prov), log=EventLog(tmp_path / "ev.jsonl"),
                         escrow=esc, poll_s=0.01, job_timeout_s=120)
        before = {p: tok(relay, p) for p in ("pa", "pb")}
        rec = co.run_job("job-w1-chain", workloads.instantiate("W1", "x", 1, "job-w1-chain"), "W1")
        assert rec.status == "done" and rec.plan.K == 2
        ops = [c[0] for c in esc.calls]
        for op in ("create_job", "accept_job", "commit_result", "draw_sample", "release"):
            assert ops.count(op) == 2, (op, ops)
        for sj in rec.plan.subjobs:
            j = relay.call("get_job", job_id=esc.ids[("job-w1-chain", sj.id)])["job"]
            assert j["state"] == "closedPaid" and j["settled"]
            assert tok(relay, sj.provider) - before[sj.provider] == esc.amount(sj.payment)
    finally:
        for f in fakes.values():
            f.stop()
        memcap.reset()


def test_fraud_upstream_slash_pay_downstream_and_compensate_once(chain):
    relay, cfg = chain
    relay.call("init", **{**cfg, "sampleProb": 1})        # every sub-job is verified
    try:
        prov = providers()
        st = synth.state("local", prov)
        dag = DAG.from_api(workloads.instantiate("W1", "x", 2, "job-fraud"), "W1")
        plan = Split().place(dag, prov, st)
        assert plan.feasible and plan.K == 2
        up, down = plan.subjobs
        assert up.downstream == [down.id] and up.bond >= down.payment     # D6 floor
        verdict = lambda job, sj, v, rnd: "fail" if sj.id == up.id else "pass"   # noqa: E731
        esc = RelayEscrow(relay, units=UNITS, id_base=int.from_bytes(os.urandom(4), "little") * 1000 + 500,
                          verdict=verdict, second_verifier=lambda job, sj, first: "vb" if first == "va" else "va")
        for sj in plan.subjobs:
            sj.verifier = "va"
            esc.create("job-fraud", sj)
            esc.accept("job-fraud", sj)
            esc.commit("job-fraud", sj, f"{hash(sj.id) & (2**256 - 1):064x}")
        r0, t0 = tok(relay, "requester"), int(relay.call("treasury_balance")["amount"])
        p_down0 = tok(relay, down.provider)
        out = esc.settle_workflow("job-fraud", plan)
        assert out == {up.id: "slashed", down.id: "released"}
        comp = esc.amount(down.payment)
        # requester: P of the slashed sub-job back, plus the compensation for the downstream re-run
        # (fees for verification of the slashed job go to the verifiers)
        assert tok(relay, "requester") - r0 == esc.amount(up.payment) + comp
        assert tok(relay, down.provider) - p_down0 == esc.amount(down.payment)        # honest one paid
        assert int(relay.call("treasury_balance")["amount"]) - t0 == esc.amount(up.bond) - comp
        c = relay.call("get_compensation", job_id=esc.ids[("job-fraud", up.id)])["compensation"]
        assert int(c["amount"]) == comp
        with pytest.raises(RelayError):
            esc.compensate("job-fraud", up, down.payment)                            # once only
    finally:
        relay.call("init", **{**cfg, "sampleProb": 0})
