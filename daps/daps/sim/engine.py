"""Discrete-event simulator (runbook 3.10), on the same policy code, profiles and links.

What it models, per provider: a FIFO queue of sub-jobs, model residency with LRU eviction under
the memory cap (the rule of :func:`daps.partition.lru_load`), and availability from a trace (an
owner reclaim stops the running sub-job, frees the memory and re-places its unfinished sub-jobs).
Per sub-job: load time of non-resident models, execution time from the profiles, hand-off transfer
time on the link to each downstream sub-job, the verification draw (with probability p the
verifier re-executes it, occupying the verifier), and a settlement delay after which its payment
is final. Per request: the policy is asked for a plan at arrival (``place(dag, available
providers, state)``); an infeasible plan means the request is not served.

Re-placement (3.6b): after δ (``VerificationConfig.replace_delay_s``) an unfinished sub-job goes to
the available provider that fits it and is free earliest; if none is available it waits for the
next return. Hand-offs it had received are re-sent from the sender's outbox (they were committed
and stored). Finished sub-jobs keep their results and their payment (C5 §6, "departure is not fraud").

Outputs are counts and times per request and per provider; evidence level ``simulator``.
"""
from __future__ import annotations

import heapq
import itertools
from collections import OrderedDict
from dataclasses import dataclass, field

import numpy as np

from ..availability import Trace
from ..dag import DAG
from ..model import Provider, State
from ..partition import Estimator, Plan, lru_load


@dataclass
class Request:
    id: str
    t: float
    dag: DAG


@dataclass
class _Sub:
    rid: str
    id: str
    nodes: list[str]
    provider: str
    upstream: set
    downstream: list
    has_sampler: bool
    p: float
    pending: set = field(default_factory=set)      # upstream sub-jobs whose hand-off has not arrived
    state: str = "waiting"                         # waiting | queued | running | done
    start: float | None = None
    finish: float | None = None
    attempts: int = 0
    lost_s: float = 0.0
    settled: float | None = None


@dataclass
class _Prov:
    p: Provider
    queue: list = field(default_factory=list)
    running: _Sub | None = None
    run_until: float = 0.0
    resident: OrderedDict = field(default_factory=OrderedDict)
    available: bool = True
    busy_s: float = 0.0
    verify_s: float = 0.0
    run_token: int = 0


class Simulator:
    """``Simulator(providers, state, policy, trace=..., settle_delay_s=..., seed=...).run(requests)``"""

    def __init__(self, providers: list[Provider], state: State, policy, *, trace: Trace | None = None,
                 settle_delay_s: float = 0.0, seed: int = 0, verify: bool = True):
        self.P = {p.id: _Prov(p) for p in providers}
        self.state, self.policy, self.trace = state, policy, trace
        self.settle_delay, self.verify = settle_delay_s, verify
        self.rng = np.random.default_rng(seed)
        self.q: list = []
        self.seq = itertools.count()
        self.subs: dict[tuple[str, str], _Sub] = {}
        self.req: dict[str, dict] = {}
        self.dags: dict[str, DAG] = {}
        self.plans: dict[str, Plan] = {}
        self.stats = {"loads": 0, "evictions": 0, "bytes": 0, "work_lost_s": 0.0, "replacements": 0,
                      "verifications": 0, "unserved": 0, "reclaims": 0, "load_s": 0.0}
        self.waiting_replace: list[_Sub] = []
        self.now = 0.0
        self._size_cache: dict = {}

    # ------------------------------------------------------------------ events
    def _push(self, t, kind, *args):
        heapq.heappush(self.q, (t, next(self.seq), kind, args))

    def run(self, requests: list[Request], until: float | None = None) -> dict:
        for r in requests:
            self._push(r.t, "arrive", r)
        if self.trace is not None:
            for e in self.trace.events():
                if e.provider in self.P:
                    self._push(e.t, e.kind, e.provider)
        while self.q:
            t, _, kind, args = heapq.heappop(self.q)
            if until is not None and t > until:
                break
            self.now = t
            getattr(self, f"_on_{kind}")(*args)
        return self.results()

    # ------------------------------------------------------------------ requests
    def _sync_state(self) -> State:
        st = self.state.copy()
        st.now = self.now
        st.busy_until = {pid: self._free_at(pid) for pid in self.P}
        st.resident = {pid: OrderedDict(pr.resident) for pid, pr in self.P.items()}
        return st

    def _free_at(self, pid: str) -> float:
        pr = self.P[pid]
        t = max(self.now, pr.run_until if pr.running else self.now)
        for s in pr.queue:
            t += self._duration_estimate(s, pid)
        return t

    def _duration_estimate(self, s: _Sub, pid: str) -> float:
        dag, dev = self.dags[s.rid], self.P[pid].p.device
        return sum(self.state.profiles.exec_s(dag, n, dev) for n in s.nodes)

    def _on_arrive(self, r: Request):
        self.dags[r.id] = r.dag
        avail = [pr.p for pr in self.P.values() if pr.available and pr.p.available]
        self.req[r.id] = {"arrival": r.t, "complete": None, "settled": None, "served": False, "K": 0,
                          "workflow_id": r.dag.workflow_id}
        if not avail:
            self.stats["unserved"] += 1
            return
        plan = self.policy.place(r.dag, avail, self._sync_state())
        self.plans[r.id] = plan
        if not plan.feasible:
            self.stats["unserved"] += 1
            self.req[r.id]["reason"] = plan.violations
            return
        self.req[r.id]["K"] = plan.K
        for sj in plan.subjobs:
            s = _Sub(r.id, sj.id, list(sj.nodes), sj.provider, set(sj.upstream), list(sj.downstream),
                     sj.has_sampler, sj.p, pending=set(sj.upstream))
            self.subs[(r.id, sj.id)] = s
            self.req[r.id].setdefault("verifier", {})[sj.id] = sj.verifier
        for sj in plan.subjobs:
            s = self.subs[(r.id, sj.id)]
            self._enqueue(s, s.provider)

    def _enqueue(self, s: _Sub, pid: str):
        s.provider, s.state = pid, "queued"
        self.P[pid].queue.append(s)
        self._try_start(pid)

    # ------------------------------------------------------------------ execution
    def _try_start(self, pid: str):
        pr = self.P[pid]
        if pr.running is not None or not pr.available:
            return
        for i, s in enumerate(pr.queue):
            if not s.pending:
                pr.queue.pop(i)
                self._start(pr, s)
                return

    def _start(self, pr: _Prov, s: _Sub):
        dag, dev = self.dags[s.rid], pr.p.device
        prof = self.state.profiles
        dur = 0.0
        for n in [x for x in dag.topo_order() if x in s.nodes]:
            need = {f: prof.model_gb(f) for _, f in dag.model_files_of(n)}
            loaded, ev = lru_load(pr.resident, need, prof.act_gb(dag, n, dev), pr.p.mem_cap_gb)
            ld = sum(prof.load_s(f, dev) for f in loaded)
            dur += ld + prof.exec_s(dag, n, dev)
            self.stats["loads"] += len(loaded)
            self.stats["load_s"] += ld
            self.stats["evictions"] += ev
        s.state, s.start, s.attempts = "running", self.now, s.attempts + 1
        pr.running, pr.run_until = s, self.now + dur
        pr.run_token += 1
        self._push(self.now + dur, "finish", pr.p.id, pr.run_token)

    def _on_finish(self, pid: str, token: int):
        pr = self.P[pid]
        if pr.running is None or token != pr.run_token:
            return  # stale: the run was stopped by a reclaim
        s = pr.running
        pr.busy_s += self.now - s.start
        pr.running = None
        s.state, s.finish = "done", self.now
        dag = self.dags[s.rid]
        for d in s.downstream:
            ds = self.subs[(s.rid, d)]
            nbytes = self._handoff_bytes(dag, s, ds)
            self.stats["bytes"] += nbytes
            delay = self.state.links.transfer_s(pid, ds.provider, nbytes)
            self._push(self.now + delay, "handoff", s.rid, s.id, d)
        self._verify_and_settle(s)
        self._check_complete(s.rid)
        self._try_start(pid)

    def _handoff_bytes(self, dag: DAG, a: _Sub, b: _Sub) -> int:
        sizes = self._sizes(dag)
        seen, tot = set(), 0
        for e in dag.edges:
            if e.src in a.nodes and e.dst in b.nodes and not e.colocate and (e.src, e.slot) not in seen:
                seen.add((e.src, e.slot))
                tot += sizes[(e.src, e.slot)]
        return tot

    def _sizes(self, dag: DAG) -> dict:
        key = id(dag)
        if key not in self._size_cache:
            self._size_cache[key] = Estimator(dag, {pid: pr.p for pid, pr in self.P.items()}, self.state).sizes
        return self._size_cache[key]

    def _on_handoff(self, rid: str, src: str, dst: str):
        s = self.subs[(rid, dst)]
        s.pending.discard(src)
        if s.state == "queued":
            self._try_start(s.provider)

    # ------------------------------------------------------------------ verification and settlement
    def _verify_and_settle(self, s: _Sub):
        vc = self.state.verification
        t_ready = self.now
        verifier = self.req[s.rid].get("verifier", {}).get(s.id)
        if self.verify and verifier and self.rng.random() < s.p:
            vp = self.P[verifier]
            dag = self.dags[s.rid]
            ex = sum(self.state.profiles.exec_s(dag, n, vp.p.device) for n in s.nodes)
            dur = (vc.k + vc.c0) * ex / vc.T if s.has_sampler else vc.rho * ex
            start = max(self.now, getattr(vp, "verify_free", 0.0))
            vp.verify_free = start + dur
            vp.verify_s += dur
            t_ready = start + dur
            self.stats["verifications"] += 1
        self._push(t_ready + self.settle_delay, "settle", s.rid, s.id)

    def _on_settle(self, rid: str, sid: str):
        self.subs[(rid, sid)].settled = self.now
        if all(x.settled is not None for (r, _), x in self.subs.items() if r == rid):
            self.req[rid]["settled"] = self.now

    def _check_complete(self, rid: str):
        if all(x.state == "done" for (r, _), x in self.subs.items() if r == rid):
            self.req[rid]["complete"] = self.now
            self.req[rid]["served"] = True

    # ------------------------------------------------------------------ availability
    def _on_reclaim(self, pid: str):
        pr = self.P[pid]
        if not pr.available:
            return
        self.stats["reclaims"] += 1
        pr.available = False
        pr.resident.clear()                      # the owner needs the memory: the worker frees it
        lost = []
        if pr.running is not None:
            s = pr.running
            s.lost_s += self.now - s.start
            pr.busy_s += self.now - s.start
            self.stats["work_lost_s"] += self.now - s.start
            pr.running = None
            pr.run_token += 1                    # its pending finish event is now stale
            lost.append(s)
        lost += pr.queue
        pr.queue = []
        for s in lost:
            s.state = "waiting"
            self._push(self.now + self.state.verification.replace_delay_s, "replace", s.rid, s.id)

    def _on_return(self, pid: str):
        self.P[pid].available = True
        waiting, self.waiting_replace = self.waiting_replace, []
        for s in waiting:
            self._on_replace(s.rid, s.id)
        self._try_start(pid)

    def _on_replace(self, rid: str, sid: str):
        s = self.subs[(rid, sid)]
        dag = self.dags[rid]
        est = Estimator(dag, {pid: pr.p for pid, pr in self.P.items()}, self._sync_state())
        cands = [pid for pid, pr in self.P.items() if pr.available and pr.p.placeable
                 and est.fits(frozenset(s.nodes), pid)]
        if not cands:
            self.waiting_replace.append(s)
            return
        pid = min(cands, key=lambda x: (self._free_at(x), x))
        self.stats["replacements"] += 1
        # hand-offs already received are re-sent from the senders' outboxes
        resend = [u for u in s.upstream if u not in s.pending]
        s.pending = set(s.pending)
        for u in resend:
            us = self.subs[(rid, u)]
            nbytes = self._handoff_bytes(dag, us, s)
            s.pending.add(u)
            self.stats["bytes"] += nbytes
            self._push(self.now + self.state.links.transfer_s(us.provider, pid, nbytes), "handoff", rid, u, sid)
        self._enqueue(s, pid)

    # ------------------------------------------------------------------ results
    def results(self, latency_bound_s: float | None = None) -> dict:
        reqs = []
        for rid, r in self.req.items():
            lat = None if r["complete"] is None else r["complete"] - r["arrival"]
            reqs.append({"id": rid, **{k: v for k, v in r.items() if k != "verifier"}, "latency": lat,
                         "within_bound": (lat is not None and latency_bound_s is not None and lat <= latency_bound_s)})
        prov = {pid: {"busy_s": pr.busy_s, "verify_s": pr.verify_s} for pid, pr in self.P.items()}
        subs = [{"request": s.rid, "id": s.id, "provider": s.provider, "start": s.start, "finish": s.finish,
                 "attempts": s.attempts, "lost_s": s.lost_s, "settled": s.settled} for s in self.subs.values()]
        return {"evidence_level": "simulator", "requests": reqs, "providers": prov, "subjobs": subs,
                **self.stats}


def poisson_arrivals(rng: np.random.Generator, rate_per_s: float, horizon_s: float) -> list[float]:
    """Arrival times of a Poisson process (seeded; also used by the coordinator's load generator)."""
    t, out = 0.0, []
    while True:
        t += rng.exponential(1.0 / rate_per_s)
        if t > horizon_s:
            return out
        out.append(t)
