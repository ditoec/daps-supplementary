"""Partitioning, plans and the hard constraints shared by every placement policy (runbook 3.5).

* **Placement units**: compute nodes joined by co-location edges (dag.colocation_groups), with
  cycles in the unit graph merged, so that every unit can be one piece of one sub-job.
* **Sub-jobs**: after placement, the nodes on one provider are cut into sub-jobs by "level": a
  node's level is the largest level of its predecessors, plus one where the predecessor sits on
  another provider. (provider, level) is a sub-job; every hand-off goes to a strictly higher
  level, so the sub-job graph is acyclic and each sub-job is one sub-workflow.
* **Estimator**: list-schedule timing with provider ready times, model residency with LRU eviction
  under the memory cap (term b), per-link transfer (term c).
* **Hard constraints** (checked on every plan, any policy): VRAM; a calibrated verifier pair for
  every sub-job; no verifier owns any sub-job of the same workflow (C5 A4); the bond floor
  B_j ≥ Σ_{d ∈ desc(j)} P_d (C5 Equation D6). A plan that breaks one is returned with
  ``feasible = False`` and the reasons; it is never silently "fixed".
"""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass, field

from .dag import DAG
from .model import Provider, State
from .sizes import edge_bytes


# ---------------------------------------------------------------- units
def placement_units(dag: DAG, whole: bool = False) -> list[frozenset[str]]:
    """Units of placement in topological order. ``whole``: one unit (no partitioning)."""
    order = {n: i for i, n in enumerate(dag.topo_order())}
    if whole:
        return [frozenset(dag.compute_nodes())]
    groups = [set(g) for g in dag.colocation_groups()]
    while True:  # merge strongly connected components of the unit graph
        idx = {n: i for i, g in enumerate(groups) for n in g}
        succ = {i: set() for i in range(len(groups))}
        for e in dag.edges:
            if e.src in idx and e.dst in idx and idx[e.src] != idx[e.dst]:
                succ[idx[e.src]].add(idx[e.dst])
        comp = _scc(succ)
        if all(len(c) == 1 for c in comp):
            break
        groups = [set().union(*(groups[i] for i in c)) for c in comp]
    return sorted((frozenset(g) for g in groups), key=lambda g: min(order[n] for n in g))


def _scc(succ: dict[int, set[int]]) -> list[list[int]]:
    index, low, stack, on, out, counter = {}, {}, [], set(), [], [0]

    def visit(v):
        index[v] = low[v] = counter[0]
        counter[0] += 1
        stack.append(v)
        on.add(v)
        for w in succ[v]:
            if w not in index:
                visit(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            c = []
            while True:
                w = stack.pop()
                on.discard(w)
                c.append(w)
                if w == v:
                    break
            out.append(c)

    for v in succ:
        if v not in index:
            visit(v)
    return out


def unit_edges(dag: DAG, units: list[frozenset[str]], sizes: dict) -> dict[tuple[int, int], int]:
    """(unit a, unit b) -> bytes sent (transferable edges between units, each output counted once
    per destination unit)."""
    idx = {n: i for i, u in enumerate(units) for n in u}
    seen, out = set(), {}
    for e in dag.edges:
        if e.src in idx and e.dst in idx and idx[e.src] != idx[e.dst] and not e.colocate:
            key = (e.src, e.slot, idx[e.dst])
            if key in seen:
                continue
            seen.add(key)
            out[(idx[e.src], idx[e.dst])] = out.get((idx[e.src], idx[e.dst]), 0) + int(sizes[(e.src, e.slot)])
    return out


# ---------------------------------------------------------------- plan
@dataclass
class SubJobPlan:
    id: str
    provider: str
    nodes: list[str]
    start: float = 0.0
    finish: float = 0.0
    exec_s: float = 0.0
    load_s: float = 0.0
    transfer_in_s: float = 0.0
    payment: float = 0.0          # P_j
    bond: float = 0.0             # B_j
    bond_floor: float = 0.0       # Σ P_d over downstream sub-jobs (D6)
    p: float = 0.0                # sampling rate
    verify_cost: float = 0.0      # v_j
    has_sampler: bool = False
    verifier: str | None = None
    upstream: list[str] = field(default_factory=list)
    downstream: list[str] = field(default_factory=list)


@dataclass
class Plan:
    policy: str
    workflow_id: str | None
    node_assign: dict[str, str]                 # compute node -> provider
    subjobs: list[SubJobPlan] = field(default_factory=list)
    feasible: bool = True
    violations: list[str] = field(default_factory=list)
    makespan: float = 0.0                       # estimated finish - release time
    release: float = 0.0
    loads: int = 0
    evictions: int = 0
    bytes_transferred: int = 0
    expected_verification_cost: float = 0.0
    settlement_cost: float = 0.0
    expected_departure_delay_s: float = 0.0
    notes: dict = field(default_factory=dict)

    def partition_of(self) -> dict[str, str]:
        """compute node -> sub-job id, for rewrite.split."""
        return {n: sj.id for sj in self.subjobs for n in sj.nodes}

    @property
    def K(self) -> int:
        return len(self.subjobs)

    def owners(self, providers: dict[str, Provider]) -> set[str]:
        return {providers[sj.provider].owner for sj in self.subjobs}


def subjob_groups(dag: DAG, node_assign: dict[str, str]) -> list[tuple[str, int, list[str]]]:
    """(provider, level, nodes in topo order) by the level rule (module docstring)."""
    level: dict[str, int] = {}
    for n in dag.topo_order():
        if n not in node_assign:
            continue
        lv = 0
        for e in dag.pred(n):
            if e.src in node_assign:
                lv = max(lv, level[e.src] + (node_assign[e.src] != node_assign[n]))
        level[n] = lv
    groups: dict[tuple[str, int], list[str]] = OrderedDict()
    for n in dag.topo_order():
        if n in node_assign:
            groups.setdefault((node_assign[n], level[n]), []).append(n)
    # co-located nodes must share a sub-job: lift a group to the largest level among its members
    changed = True
    while changed:
        changed = False
        for e in dag.edges:
            if e.colocate and e.src in level and e.dst in level and level[e.src] != level[e.dst]:
                m = max(level[e.src], level[e.dst])
                level[e.src] = level[e.dst] = m
                changed = True
        if changed:  # re-propagate monotonicity downstream
            for n in dag.topo_order():
                if n not in level:
                    continue
                for e in dag.pred(n):
                    if e.src in level:
                        need = level[e.src] + (node_assign[e.src] != node_assign[n])
                        if level[n] < need:
                            level[n] = need
                            changed = True
            groups = OrderedDict()
            for n in dag.topo_order():
                if n in node_assign:
                    groups.setdefault((node_assign[n], level[n]), []).append(n)
    return [(p, lv, ns) for (p, lv), ns in groups.items()]


# ---------------------------------------------------------------- residency
def lru_load(res: OrderedDict, need: dict[str, float], act_gb: float, cap_gb: float) -> tuple[list[str], int]:
    """Make the models ``need`` (file -> GB) resident in ``res`` (LRU order, oldest first) under
    ``cap_gb`` with ``act_gb`` of working memory: evict least recently used models the node does
    not need until the new one fits. Returns (files loaded, number of evictions). Shared by the
    policies' estimator and the simulator, so both apply the same rule."""
    loaded, evs = [], 0
    for f, gb in need.items():
        if f in res:
            res.move_to_end(f)
            continue
        while sum(res.values()) + gb + act_gb > cap_gb + 1e-9 and any(k not in need for k in res):
            victim = next(k for k in res if k not in need)
            del res[victim]
            evs += 1
        res[f] = gb
        loaded.append(f)
    return loaded, evs


# ---------------------------------------------------------------- estimator
class Estimator:
    """Timing of a growing placement: per node, start = max(provider free, inputs arrived);
    loads of models not resident (LRU eviction under the cap); exec from the profiles."""

    def __init__(self, dag: DAG, providers: dict[str, Provider], state: State, *,
                 use_residency: bool = True, use_links: bool = True, release: float | None = None):
        self.dag, self.P, self.state = dag, providers, state.copy()
        self.prof, self.links = state.profiles, state.links
        self.use_residency, self.use_links = use_residency, use_links
        self.release = state.now if release is None else release
        nominal = edge_bytes(dag)
        self.sizes = {(e.src, e.slot): self.prof.out_bytes(dag, e.src, e.slot, nominal)
                      for e in dag.edges if not e.colocate and not dag.nodes[e.src].replicable}
        self.finish: dict[str, float] = {}
        self.start: dict[str, float] = {}
        self.where: dict[str, str] = {}
        self.loads = self.evictions = self.bytes = 0
        if not use_links:
            ids = list(providers)
            self.mean_link = state.links.mean(ids)

    # memory -------------------------------------------------------------
    def models_of(self, nid: str) -> dict[str, float]:
        return {f: self.prof.model_gb(f) for _, f in self.dag.model_files_of(nid)}

    def need_gb(self, nid: str, device: str) -> float:
        return sum(self.models_of(nid).values()) + self.prof.act_gb(self.dag, nid, device)

    def fits(self, unit, pid: str) -> bool:
        p = self.P[pid]
        return all(self.need_gb(n, p.device) <= p.mem_cap_gb + 1e-9 for n in unit)

    def _load(self, nid: str, pid: str, res: OrderedDict, commit: bool) -> tuple[float, int, int]:
        p = self.P[pid]
        loaded, evs = lru_load(res, self.models_of(nid), self.prof.act_gb(self.dag, nid, p.device), p.mem_cap_gb)
        return sum(self.prof.load_s(f, p.device) for f in loaded), len(loaded), evs

    # timing -------------------------------------------------------------
    def transfer_s(self, a: str, b: str, nbytes: int) -> float:
        if a == b:
            return 0.0
        if not self.use_links:
            mbps, rtt = self.mean_link
            return rtt / 2000.0 + (nbytes * 8 / (mbps * 1e6) if mbps else 0.0)
        return self.links.transfer_s(a, b, nbytes)

    def ready_s(self, nid: str, pid: str) -> tuple[float, float]:
        """(time all inputs are on pid, transfer time spent)"""
        ready, tx = self.release, 0.0
        seen = set()
        for e in self.dag.pred(nid):
            if e.src not in self.finish:
                continue
            arrive = self.finish[e.src]
            if self.where[e.src] != pid and (e.src, e.slot) not in seen:
                seen.add((e.src, e.slot))
                d = self.transfer_s(self.where[e.src], pid, self.sizes[(e.src, e.slot)])
                arrive += d
                tx += d
            ready = max(ready, arrive)
        return ready, tx

    def try_unit(self, unit, pid: str, commit: bool = False) -> dict:
        """Place a unit's nodes (topo order) on pid. Returns start, finish and the term values."""
        p = self.P[pid]
        res = self.state.resident_of(pid) if commit else OrderedDict(self.state.resident_of(pid))
        free = self.state.free_at(pid)
        start = None
        t = free
        exec_s = load_s = tx_s = 0.0
        loads = evs = 0
        tmp_finish, tmp_start = {}, {}
        for n in [x for x in self.dag.topo_order() if x in unit]:
            # inputs from nodes of this unit placed in this same call
            ready, tx = self.ready_s(n, pid)
            for e in self.dag.pred(n):
                if e.src in tmp_finish:
                    ready = max(ready, tmp_finish[e.src])
            ld, l, ev = self._load(n, pid, res, commit) if self.use_residency or commit else (0.0, 0, 0)
            if not self.use_residency and not commit:
                ld = sum(self.prof.load_s(f, p.device) for f in self.models_of(n))  # always cold
            s = max(t, ready)
            start = s if start is None else start
            ex = self.prof.exec_s(self.dag, n, p.device)
            t = s + ld + ex
            tmp_finish[n] = t
            tmp_start[n] = s
            exec_s += ex
            load_s += ld
            tx_s += tx
            loads += l
            evs += ev
        if commit:
            for n, f in tmp_finish.items():
                self.finish[n] = f
                self.start[n] = tmp_start[n]
                self.where[n] = pid
            self.state.busy_until[pid] = t
            self.loads += loads
            self.evictions += evs
            for n in unit:
                for e in self.dag.pred(n):
                    if e.src in self.where and self.where[e.src] != pid and not e.colocate \
                            and not self.dag.nodes[e.src].replicable:
                        self.bytes += self.sizes[(e.src, e.slot)]
        return {"start": start, "finish": t, "exec_s": exec_s, "load_s": load_s, "transfer_s": tx_s,
                "loads": loads, "evictions": evs}


# ---------------------------------------------------------------- finalize + constraints
def build_plan(policy: str, dag: DAG, providers: dict[str, Provider], state: State, node_assign: dict[str, str],
               est: Estimator | None = None, check_verification: bool = True, notes: dict | None = None) -> Plan:
    """Sub-jobs, timing, payments, bonds, verifiers and the hard-constraint check of a placement."""
    vc = state.verification
    plan = Plan(policy, dag.workflow_id, dict(node_assign), notes=dict(notes or {}))
    missing = [n for n in dag.compute_nodes() if n not in node_assign]
    if missing:
        plan.feasible = False
        plan.violations.append(f"unplaced nodes {missing}")
        return plan
    groups = subjob_groups(dag, node_assign)
    if est is None:   # time the placement in sub-job order
        est = Estimator(dag, providers, state)
        for p, _, ns in groups:
            est.try_unit(frozenset(ns), p, commit=True)
    sj_of: dict[str, str] = {}
    for i, (p, lv, ns) in enumerate(groups):
        sj = SubJobPlan(f"s{i}", p, ns)
        sj.start = min(est.start[n] for n in ns)
        sj.finish = max(est.finish[n] for n in ns)
        sj.has_sampler = any(dag.nodes[n].is_sampler for n in ns)
        dev = providers[p].device
        sj.exec_s = sum(state.profiles.exec_s(dag, n, dev) for n in ns)
        rate = providers[p].price_per_s if providers[p].price_per_s is not None else vc.price_per_s
        sj.payment = rate * sj.exec_s
        sj.p = vc.rate(sj.has_sampler, {dag.nodes[n].class_type for n in ns})
        sj.verify_cost = vc.verify_cost(sj.payment, sj.has_sampler)
        plan.subjobs.append(sj)
        for n in ns:
            sj_of[n] = sj.id
    by_id = {s.id: s for s in plan.subjobs}
    for e in dag.edges:
        if e.src in sj_of and e.dst in sj_of and sj_of[e.src] != sj_of[e.dst]:
            a, b = by_id[sj_of[e.src]], by_id[sj_of[e.dst]]
            if b.id not in a.downstream:
                a.downstream.append(b.id)
                b.upstream.append(a.id)
    # bond floor (D6): B_j >= sum of payments of all sub-jobs downstream of j
    for sj in plan.subjobs:
        desc, stack = set(), list(sj.downstream)
        while stack:
            d = stack.pop()
            if d not in desc:
                desc.add(d)
                stack += by_id[d].downstream
        sj.bond_floor = sum(by_id[d].payment for d in desc)
        sj.bond = max(vc.base_bond, sj.bond_floor)
        if providers[sj.provider].max_bond + 1e-9 < sj.bond:
            plan.violations.append(f"bond floor: {sj.id} on {sj.provider} needs bond {sj.bond:g} > max {providers[sj.provider].max_bond:g}")
    # VRAM
    for sj in plan.subjobs:
        if not est.fits(frozenset(sj.nodes), sj.provider):
            plan.violations.append(f"VRAM: {sj.id} does not fit {sj.provider} ({providers[sj.provider].mem_cap_gb} GB)")
    # verifiers: calibrated pair + independence from every owner in the workflow (A4)
    if check_verification:
        owners = plan.owners(providers)
        for sj in plan.subjobs:
            dev = providers[sj.provider].device
            cands = [v for v in providers.values() if v.can_verify and v.available and v.owner not in owners
                     and (dev, v.device) in vc.calibrated_pairs]
            if not cands:
                plan.violations.append(f"verifier: no calibrated, independent verifier for {sj.id} ({dev})")
            else:
                sj.verifier = min(cands, key=lambda v: (state.free_at(v.id), v.id)).id
    plan.release = est.release
    plan.makespan = max(s.finish for s in plan.subjobs) - est.release
    plan.loads, plan.evictions, plan.bytes_transferred = est.loads, est.evictions, est.bytes
    plan.expected_verification_cost = sum(s.p * s.verify_cost for s in plan.subjobs)
    plan.settlement_cost = vc.settlement_fee * len(plan.subjobs)
    plan.feasible = not plan.violations
    return plan
