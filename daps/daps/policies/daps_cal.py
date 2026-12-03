"""D-cal: policy D with the hand-off and sub-job overheads calibrated from measurements (gap H2-ext, post-freeze).

The frozen policy D (``daps_policy.py``) is NOT changed. D-cal is a separate, new variant, reported next to D,
that differs from D in exactly two terms of the estimated finish time, both measured on the deployment:

    transfer of one hand-off a -> b   t_cal = o_ho + n_rtt * RTT_ab + bytes / goodput_ab
        (D: t = RTT_ab / 2 + bytes / goodput_ab)
    opening a sub-job on a provider that holds none of the workflow's sub-jobs yet: + o_sj seconds on that
        provider's timeline (D: nothing; D already adds the settlement term f / w there, which D-cal keeps)

``o_ho`` (fixed cost of one cross-provider hand-off: push, receive, decode, the consumer's dispatch), ``n_rtt``
(round trips a hand-off needs, instead of one half) and ``o_sj`` (fixed cost of one sub-job: prompt submission,
queueing, output saving, polling) come from ``dcal_params.json``, written by ``tools/dcal_calibrate.py`` from the
measured sub-job durations and link probes of a calibration block that runs before the grid, on the same pods.
They are never typed here. With all three at the values of D (o_ho = 0, n_rtt = 0.5, o_sj = 0) D-cal places exactly
as D (tested). Everything else (constraints, residency, verification, settlement, departure terms) is D's code path:
this class reuses D's helpers and repeats D's ``place`` loop only to swap the estimator and add the o_sj term.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from ..partition import Estimator, build_plan, placement_units, unit_edges
from ..theory import departure_cost
from .base import Policy  # noqa: F401  (interface)
from .daps_policy import DapsPolicy
from .heft import upward_ranks

ENV = "DAPS_DCAL_PARAMS"
DEFAULT = Path(__file__).resolve().parents[2] / "docs" / "ops" / "2026-12-02-h2-ext" / "dcal_params.json"
D_VALUES = {"o_ho_s": 0.0, "n_rtt": 0.5, "o_sj_s": 0.0}   # what D implies


@dataclass(frozen=True)
class CalParams:
    o_ho_s: float
    n_rtt: float
    o_sj_s: float
    source: str = ""

    @classmethod
    def load(cls, path: str | Path | None = None) -> "CalParams":
        p = Path(path or os.environ.get(ENV) or DEFAULT)
        if not p.exists():
            raise FileNotFoundError(f"D-cal needs its measured parameters: {p} (written by tools/dcal_calibrate.py; "
                                    f"or set {ENV})")
        d = json.loads(p.read_text())["params"]
        out = cls(float(d["o_ho_s"]), float(d["n_rtt"]), float(d["o_sj_s"]), str(p.name))
        if min(out.o_ho_s, out.n_rtt, out.o_sj_s) < 0:
            raise ValueError("D-cal parameters must be non-negative")
        return out


class CalEstimator(Estimator):
    """The estimator of D with the calibrated hand-off cost and the per-sub-job overhead."""

    def __init__(self, *a, cal: CalParams, **k):
        super().__init__(*a, **k)
        self.cal = cal
        self.used: set[str] = set()

    def transfer_s(self, a: str, b: str, nbytes: int) -> float:
        if a == b:
            return 0.0
        mbps, rtt = self.mean_link if not self.use_links else self.links.rate_rtt(a, b)
        t = self.cal.o_ho_s + self.cal.n_rtt * rtt / 1000.0
        if mbps:
            t += nbytes * 8 / (mbps * 1e6)
        return t

    def try_unit(self, unit, pid: str, commit: bool = False) -> dict:
        r = super().try_unit(unit, pid, commit)
        shift = self.cal.o_sj_s if pid not in self.used else 0.0
        if shift:
            r["finish"] += shift
            if commit:
                for n in unit:
                    self.finish[n] += shift
                self.state.busy_until[pid] += shift
        if commit:
            self.used.add(pid)
        return r


class DapsCalPolicy(DapsPolicy):
    def __init__(self, params: CalParams | None = None):
        super().__init__(without=None)
        self.name = "D-cal"
        self.cal = params or CalParams.load()

    def place(self, dag, providers, state):  # noqa: C901  (D's loop, estimator swapped)
        P = self.providers(providers)
        vc = state.verification
        ids = sorted(p for p in P if P[p].placeable)
        est = CalEstimator(dag, P, state, use_residency=True, use_links=True, cal=self.cal)
        units = placement_units(dag, whole=False)
        ue = unit_edges(dag, units, est.sizes)
        succ = {}
        for (a, b) in ue:
            succ.setdefault(a, []).append(b)
        mean_exec = [sum(sum(state.profiles.exec_s(dag, n, P[p].device) for n in u) for p in ids) / len(ids)
                     for u in units]
        pairs = [(a, b) for a in ids for b in ids if a != b]
        cbar = lambda i, j: (sum(est.transfer_s(a, b, ue[(i, j)]) for a, b in pairs) / len(pairs)) if pairs else 0.0  # noqa: E731
        rank = upward_ranks(len(units), succ, mean_exec, cbar)
        order = sorted(range(len(units)), key=lambda i: (-round(rank[i], 9), i))
        desc_pay = self._descendant_payment(units, succ, mean_exec, P, vc)

        unit_of = {n: i for i, u in enumerate(units) for n in u}
        wf_models = {f for n in dag.compute_nodes() for _, f in dag.model_files_of(n)}
        placed: dict[int, str] = {}
        owners: set[str] = set()
        devices_used: set[str] = set()
        terms_log = []
        for i in order:
            u = units[i]
            used = set(placed.values())
            scored = []
            for pid in ids:
                p = P[pid]
                if not est.fits(u, pid):
                    continue
                if not self._verifiable(P, vc, owners | {p.owner}, devices_used | {p.device}):
                    continue
                r = est.try_unit(u, pid)
                has_sampler = any(dag.nodes[n].is_sampler for n in u)
                rate = p.price_per_s if p.price_per_s is not None else vc.price_per_s
                pay = rate * r["exec_s"]
                t_ver = (vc.rate(has_sampler, {dag.nodes[n].class_type for n in u})
                         * vc.verify_cost(pay, has_sampler) / vc.value_of_time)
                new_subjob = pid not in used
                t_set = vc.settlement_fee / vc.value_of_time if new_subjob else 0.0
                dur = r["finish"] - r["start"]
                t_dep = departure_cost(p.departure_rate, dur, vc.replace_delay_s)
                bond_ok = p.max_bond + 1e-9 >= max(vc.base_bond, desc_pay[i])
                score = r["finish"] + t_ver + t_set + t_dep
                warm = sum(gb for f, gb in est.state.resident_of(pid).items() if f in wf_models)
                scored.append((not bond_ok, round(score, 9), -warm, pid,
                               {"finish": r["finish"], "ver_s": t_ver, "set_s": t_set, "dep_s": t_dep,
                                "load_s": r["load_s"], "transfer_s": r["transfer_s"]}))
            if not scored:
                plan = build_plan(self.name, dag, P, state, {}, check_verification=True)
                plan.violations.append(f"{self.name}: no provider meets the constraints for unit {sorted(u)}")
                plan.feasible = False
                return plan
            _, _, _, pid, terms = min(scored)
            est.try_unit(u, pid, commit=True)
            placed[i] = pid
            owners.add(P[pid].owner)
            devices_used.add(P[pid].device)
            terms_log.append({"unit": sorted(u), "provider": pid, **terms})
        assign = {n: placed[unit_of[n]] for n in unit_of}
        plan = build_plan(self.name, dag, P, state, assign, check_verification=True,
                          notes={"terms": terms_log, "dcal": {"o_ho_s": self.cal.o_ho_s, "n_rtt": self.cal.n_rtt,
                                                              "o_sj_s": self.cal.o_sj_s}})
        dur = {sj.id: sj.finish - sj.start for sj in plan.subjobs}
        plan.expected_departure_delay_s = sum(departure_cost(P[sj.provider].departure_rate, dur[sj.id],
                                                             vc.replace_delay_s) for sj in plan.subjobs)
        return plan
