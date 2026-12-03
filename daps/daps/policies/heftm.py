"""P4: memory-aware HEFT with eviction, HEFTM-BL, reimplemented from

    S. Kulagina, A. Benoit, H. Meyerhenke. "Memory-aware Adaptive Scheduling of Scientific
    Workflows on Heterogeneous Architectures." CCGrid 2025. arXiv:2503.22365.

Read from the authors' camera-ready LaTeX source (public repository hu-macsy/SK-adaptive-scheduling-paper,
``camera-ready-CCGRID/main.tex``, Section "Scheduling heuristics", subsection "Memory-aware
heuristics"). In that source the procedure is given in prose (rank computation, then "Tentative
assignment of task v on p_j", Steps 1-3, then "Assignment of task v"), which the runbook calls
Algorithm 1. Each step below is marked with the paper's step.

Model (paper §Model): processor p_j has memory M_j, a communication buffer MC_j, a ready time rt_j,
channel ready times rt_{j',j}, available memory availM_j and buffer availC_j, and PD_j, the pending
data (output files c_{u,v} of tasks on p_j not yet consumed), which may be evicted into the buffer.
All processors share one bandwidth β. Task u needs m_u memory while it runs.

Mapping to DAPS (stated as such in the paper text, research plan §6):
* a task is a placement unit; its time on p_j is the profiled execution time on p_j's device
  (the paper's w_u / s_j, generalized to a per-device time);
* m_u is the unit's memory requirement, its models plus working memory: HEFTM has no notion of a
  model staying resident, which is exactly the gap DAPS's residency term addresses;
* c_{u,v} is the hand-off size in bytes and β one mean bandwidth over the providers' links;
* MC_j, which the workflows do not define, defaults to M_j (an assumption listed for Anjas).
For the ranks (bottom levels) w_u is the mean time over processors and c_{u,v} enters as c_{u,v}/β,
so both terms are times.

HEFTM-BLC (bottom level plus the largest incoming communication) is included; HEFTM-MM needs the
memDag traversal of Kayaaslan et al. and is not implemented.
"""
from __future__ import annotations

import math

from ..partition import Estimator, build_plan, placement_units, unit_edges
from .base import Policy

INF = math.inf


def bottom_levels(n, succ, wbar, c, beta, with_comm_in=False, pred=None):
    """bl(u) = w_u + max_{(u,v)} (c_uv/β + bl(v));  blc adds max_{(v,u)} c_vu/β."""
    bl = [None] * n

    def f(u):
        if bl[u] is None:
            bl[u] = wbar[u] + max((c[(u, v)] / beta + f(v) for v in succ.get(u, [])), default=0.0)
        return bl[u]

    for u in range(n):
        f(u)
    if with_comm_in:
        return [bl[u] + max((c[(v, u)] / beta for v in (pred or {}).get(u, [])), default=0.0) for u in range(n)]
    return bl


def heftm(n: int, c: dict[tuple[int, int], float], W: list[list[float]], m: list[list[float]],
          M: list[float], MC: list[float], beta: float, variant: str = "BL"):
    """HEFTM on tasks 0..n-1, processors 0..q-1. ``W[u][j]`` time, ``m[u][j]`` memory of task u on p_j,
    ``c`` file sizes (same unit as M), ``beta`` in size units per time unit.
    Returns dict(order, proc, start, finish, makespan, valid, evicted)."""
    q = len(M)
    succ, pred = {}, {}
    for (u, v) in c:
        succ.setdefault(u, []).append(v)
        pred.setdefault(v, []).append(u)
    wbar = [sum(W[u]) / q for u in range(n)]
    rank = bottom_levels(n, succ, wbar, c, beta, with_comm_in=(variant == "BLC"), pred=pred)
    # non-increasing bottom level; a task never precedes a predecessor (bl(pred) > bl(succ))
    order = sorted(range(n), key=lambda u: (-round(rank[u], 9), u))
    rt = [0.0] * q
    rtc = {(a, b): 0.0 for a in range(q) for b in range(q)}
    availM, availC = list(M), list(MC)
    PD = [dict() for _ in range(q)]   # edge -> size, pending in memory
    PB = [dict() for _ in range(q)]   # edge -> size, pending in the communication buffer
    T = [set() for _ in range(q)]
    proc, start, finish = [None] * n, [0.0] * n, [0.0] * n
    evicted_log = []

    for v in order:
        best = None
        for j in range(q):
            # Step 1: files from predecessors on p_j must still be in p_j's memory
            if any(proc[u] == j and (u, v) not in PD[j] for u in pred.get(v, [])):
                continue
            # Step 2: memory check, with eviction of the largest pending files if needed
            res = availM[j] - m[v][j] - sum(c[(u, v)] for u in pred.get(v, []) if proc[u] != j) \
                - sum(c[(v, w)] for w in succ.get(v, []))
            evict = []
            if res < 0:
                need, buf = -res, availC[j]
                keep = {(u, v) for u in pred.get(v, []) if proc[u] == j}  # v's own inputs stay
                for e, size in sorted(PD[j].items(), key=lambda kv: (-kv[1], kv[0])):
                    if need <= 0:
                        break
                    if e in keep:
                        continue
                    if size > buf:
                        evict = None
                        break
                    evict.append(e)
                    buf -= size
                    need -= size
                if evict is None or need > 0:
                    continue          # FT = +inf on p_j
            # Step 3: start and finish time
            st = rt[j]
            for u in pred.get(v, []):
                if proc[u] != j:
                    st = max(st, max(finish[u], rtc[(proc[u], j)]) + c[(u, v)] / beta)
            ft = st + W[v][j]
            if best is None or ft < best[0] - 1e-12:
                best = (ft, st, j, evict)
        if best is None:
            return {"order": order, "proc": proc, "start": start, "finish": finish, "makespan": INF,
                    "valid": False, "failed_task": v, "evicted": evicted_log}
        ft, st, j, evict = best
        # Assignment of task v
        for e in evict:                               # evicted files move to the buffer
            size = PD[j].pop(e)
            PB[j][e] = size
            availC[j] -= size
            availM[j] += size
            evicted_log.append((v, j, e))
        for u in pred.get(v, []):
            e = (u, v)
            if proc[u] == j:                          # consumed from local pending memory
                availM[j] += PD[j].pop(e)
            else:                                     # communicated from another processor
                jp = proc[u]
                rtc[(jp, j)] += c[e] / beta
                if e in PD[jp]:
                    availM[jp] += PD[jp].pop(e)
                elif e in PB[jp]:
                    availC[jp] += PB[jp].pop(e)
        for w in succ.get(v, []):                     # outputs become pending data on p_j
            PD[j][(v, w)] = c[(v, w)]
            availM[j] -= c[(v, w)]
        rt[j] = ft
        proc[v], start[v], finish[v] = j, st, ft
        T[j].add(v)
    return {"order": order, "proc": proc, "start": start, "finish": finish, "makespan": max(finish),
            "valid": True, "evicted": evicted_log}


class HEFTM(Policy):
    name = "P4"

    def __init__(self, variant: str = "BL", comm_buffer_gb: dict | None = None):
        self.variant = variant
        self.comm_buffer_gb = comm_buffer_gb or {}

    def place(self, dag, providers, state):
        P = self.providers(providers)
        ids = [p for p in P if P[p].placeable]
        est = Estimator(dag, P, state)
        units = placement_units(dag)
        ue = unit_edges(dag, units, est.sizes)
        GB = 1024 ** 3
        W = [[sum(state.profiles.exec_s(dag, nd, P[p].device) for nd in u) for p in ids] for u in units]
        m = [[max(est.need_gb(nd, P[p].device) for nd in u) * GB for p in ids] for u in units]
        M = [P[p].mem_cap_gb * GB for p in ids]
        MC = [self.comm_buffer_gb.get(p, P[p].mem_cap_gb) * GB for p in ids]
        mbps, _ = state.links.mean(ids)
        beta = (mbps * 1e6 / 8) if mbps else 1e18
        res = heftm(len(units), {k: float(v) for k, v in ue.items()}, W, m, M, MC, beta, self.variant)
        if not res["valid"]:
            plan = build_plan(self.name, dag, P, state, {}, notes={"heftm_valid": False})
            plan.violations.append(f"HEFTM-{self.variant}: no processor can hold unit {res['failed_task']}")
            plan.feasible = False
            return plan
        assign = {nd: ids[res["proc"][i]] for i, u in enumerate(units) for nd in u}
        return build_plan(self.name, dag, P, state, assign,
                          notes={"heftm_makespan": res["makespan"], "heftm_evictions": len(res["evicted"]),
                                 "variant": self.variant})
