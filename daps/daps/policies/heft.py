"""P3: HEFT (Topcuoglu, Hariri, Wu, IEEE TPDS 13(3), 2002), reimplemented from the paper.

Core algorithm on an abstract DAG (:func:`heft`), as in the paper:

* upward rank  rank_u(n_i) = w̄_i + max_{n_j ∈ succ(n_i)} (c̄_{i,j} + rank_u(n_j)), with w̄ the mean
  computation cost over processors and c̄ the mean communication cost;
* tasks in non-increasing rank_u (ties: lower task index first);
* each task goes to the processor that gives the earliest finish time, with the insertion-based
  policy (the earliest idle slot between already scheduled tasks that is long enough);
  communication cost is zero between tasks on the same processor.

The P3 policy (:class:`HEFT`) maps DAPS onto it: tasks are placement units, the computation cost
of a unit on a provider is the profiled execution time of its nodes on that provider's device, and
communication is the hand-off transfer time on the link. HEFT knows no memory and no model loads,
so its plans can break the VRAM constraint; build_plan then flags them infeasible.
The DAPS reimplementation is stated as such (research plan §6).
"""
from __future__ import annotations

from typing import Callable

from ..partition import Estimator, build_plan, placement_units, unit_edges
from .base import Policy


def upward_ranks(n: int, succ: dict[int, list[int]], wbar: list[float], cbar: Callable[[int, int], float]) -> list[float]:
    rank = [0.0] * n
    done = [False] * n

    def r(i):
        if not done[i]:
            rank[i] = wbar[i] + max((cbar(i, j) + r(j) for j in succ.get(i, [])), default=0.0)
            done[i] = True
        return rank[i]

    for i in range(n):
        r(i)
    return rank


def heft(n: int, edges: dict[tuple[int, int], float], W: list[list[float]],
         comm: Callable[[int, int, int, int], float] | None = None, insertion: bool = True):
    """HEFT on tasks 0..n-1 and processors 0..q-1.

    ``edges``: (i, j) -> average communication cost c̄_{i,j}. ``W[i][p]``: cost of task i on p.
    ``comm(i, j, p_i, p_j)``: actual communication cost (default: c̄_{i,j} if p_i != p_j, else 0).
    Returns dict(order, rank, proc, start, finish, makespan)."""
    q = len(W[0])
    succ: dict[int, list[int]] = {}
    pred: dict[int, list[int]] = {}
    for (i, j) in edges:
        succ.setdefault(i, []).append(j)
        pred.setdefault(j, []).append(i)
    comm = comm or (lambda i, j, pi, pj: 0.0 if pi == pj else edges[(i, j)])
    wbar = [sum(W[i]) / q for i in range(n)]
    rank = upward_ranks(n, succ, wbar, lambda i, j: edges[(i, j)])
    order = sorted(range(n), key=lambda i: (-round(rank[i], 9), i))
    slots: list[list[tuple[float, float, int]]] = [[] for _ in range(q)]   # (start, finish, task) per proc
    proc, start, finish = [None] * n, [0.0] * n, [0.0] * n
    for i in order:
        best = None
        for p in range(q):
            ready = max((finish[k] + comm(k, i, proc[k], p) for k in pred.get(i, [])), default=0.0)
            dur = W[i][p]
            st = _earliest_slot(slots[p], ready, dur) if insertion else max(ready, slots[p][-1][1] if slots[p] else 0.0)
            ft = st + dur
            if best is None or ft < best[0] - 1e-12:
                best = (ft, st, p)
        ft, st, p = best
        proc[i], start[i], finish[i] = p, st, ft
        slots[p].append((st, ft, i))
        slots[p].sort()
    return {"order": order, "rank": rank, "proc": proc, "start": start, "finish": finish,
            "makespan": max(finish)}


def _earliest_slot(busy: list[tuple[float, float, int]], ready: float, dur: float) -> float:
    t = ready
    for s, f, _ in busy:
        if t + dur <= s + 1e-12:
            return t
        t = max(t, f)
    return t


class HEFT(Policy):
    name = "P3"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        ids = [p for p in P if P[p].placeable]
        est = Estimator(dag, P, state)
        units = placement_units(dag)
        ue = unit_edges(dag, units, est.sizes)
        W = [[sum(state.profiles.exec_s(dag, nd, P[p].device) for nd in u) for p in ids] for u in units]
        pairs = [(a, b) for a in ids for b in ids if a != b]

        def cbar(i, j):
            if not pairs:
                return 0.0
            return sum(state.links.transfer_s(a, b, ue[(i, j)]) for a, b in pairs) / len(pairs)

        edges = {k: cbar(*k) for k in ue}
        res = heft(len(units), edges, W,
                   comm=lambda i, j, pi, pj: state.links.transfer_s(ids[pi], ids[pj], ue[(i, j)]))
        assign = {nd: ids[res["proc"][i]] for i, u in enumerate(units) for nd in u}
        return build_plan(self.name, dag, P, state, assign, notes={"heft_makespan": res["makespan"]})
