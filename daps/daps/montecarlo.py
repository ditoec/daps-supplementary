"""Monte Carlo of the C5 model (spec §1 item 3b, §10), extended from ``trajver.montecarlo``.

The ESJ module simulates one sampler job: sampled ~ Bernoulli(p), faked steps among the k checked
ones ~ Hypergeometric, per-step uniforms against r_A and α_s. This module reuses it unchanged for
sampler sub-jobs (:func:`trajver.montecarlo.simulate_cell`) and adds what a K-sub-job workflow needs:

* per-sub-job draws for non-sampler sub-jobs (tolerance or exact checks: a sampled attacked
  sub-job fails with probability q, an honest one with probability α), independent across
  sub-jobs (A2), forfeiting L_j only (A3);
* coalitions of 2–3 providers that cheat together, including a consistent fabricated hand-off
  pair (AD7): each member is re-executed from its own committed inputs (A1);
* fraud at every DAG position, settled by the §6 rule, to check the D6 ledger identity;
* departures drawn from an exponential model or replayed from an availability trace (D9–D11).

Each function returns the simulated estimate with a 95 % interval and the closed form from
:mod:`daps.theory`, so tests can assert that the closed form lies inside the interval.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np
from trajver.montecarlo import Z95, simulate_cell, wilson

from . import theory


@dataclass(frozen=True)
class Estimate:
    mean: float
    lo: float
    hi: float
    closed: float
    n: int

    @property
    def inside(self) -> bool:
        """Closed form inside the 95 % interval (the reported check)."""
        return self.lo - 1e-12 <= self.closed <= self.hi + 1e-12

    def inside_at(self, z: float) -> bool:
        """Closed form inside the interval widened to z standard errors (z = 3.29: 99.9 %). Unit
        tests use this, because many 95 % checks in one suite fail by chance about 1 in 20 each."""
        half = (self.hi - self.lo) / 2 * z / Z95
        mid = (self.hi + self.lo) / 2
        return mid - half - 1e-12 <= self.closed <= mid + half + 1e-12


def _mean_ci(x: np.ndarray, closed: float) -> Estimate:
    m = float(x.mean())
    se = float(x.std(ddof=1)) / math.sqrt(len(x)) if len(x) > 1 else math.inf
    return Estimate(m, m - Z95 * se, m + Z95 * se, closed, len(x))


# ---------------------------------------------------------------- D1 per sub-job
def subjob_gain(rng: np.random.Generator, *, beta: float, c: float, p: float, q: float, alpha: float, L: float,
                n: int) -> Estimate:
    """Non-sampler sub-job: Δ = β c − L · sampled · (fail_cheat − fail_honest), common random numbers."""
    sampled = rng.random(n) < p
    u = rng.random(n)
    fail_cheat, fail_honest = u < q, u < alpha
    delta = beta * c - L * sampled * (fail_cheat.astype(np.int8) - fail_honest.astype(np.int8))
    return _mean_ci(delta, theory.gain(beta, c, p, q, alpha, L))


def sampler_subjob_detection(rng: np.random.Generator, *, p: float, k: int, T: int, r: float, alpha_s: float,
                             beta: float, c: float, P: float, B: float, n: int) -> tuple[Estimate, Estimate]:
    """A sampler sub-job through the unchanged ESJ cell simulation (s = 1). Returns the detection
    rate of a sampled faked sub-job and the gain, each against its closed form (finite-T q)."""
    cell = simulate_cell(rng, attack="sub", p=p, k=k, BP=B / P, s=1.0, T=T, r=r, alpha_s=alpha_s, beta=beta,
                         c=c, P=P, n_sim=n)
    det = Estimate(cell.detect_sim, cell.detect_ci_lo, cell.detect_ci_hi, cell.detect_closed, n)
    g = Estimate(cell.gain_mean, cell.gain_ci_lo, cell.gain_ci_hi, cell.gain_closed, n)
    return det, g


# ---------------------------------------------------------------- D2 coalitions
def coalition(rng: np.random.Generator, members: Sequence[dict], n: int) -> Estimate:
    """Members cheat together (fabricated, mutually consistent hand-offs). Under A1 each member's
    check re-executes it from its committed inputs, so its failure depends on its own work only;
    draws are independent (A2); each detection forfeits that member's L only (A3).
    ``members``: dicts with beta, c, p, q, alpha, L. Returns the coalition gain vs Σ D1."""
    total = np.zeros(n)
    for m in members:
        sampled = rng.random(n) < m["p"]
        u = rng.random(n)
        total += m["beta"] * m["c"] - m["L"] * sampled * ((u < m["q"]).astype(np.int8) - (u < m["alpha"]).astype(np.int8))
    closed = theory.coalition_gain([(m["beta"], m["c"], m["p"], m["q"], m["alpha"], m["L"]) for m in members])
    return _mean_ci(total, closed)


def coalition_detection_rate(rng: np.random.Generator, q: float, n: int, colluding_pair: bool = True) -> Estimate:
    """AD7 analogue: the downstream member of a fabricated pair re-executes honestly from the fake
    input, so only the upstream member's own check can fail; its rate equals the single-provider q."""
    up = rng.random(n) < q
    down = np.zeros(n, dtype=bool) if colluding_pair else rng.random(n) < q
    caught = up | down
    lo, hi = wilson(int(caught.sum()), n)
    return Estimate(float(caught.mean()), lo, hi, q, n)


# ---------------------------------------------------------------- D3 stake rule vs grid search
def stake_grid_search(a: Sequence[float], Lam: float, steps: int = 200) -> tuple[list[float], float]:
    """Brute force over allocations of Λ (2 or 3 sub-jobs) for the cost Σ a_j / L_j."""
    best = (None, math.inf)
    grid = [Lam * (i + 0.5) / steps for i in range(steps)]
    if len(a) == 2:
        for L1 in grid:
            L = [L1, Lam - L1]
            v = theory.verification_cost(a, L)
            if v < best[1]:
                best = (L, v)
    elif len(a) == 3:
        for L1 in grid:
            for L2 in grid:
                if L1 + L2 >= Lam:
                    continue
                L = [L1, L2, Lam - L1 - L2]
                v = theory.verification_cost(a, L)
                if v < best[1]:
                    best = (L, v)
    else:
        raise ValueError("grid search for 2 or 3 sub-jobs")
    return best


# ---------------------------------------------------------------- D4/D6 fraud at every position
def fraud_every_position(subjobs: Sequence[str], downstream: dict, P: dict, B: dict) -> list[dict]:
    """Settle the workflow once honest and once with fraud at each sub-job; report the D6 identities:
    requester pays Σ P once (if B_j ≥ floor), no honest original provider loses its payment,
    and the treasury does not go negative."""
    total = sum(P[s] for s in subjobs)
    rows = []
    for fraud in [None, *subjobs]:
        led = theory.settle_with_fraud(subjobs, downstream, P, B, fraud)
        honest = [s for s in subjobs if s != fraud]
        rows.append({
            "fraud": fraud,
            "requester_net": led.requester, "requester_pays_once": abs(led.requester - total) < 1e-9,
            "honest_paid": all(led.providers[s] >= P[s] - 1e-12 for s in honest),
            "treasury": led.treasury,
            "floor_met": fraud is None or B[fraud] + 1e-12 >= theory.bond_floor(downstream, P, fraud),
        })
    return rows


# ---------------------------------------------------------------- D9-D11 departures
def departures_exponential(rng: np.random.Generator, lam: float, d: float, delta: float, n: int
                           ) -> tuple[Estimate, Estimate, Estimate]:
    """Draw departure times t ~ Exp(λ). Complete if t > d (D9); work lost t given t < d (D10);
    cost (t + δ) on departure, 0 otherwise (D11)."""
    t = rng.exponential(1 / lam, n)
    done = t > d
    lo, hi = wilson(int(done.sum()), n)
    p_c = Estimate(float(done.mean()), lo, hi, theory.p_complete(lam, d), n)
    lost = _mean_ci(t[~done], theory.work_lost_given_departure(lam, d))
    cost = _mean_ci(np.where(done, 0.0, t + delta), theory.departure_cost(lam, d, delta))
    return p_c, lost, cost


def departures_trace(rng: np.random.Generator, available_intervals: Sequence[float], d: float, n: int
                     ) -> tuple[Estimate, Estimate]:
    """Trace replay: a sub-job starts at a uniformly random point of a randomly drawn available
    interval (lengths from a trace); it completes if the remaining time exceeds d. Compared with
    the empirical-survival form of §8 for the residual availability time."""
    lens = np.asarray(available_intervals, dtype=float)
    # residual life: pick an interval with probability ∝ length, then a uniform point in it
    idx = rng.choice(len(lens), size=n, p=lens / lens.sum())
    resid = lens[idx] * rng.random(n)
    done = resid > d

    def S(x):  # survival of the residual life, from the trace (length-biased)
        return float(np.clip(lens - x, 0, None).sum() / lens.sum())

    s_d, lost_closed = theory.work_lost_empirical(S, d)
    lo, hi = wilson(int(done.sum()), n)
    return Estimate(float(done.mean()), lo, hi, s_d, n), _mean_ci(resid[~done], lost_closed)
