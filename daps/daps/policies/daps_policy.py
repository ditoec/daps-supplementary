"""D: the DAPS scheduler, and its ablations (research plan §2 C4 and §6).

A HEFT-style list scheduler. Units are taken in non-increasing upward rank (mean execution time
over the available providers plus mean transfer time to successors). Each unit goes to the
provider with the lowest effective finish time EFT_eff, among those that meet the hard
constraints:

    EFT_eff = finish time with (a) compute and (b) model loads given what is resident, with LRU
              eviction under the cap, and (c) transfer time on the measured link
            + (d) p_j v_j / w      expected verification cost of the sub-job (C5 §2), in seconds
            + (e) f / w            settlement cost, when the unit opens a new sub-job, i.e. goes to
                                   a provider that holds no sub-job of this workflow yet (C5 D7)
            + (f) D11              expected delay from the provider's departure (C5 §8)

w is the requester's value of time (money per second, C5 D8), so every term is in seconds.

Hard constraints while placing: the unit fits the provider's cap (VRAM); after adding the
provider's owner to the workflow's owners, every sub-job so far (and this one) still has a
calibrated verifier owned by nobody in the workflow (C5 A4); a provider whose largest bond is below
the worst case of the D6 floor (all downstream payments) is used only if no other provider meets
the constraints. Every finished plan is checked exactly by ``build_plan``.

Ablations: D−res (no residency term: loads always cold), D−link (one mean bandwidth instead of the
measured links), D−ver (no verification term and no verifier constraints), D−set (no settlement
term), D−avail (no departure term), D−part (no partitioning: the whole workflow is one unit).
"""
from __future__ import annotations

from ..partition import Estimator, build_plan, placement_units, unit_edges
from ..theory import departure_cost
from .base import Policy
from .heft import upward_ranks

ABLATIONS = ("res", "link", "ver", "set", "avail", "part")


class DapsPolicy(Policy):
    def __init__(self, without: str | None = None):
        if without is not None and without not in ABLATIONS:
            raise ValueError(f"unknown ablation {without!r}")
        self.without = without
        self.name = "D" if without is None else f"D-{without}"

    def _on(self, term: str) -> bool:
        return self.without != term

    def place(self, dag, providers, state):
        P = self.providers(providers)
        vc = state.verification
        ids = sorted(p for p in P if P[p].placeable)
        est = Estimator(dag, P, state, use_residency=self._on("res"), use_links=self._on("link"))
        units = placement_units(dag, whole=not self._on("part"))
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
        # worst-case D6 floor of a unit: payments of all its descendants at the mean rate
        desc_pay = self._descendant_payment(units, succ, mean_exec, P, vc)

        unit_of = {n: i for i, u in enumerate(units) for n in u}
        wf_models = {f for n in dag.compute_nodes() for _, f in dag.model_files_of(n)}
        placed: dict[int, str] = {}
        owners: set[str] = set()
        devices_used: set[str] = set()
        terms_log = []
        for i in order:
            u = units[i]
            used = set(placed.values())     # providers already holding a sub-job of this workflow
            scored = []
            for pid in ids:
                p = P[pid]
                if not est.fits(u, pid):
                    continue
                if self._on("ver") and not self._verifiable(P, vc, owners | {p.owner}, devices_used | {p.device}):
                    continue
                r = est.try_unit(u, pid)
                has_sampler = any(dag.nodes[n].is_sampler for n in u)
                rate = p.price_per_s if p.price_per_s is not None else vc.price_per_s
                pay = rate * r["exec_s"]
                t_ver = (vc.rate(has_sampler, {dag.nodes[n].class_type for n in u})
                         * vc.verify_cost(pay, has_sampler) / vc.value_of_time) if self._on("ver") else 0.0
                new_subjob = pid not in used
                t_set = (vc.settlement_fee / vc.value_of_time if new_subjob else 0.0) if self._on("set") else 0.0
                dur = r["finish"] - r["start"]
                t_dep = departure_cost(p.departure_rate, dur, vc.replace_delay_s) if self._on("avail") else 0.0
                bond_ok = p.max_bond + 1e-9 >= max(vc.base_bond, desc_pay[i])
                score = r["finish"] + t_ver + t_set + t_dep
                # ties go to the provider holding more of this workflow's models (residency term)
                warm = sum(gb for f, gb in est.state.resident_of(pid).items() if f in wf_models) \
                    if self._on("res") else 0.0
                scored.append((not bond_ok, round(score, 9), -warm, pid, {"finish": r["finish"], "ver_s": t_ver, "set_s": t_set,
                                                          "dep_s": t_dep, "load_s": r["load_s"],
                                                          "transfer_s": r["transfer_s"]}))
            if not scored:
                plan = build_plan(self.name, dag, P, state, {}, check_verification=self._on("ver"))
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
        plan = build_plan(self.name, dag, P, state, assign, check_verification=self._on("ver"),
                          notes={"terms": terms_log})
        dur = {sj.id: sj.finish - sj.start for sj in plan.subjobs}
        plan.expected_departure_delay_s = sum(departure_cost(P[sj.provider].departure_rate, dur[sj.id],
                                                             vc.replace_delay_s) for sj in plan.subjobs)
        return plan

    @staticmethod
    def _verifiable(P, vc, owners, devices) -> bool:
        for dev in devices:
            if not any(v.can_verify and v.available and v.owner not in owners and (dev, v.device) in vc.calibrated_pairs
                       for v in P.values()):
                return False
        return True

    @staticmethod
    def _descendant_payment(units, succ, mean_exec, P, vc):
        rates = [p.price_per_s if p.price_per_s is not None else vc.price_per_s for p in P.values()]
        rate = sum(rates) / len(rates)
        out = []
        for i in range(len(units)):
            seen, stack = set(), list(succ.get(i, []))
            while stack:
                j = stack.pop()
                if j not in seen:
                    seen.add(j)
                    stack += succ.get(j, [])
            out.append(rate * sum(mean_exec[j] for j in seen))
        return out
