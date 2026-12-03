"""Coordinator (runbook 3.6): parse → plan (policy) → rewrite into sub-workflows → one escrow job
per sub-job → dispatch over the ComfyUI HTTP API → collect digests and Merkle roots → settle;
re-placement of reclaimed sub-jobs (3.6b); an event log in the format of the ESJ
``orchestrator/events.py`` (it *is* that EventLog).

Dispatch is coordinator-driven: a sub-job is sent to its worker when every upstream sub-job has
finished, with the sub-workflow rewritten at that moment (so hand-offs go to the receiver's
current hand-off endpoint) and each ``DapsRecv`` given the digest its sender reported (the
committed digest: a mismatch fails the sub-job). Every sub-workflow is checked against the node
allowlist before it leaves the coordinator; workers check again (``daps.workerproxy``).

Owner reclaim: ``reclaim(provider)`` is called by the worker's reclaim hook (trace-driven or the
real ``spark_run.py`` stop). The worker yields (``/interrupt``, ``/free``), its unfinished
sub-jobs are re-placed on the available worker that fits and is free earliest, and hand-offs they
had received are re-sent from the senders' outboxes. If no worker can take a sub-job before the
job's deadline, it times out to a refund. Finished sub-jobs keep their result and are released.
"""
from __future__ import annotations

import copy
import time
from dataclasses import dataclass, field

from orchestrator.events import EventLog

from . import handoff
from .comfyclient import ComfyClient, ComfyError
from .dag import DAG, WorkflowError
from .escrow import RecordingEscrow
from .model import Provider, State
from .partition import Estimator, Plan
from .rewrite import RECV, NotAllowlisted, check_allowlist, split


class Refused(Exception):
    """The coordinator refuses a job (non-allowlisted node, unparsable or infeasible)."""


@dataclass
class Worker:
    provider: Provider
    url: str               # the worker's ComfyUI API (through its allowlist proxy)
    handoff: str           # host:port of its hand-off server (host:port/t/<token> for a remote worker)
    available: bool = True
    # Reachability (gap E5, rented pods next to the Sparks). Default: every peer can push to this worker.
    # public=False: only workers with the same ``net`` label push directly; hand-offs from any other worker
    # stay in the sender's outbox and the coordinator relays them (fetch + push) before the receiver runs.
    public: bool = True
    net: str = ""

    def client(self) -> ComfyClient:
        return ComfyClient(self.url)


@dataclass
class SubRun:
    id: str
    provider: str
    state: str = "waiting"          # waiting | running | done | failed | refunded
    prompt_id: str | None = None
    attempts: int = 0
    digests: dict = field(default_factory=dict)
    root: str | None = None
    history: dict | None = None
    error: str | None = None
    delivered_to: dict = field(default_factory=dict)   # handoff id -> provider it was pushed to
    push_plan: dict = field(default_factory=dict)      # handoff id -> receiver's provider at dispatch
    started_at: float | None = None                    # monotonic time of the current dispatch
    reclaimed_at: float | None = None                  # when its provider was last reclaimed
    lost_s: float = 0.0                                # work lost to reclaims (s of the stopped runs)
    unreachable_since: float | None = None


@dataclass
class JobRecord:
    job_id: str
    dag: DAG
    plan: Plan
    subs: dict
    deadline: float
    status: str = "planned"         # planned | running | done | failed | refunded
    images: list = field(default_factory=list)


class Coordinator:
    def __init__(self, workers: list[Worker], policy, state: State, log: EventLog | None = None,
                 escrow=None, poll_s: float = 0.05, job_timeout_s: float = 3600.0, unreachable_after_s: float = 30.0):
        self.W = {w.provider.id: w for w in workers}
        self.policy, self.state = policy, state
        self.log = log or EventLog()
        self.escrow = escrow if escrow is not None else RecordingEscrow()
        self.poll_s, self.job_timeout_s = poll_s, job_timeout_s
        # a worker that does not answer for this long is treated as reclaimed: on the Sparks this is
        # spark_run.py stopping the research container because production needs the memory
        self.unreachable_after_s = unreachable_after_s
        self.jobs: dict[str, JobRecord] = {}

    # ------------------------------------------------------------------ helpers
    def _providers(self) -> dict[str, Provider]:
        return {pid: w.provider for pid, w in self.W.items() if w.available and w.provider.available}

    def _emit(self, event: str, **f):
        return self.log.emit("offchain", event, **f)

    # ------------------------------------------------------------------ submit
    def submit(self, job_id: str, workflow: dict, workflow_id: str | None = None) -> JobRecord:
        self._emit("job_received", job_id=job_id, workflow_id=workflow_id)
        try:
            check_allowlist(workflow)
            dag = DAG.from_api(workflow, workflow_id)
        except (NotAllowlisted, WorkflowError) as e:
            self._emit("job_refused", job_id=job_id, reason=str(e))
            raise Refused(str(e)) from e
        st = self.state.copy()
        st.now = time.monotonic()
        plan = self.policy.place(dag, list(self._providers().values()), st)
        self._emit("plan", job_id=job_id, policy=plan.policy, feasible=plan.feasible, K=plan.K,
                   violations=plan.violations, assign={sj.id: sj.provider for sj in plan.subjobs},
                   est_makespan_s=plan.makespan)
        if not plan.feasible:
            raise Refused("; ".join(plan.violations))
        rec = JobRecord(job_id, dag, plan, {sj.id: SubRun(sj.id, sj.provider) for sj in plan.subjobs},
                        deadline=time.monotonic() + self.job_timeout_s)
        for sj in plan.subjobs:
            self.escrow.create(job_id, sj)
        self.jobs[job_id] = rec
        return rec

    # ------------------------------------------------------------------ dispatch
    def _direct(self, src: str, dst: str) -> bool:
        """Can provider ``src`` push a hand-off to provider ``dst`` itself (see ``Worker.public``)?"""
        d = self.W[dst]
        return d.public or (bool(d.net) and self.W[src].net == d.net)

    def _subworkflow(self, rec: JobRecord, sid: str) -> dict:
        src = rec.subs[sid].provider
        endpoints = {s: self.W[r.provider].handoff if self._direct(src, r.provider) else ""
                     for s, r in rec.subs.items()}
        caps = {s: self.W[r.provider].provider.mem_cap_gb for s, r in rec.subs.items()}
        subs = split(rec.dag, rec.plan.partition_of(), rec.job_id, endpoints=endpoints, memcap_gb=caps)
        wf = copy.deepcopy(subs[sid].workflow)
        committed = {h: d for r in rec.subs.values() for h, d in r.digests.items()}
        for node in wf.values():
            if node["class_type"] == RECV:
                node["inputs"]["expected_digest"] = committed.get(node["inputs"]["handoff_id"], "")
        check_allowlist(wf)
        return wf

    def _ready(self, rec: JobRecord, sid: str) -> bool:
        sj = next(s for s in rec.plan.subjobs if s.id == sid)
        return all(rec.subs[u].state == "done" for u in sj.upstream)

    def _resend_missing(self, rec: JobRecord, sid: str) -> None:
        """Hand-offs pushed to a provider the sub-job no longer runs on are re-sent from the
        sender's outbox (committed and stored there by DapsSend)."""
        r = rec.subs[sid]
        for up in rec.subs.values():
            for hid, dg in up.digests.items():
                if not hid.endswith(f"=>{sid}"):
                    continue
                if up.delivered_to.get(hid) == r.provider:
                    continue
                relay = up.delivered_to.get(hid) is None and not self._direct(up.provider, r.provider)
                t0 = time.monotonic()
                data = handoff.fetch(self.W[up.provider].handoff, rec.job_id, hid)
                handoff.push(self.W[r.provider].handoff, handoff.Handoff(rec.job_id, hid, "", dg, data))
                up.delivered_to[hid] = r.provider
                extra = {"relay": True, "bytes": len(data), "relay_s": time.monotonic() - t0} if relay else {}
                self._emit("handoff_resent", job_id=rec.job_id, handoff_id=hid, to=r.provider, **extra)

    def _dispatch(self, rec: JobRecord, sid: str) -> None:
        r = rec.subs[sid]
        self._resend_missing(rec, sid)
        wf = self._subworkflow(rec, sid)
        r.push_plan = {n["inputs"]["handoff_id"]: rec.subs[n["inputs"]["handoff_id"].split("=>", 1)[1]].provider
                       if n["inputs"].get("endpoint") else None      # no endpoint: relayed by _resend_missing
                       for n in wf.values() if n["class_type"] == "DapsSend"}
        sj = next(s for s in rec.plan.subjobs if s.id == sid)
        if r.attempts == 0 and hasattr(self.escrow, "accept"):
            self.escrow.accept(rec.job_id, sj)
        r.prompt_id = self.W[r.provider].client().submit(wf)
        r.state, r.attempts = "running", r.attempts + 1
        r.started_at, r.unreachable_since = time.monotonic(), None
        extra = {}
        if r.reclaimed_at is not None:
            extra["replacement_delay_s"] = r.started_at - r.reclaimed_at
            r.reclaimed_at = None
        self._emit("subjob_dispatched", job_id=rec.job_id, subjob=sid, provider=r.provider,
                   prompt_id=r.prompt_id, attempt=r.attempts, **extra)

    # ------------------------------------------------------------------ run
    def run(self, job_id: str) -> JobRecord:
        rec = self.jobs[job_id]
        rec.status = "running"
        while True:
            if all(r.state == "done" for r in rec.subs.values()):
                return self._finish(rec)
            if any(r.state == "failed" for r in rec.subs.values()):
                rec.status = "failed"
                self._emit("job_failed", job_id=job_id,
                           errors={s: r.error for s, r in rec.subs.items() if r.state == "failed"})
                return rec
            if time.monotonic() > rec.deadline:
                return self._timeout(rec)
            for sid, r in rec.subs.items():
                if r.state == "waiting" and not self.W[r.provider].available:
                    self._replace(rec, sid, quiet=True)          # a worker may have returned meanwhile
                if r.state == "waiting" and self.W[r.provider].available and self._ready(rec, sid):
                    try:
                        self._dispatch(rec, sid)
                    except (ComfyError, OSError, handoff.HandoffRejected) as e:
                        r.state, r.error = "failed", f"dispatch: {e}"
                elif r.state == "running":
                    self._poll(rec, sid)
            time.sleep(self.poll_s)

    def _poll(self, rec: JobRecord, sid: str) -> None:
        r = rec.subs[sid]
        try:
            h = self.W[r.provider].client().history(r.prompt_id)
            r.unreachable_since = None
        except (ComfyError, OSError):
            now = time.monotonic()
            r.unreachable_since = r.unreachable_since or now
            if now - r.unreachable_since >= self.unreachable_after_s:
                self.reclaim(r.provider, source="spark_run")
            return
        if not h or h.get("status", {}).get("completed") is None and h.get("status", {}).get("status_str") != "error":
            return
        if ComfyClient.ok(h):
            r.history, r.state = h, "done"
            r.digests = ComfyClient.handoff_digests(h)
            for hid in r.digests:
                r.delivered_to[hid] = r.push_plan.get(hid)
            r.root = handoff.subjob_commitment(r.digests, ComfyClient.trajectory_roots(h, {}))
            sj = next(s for s in rec.plan.subjobs if s.id == sid)
            self.escrow.commit(rec.job_id, sj, r.root)
            self._emit("subjob_done", job_id=rec.job_id, subjob=sid, provider=r.provider, root=r.root,
                       digests=r.digests)
        else:
            msgs = h.get("status", {}).get("messages", [])
            r.state, r.error = "failed", str(msgs)[-2000:]
            kind = "handoff_rejected" if "HandoffRejected" in r.error or "digest" in r.error else "subjob_failed"
            self._emit(kind, job_id=rec.job_id, subjob=sid, provider=r.provider, error=r.error[-500:])

    def _finish(self, rec: JobRecord) -> JobRecord:
        for sj in rec.plan.subjobs:
            self.escrow.settle(rec.job_id, sj)
            r = rec.subs[sj.id]
            rec.images += ComfyClient.output_images(r.history or {})
        rec.status = "done"
        self._emit("job_done", job_id=rec.job_id, K=rec.plan.K,
                   roots={s: r.root for s, r in rec.subs.items()})
        return rec

    def _timeout(self, rec: JobRecord) -> JobRecord:
        for sj in rec.plan.subjobs:
            r = rec.subs[sj.id]
            if r.state == "done":
                self.escrow.release(rec.job_id, sj)          # finished work stays paid
            else:
                r.state = "refunded"
                self.escrow.refund(rec.job_id, sj, "timeout")
        rec.status = "refunded"
        self._emit("job_timeout_refund", job_id=rec.job_id,
                   refunded=[s for s, r in rec.subs.items() if r.state == "refunded"])
        return rec

    # ------------------------------------------------------------------ owner reclaim
    def reclaim(self, provider_id: str, source: str = "trace") -> float:
        """The owner takes the card back. Returns the time-to-yield (s) the worker took to stop
        and free its memory."""
        w = self.W[provider_id]
        w.available = False
        t0 = time.monotonic()
        c = w.client()
        for call in (c.interrupt, c.free):
            try:
                call()
            except (ComfyError, OSError):
                pass
        now = time.monotonic()
        ttY = now - t0
        lost = {}
        for rec in self.jobs.values():
            if rec.status not in ("planned", "running"):
                continue
            for sid, r in rec.subs.items():
                if r.provider == provider_id and r.state == "running" and r.started_at is not None:
                    r.lost_s += t0 - r.started_at
                    lost[f"{rec.job_id}/{sid}"] = t0 - r.started_at
        self._emit("reclaimed", provider=provider_id, reclaim_source=source, time_to_yield_s=ttY,
                   work_lost_s=lost)
        for rec in self.jobs.values():
            if rec.status not in ("planned", "running"):
                continue
            for sid, r in rec.subs.items():
                if r.provider == provider_id and r.state in ("waiting", "running"):
                    r.reclaimed_at = r.reclaimed_at or now
                    r.state, r.prompt_id = "waiting", None
                    self._replace(rec, sid)
        return ttY

    def release_owner(self, provider_id: str) -> None:
        self.W[provider_id].available = True
        self._emit("returned", provider=provider_id)

    def _replace(self, rec: JobRecord, sid: str, quiet: bool = False) -> None:
        r = rec.subs[sid]
        sj = next(s for s in rec.plan.subjobs if s.id == sid)
        P = self._providers()
        est = Estimator(rec.dag, P, self.state)
        cands = [pid for pid in P if P[pid].can_provide and est.fits(frozenset(sj.nodes), pid)]
        old = r.provider
        if not cands:
            r.state = "waiting"
            if not quiet:
                self._emit("replace_pending", job_id=rec.job_id, subjob=sid, from_provider=old)
            return
        busy = {pid: sum(1 for j in self.jobs.values() for x in j.subs.values()
                         if x.provider == pid and x.state == "running") for pid in cands}
        new = min(cands, key=lambda p: (busy[p], p))
        r.provider, r.state, r.prompt_id = new, "waiting", None
        sj.provider = new
        self._emit("replaced", job_id=rec.job_id, subjob=sid, from_provider=old, to_provider=new)

    def run_job(self, job_id: str, workflow: dict, workflow_id: str | None = None) -> JobRecord:
        self.submit(job_id, workflow, workflow_id)
        return self.run(job_id)
