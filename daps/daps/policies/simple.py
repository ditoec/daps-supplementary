"""Baselines P0, P1, P2, P5 (research plan §6, "Placement policies").

* P0: the whole workflow on the fastest single provider that fits it (ComfyUI offloading between
  nodes if needed: a provider fits when each node's models and working memory fit its cap).
* P1: whole-job dispatch to the least-loaded provider that fits (ComfyUI-Distributed style).
* P2: node-level round-robin over the providers (units in topological order; a provider whose
  cap a unit does not fit is skipped).
* P5: residency-greedy FCFS, after LegoDiffusion (Yang et al., arXiv:2604.08123): each unit, in
  arrival and topological order, goes to the earliest-free provider that already holds all its
  models; if none does, to the earliest-free provider that fits.
"""
from __future__ import annotations

from ..partition import Estimator, build_plan, placement_units
from .base import Policy


def _fallback(P):
    """When nothing fits: the largest cap, so the plan is returned and flagged infeasible."""
    return max((p for p in P.values() if p.can_provide), key=lambda p: (p.mem_cap_gb, p.id)).id


class P0Whole(Policy):
    name = "P0"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        (unit,) = placement_units(dag, whole=True)
        est = Estimator(dag, P, state)
        best = None
        for pid in sorted(p for p in P if P[p].placeable):
            if not est.fits(unit, pid):
                continue
            r = est.try_unit(unit, pid)
            if best is None or r["finish"] < best[0] - 1e-12:
                best = (r["finish"], pid)
        pid = best[1] if best else _fallback(P)
        return build_plan(self.name, dag, P, state, {n: pid for n in unit})


class P1LeastLoaded(Policy):
    name = "P1"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        (unit,) = placement_units(dag, whole=True)
        est = Estimator(dag, P, state)
        cands = [p for p in sorted(P) if P[p].placeable and est.fits(unit, p)]
        pid = min(cands, key=lambda p: (state.free_at(p), p)) if cands else _fallback(P)
        return build_plan(self.name, dag, P, state, {n: pid for n in unit})


class P2RoundRobin(Policy):
    name = "P2"

    def __init__(self):
        self.next = 0      # persists across workflows, as a dispatcher's pointer does

    def place(self, dag, providers, state):
        P = self.providers(providers)
        ids = sorted(p for p in P if P[p].placeable)
        est = Estimator(dag, P, state)
        assign = {}
        for unit in placement_units(dag):
            chosen = None
            for k in range(len(ids)):
                pid = ids[(self.next + k) % len(ids)]
                if est.fits(unit, pid):
                    chosen = pid
                    self.next = (self.next + k + 1) % len(ids)
                    break
            if chosen is None:
                chosen = ids[self.next % len(ids)]
                self.next = (self.next + 1) % len(ids)
            for n in unit:
                assign[n] = chosen
        return build_plan(self.name, dag, P, state, assign)


class P5ResidencyGreedy(Policy):
    name = "P5"

    def place(self, dag, providers, state):
        P = self.providers(providers)
        est = Estimator(dag, P, state)
        assign = {}
        for unit in placement_units(dag):
            fit = [p for p in sorted(P) if P[p].placeable and est.fits(unit, p)]
            models = {f for n in unit for f in est.models_of(n)}
            warm = [p for p in fit if models <= set(est.state.resident_of(p))]
            pool = warm or fit
            pid = min(pool, key=lambda p: (est.state.free_at(p), p)) if pool else _fallback(P)
            est.try_unit(unit, pid, commit=True)
            for n in unit:
                assign[n] = pid
        return build_plan(self.name, dag, P, state, assign, est=None)
