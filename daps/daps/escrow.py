"""Per-sub-job escrow for the coordinator (runbook 3.8).

One sub-job is one escrow job (C5 A3). Two backends with the same interface:

* :class:`RecordingEscrow`: no chain, records the calls (unit tests);
* :class:`RelayEscrow`: drives the ESJ ``orchestrator.relay.Relay`` (the JSON-lines transaction relay,
  unchanged) against the private DAPS fork of ``trajescrow`` in ``daps/program/``, on a local validator.
  Devnet uses the same code with ``url="devnet"`` and is run only by the operator.

Interface:

    create(job, sj)              escrow funded with P_j, bond B_j ≥ the D6 floor (checked before placement)
    commit(job, sj, root)        the provider's Merkle root (hand-off digests + trajectory roots)
    release(job, sj)             honest sub-job paid (also after another sub-job's fraud, C5 §6 ii)
    refund(job, sj, reason)      timeout refund when a provider left before committing (§6, departure)
    slash(job, sj)               confirmed fraud; ``compensate`` then pays the requester from the bond
    settle(job, sj, verdicts)    draw, verification rounds if sampled, then release / slash / refund
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class RecordingEscrow:
    """No chain: records the calls in order, with the amounts, so tests can check the payment rules."""
    calls: list = field(default_factory=list)

    def create(self, job_id: str, sj) -> None:
        if sj.bond + 1e-12 < sj.bond_floor:
            raise ValueError(f"{sj.id}: bond {sj.bond} below the D6 floor {sj.bond_floor}")
        self.calls.append(("create", job_id, sj.id, sj.payment, sj.bond))

    def commit(self, job_id: str, sj, root: str) -> None:
        self.calls.append(("commit", job_id, sj.id, root))

    def release(self, job_id: str, sj) -> None:
        self.calls.append(("release", job_id, sj.id, sj.payment))

    def refund(self, job_id: str, sj, reason: str) -> None:
        self.calls.append(("refund", job_id, sj.id, reason))

    def slash(self, job_id: str, sj) -> None:
        self.calls.append(("slash", job_id, sj.id, sj.bond))

    def accept(self, job_id: str, sj) -> None:
        self.calls.append(("accept", job_id, sj.id, sj.provider))

    def settle(self, job_id: str, sj, verdicts=None) -> str:
        self.release(job_id, sj)
        return "released"

    def ops(self, job_id: str | None = None) -> list[tuple]:
        return [c for c in self.calls if job_id is None or c[1] == job_id]

    def dump(self, path) -> None:
        """escrow.jsonl for the run folder: one call per line, [op, job_id, subjob, ...]."""
        _dump(self.calls, path)


def _dump(calls, path) -> None:
    import json
    from pathlib import Path

    with Path(path).open("a") as f:
        for c in calls:
            f.write(json.dumps(list(c), default=str) + "\n")


# ---------------------------------------------------------------- the relay backend
class RelayEscrow:
    """Per-sub-job escrow through ``orchestrator.relay.Relay`` and the DAPS program fork.

    ``relay``: a Relay started with ``program_dir=daps/program`` (see :func:`start_relay`); signer names
    are the relay's: ``requester`` for the requester, the provider ids for providers, ``orchestrator``
    for draws and settlement cranks. ``units``: tokens per money unit of the plan (P_j, B_j are floats).
    ``id_base``: escrow job ids are ``id_base + k`` for the k-th sub-job created (u64 on chain).

    Verification: when a sub-job is sampled, ``verdict(job_id, sj, verifier, round)`` gives the verdict
    (pass / fail / inconclusive) of the verifier the plan chose; in the testbed this calls the per-node
    check or the ESJ sampler check, in tests a stand-in. Verdicts are committed before they are revealed,
    as in ESJ (the commitment is the SHA-256 of the verdict string and the sub-job id).
    """

    def __init__(self, relay, requester: str = "requester", orchestrator: str = "orchestrator",
                 units: float = 1_000_000, id_base: int = 0, verdict=None, second_verifier=None):
        self.relay, self.req, self.orch = relay, requester, orchestrator
        self.units, self.next_id = units, id_base
        self.verdict = verdict or (lambda job_id, sj, v, rnd: "pass")
        self.second_verifier = second_verifier or (lambda job_id, sj, first: None)
        self.ids: dict[tuple[str, str], int] = {}
        self.calls: list = []

    def _tx(self, op: str, signer: str, job_key: tuple[str, str], **a) -> dict:
        r = self.relay.call(op, signer, job_id=self.ids[job_key], **a)
        rec = r.get("rec", {}) or {}
        self.calls.append((op, job_key[0], job_key[1], {"state": r.get("job", {}).get("state"), "sig": rec.get("sig"),
                                                        "cu": rec.get("cu"), "fee": rec.get("fee"),
                                                        "ms_confirmed": rec.get("ms_confirmed")}))
        return r.get("job", {})

    def dump(self, path) -> None:
        """escrow.jsonl: [op, job_id, subjob, {state, sig, cu, fee, ms_confirmed}] per transaction."""
        _dump(self.calls, path)

    def amount(self, x: float) -> int:
        return int(round(x * self.units))

    def create(self, job_id: str, sj) -> None:
        if sj.bond + 1e-12 < sj.bond_floor:
            raise ValueError(f"{sj.id}: bond {sj.bond} below the D6 floor {sj.bond_floor}")
        key = (job_id, sj.id)
        self.next_id += 1
        self.ids[key] = self.next_id
        self._tx("create_job", self.req, key, payment=self.amount(sj.payment),
                 verifier_fee=self.amount(sj.p * sj.verify_cost), bond=self.amount(sj.bond))

    def accept(self, job_id: str, sj) -> None:
        self._tx("accept_job", sj.provider, (job_id, sj.id))

    def commit(self, job_id: str, sj, root: str, output_digest: str | None = None) -> None:
        self._tx("commit_result", sj.provider, (job_id, sj.id), merkle_root=root,
                 output_digest=output_digest or root)

    def _round(self, job_id, sj, op, verifier, rnd):
        import hashlib
        v = self.verdict(job_id, sj, verifier, rnd)
        c = hashlib.sha256(f"{v}|{job_id}|{sj.id}|{rnd}".encode()).hexdigest()
        self._tx(op, verifier, (job_id, sj.id), commitment=c)
        return self._tx(op, verifier, (job_id, sj.id), verdict=v)

    def settle(self, job_id: str, sj, verdicts=None) -> str:
        """Draw; if sampled, verifier rounds (escalation on fail or inconclusive); then the paying
        transaction. Returns released | slashed | refunded."""
        key = (job_id, sj.id)
        j = self._tx("draw_sample", self.orch, key)
        if j.get("sampled"):
            j = self._round(job_id, sj, "submit_verdict", sj.verifier, 1)
            if j.get("state") != "closedPaid":
                self._tx("escalate", self.orch, key)
                v2 = self.second_verifier(job_id, sj, sj.verifier)
                j = self._round(job_id, sj, "final_verdict", v2, 2)
        if j.get("state") == "closedPaid":
            self._tx("release", self.orch, key)
            return "released"
        if j.get("state") == "closedRefunded" and j.get("slashed"):
            self._tx("slash", self.orch, key)
            return "slashed"
        self._tx("refund", self.orch, key)
        return "refunded"

    def release(self, job_id: str, sj) -> None:
        self.settle(job_id, sj)

    def refund(self, job_id: str, sj, reason: str) -> None:
        self._tx("timeout_refund", self.orch, (job_id, sj.id))

    def compensate(self, job_id: str, slashed_sj, amount: float) -> None:
        """C5 §6 (iv): treasury -> requester, at most the slashed bond, once."""
        self._tx("compensate", self.orch, (job_id, slashed_sj.id), amount=self.amount(amount))

    def settle_workflow(self, job_id: str, plan) -> dict:
        """The §6 settlement rule over a whole plan: settle every sub-job; for each slashed one,
        compensate the requester with Σ P_d over its downstream sub-jobs (paid twice after the re-run)."""
        from .theory import descendants

        out = {sj.id: self.settle(job_id, sj) for sj in plan.subjobs}
        down = {sj.id: sj.downstream for sj in plan.subjobs}
        pay = {sj.id: sj.payment for sj in plan.subjobs}
        for sj in plan.subjobs:
            if out[sj.id] == "slashed":
                amt = sum(pay[d] for d in descendants(down, sj.id))
                if amt > 0:
                    self.compensate(job_id, sj, amt)
        return out


def start_relay(url: str, keys_json, program_dir=None):
    """The ESJ relay process, pointed at the DAPS fork (its IDL and client) instead of the artifact."""
    from pathlib import Path

    from orchestrator.relay import Relay

    from . import paths

    return Relay(url, keys_json, program_dir=Path(program_dir) if program_dir else paths.DAPS_ROOT / "program")
