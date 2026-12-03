"""C5 analytical model (docs/daps/03-c5-analytical-model.md, v0.1), runbook item 3.11.

Implemented from the spec only, equation by equation, with the spec's notation. Closed forms here;
the Monte Carlo that must agree with them is :mod:`daps.montecarlo`; the symbolic checks are in
``tests/unit/test_theory.py``. Every parameter is an input: nothing here is estimated or assumed.

Equations: D1 gain, D2 deterrence condition, D3 minimum sampling rate, D4 stake allocation
(square-root rule) with water-filling, D5 minimum verification cost, D6 bond floor, D7 overhead of
a K-way split, D8 best K, D9-D11 departure model. Check types of §2 set q and α.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Iterable, Sequence

from trajver import theory as esj


# ---------------------------------------------------------------- §2 check types
def q_alpha_sampler(r_A: float, k: int, alpha_s: float) -> tuple[float, float]:
    """Sampler sub-job (ESJ E2-H, large-T form, ESJ Equations 4-5): q = 1 − (1 − r_A)^k, α = α_k."""
    return 1 - (1 - r_A) ** k, esj.alpha_job(alpha_s, k)


def q_alpha_tolerance(r_Aj: float, alpha_j: float) -> tuple[float, float]:
    """Non-sampler sub-job with a tolerance check: q = r_{A,j}, α = honest exceedance rate."""
    return r_Aj, alpha_j


def q_alpha_exact(changes_bits: bool = True) -> tuple[float, float]:
    """Non-sampler sub-job with an exact check: α = 0, q = 1 for an attack that changes the bits."""
    return (1.0 if changes_bits else 0.0), 0.0


def v_sampler(c: float, k: int, c0: float, T: int) -> float:
    """Verifier cost of a sampler sub-job: v = (k + c0) c / T."""
    return (k + c0) * c / T


def v_reexec(c: float, rho: float, v0: float) -> float:
    """Verifier cost of a re-executed non-sampler sub-job: v = ρ c + v0."""
    return rho * c + v0


# ---------------------------------------------------------------- §3 D1-D3
@dataclass(frozen=True)
class Attack:
    """One attack A in scope for a sub-job: saving share β, detection q, honest false rejection α."""
    name: str
    beta: float
    q: float
    alpha: float


def gain(beta: float, c: float, p: float, q: float, alpha: float, L: float) -> float:
    """D1: Δ_j(A) = β_{A,j} c_j − p_j (q_{A,j} − α_j) L_j."""
    return beta * c - p * (q - alpha) * L


def deterred(p: float, c: float, L: float, attacks: Iterable[Attack]) -> bool:
    """D2: p_j (q − α) L_j ≥ β c_j for every attack in scope."""
    return all(p * (a.q - a.alpha) * L >= a.beta * c for a in attacks)


@dataclass(frozen=True)
class PStar:
    """D3 result. ``value`` is None when some attack is undeterrable (q ≤ α), listed in ``undeterrable``."""
    value: float | None
    undeterrable: tuple[str, ...] = ()
    binding: str | None = None


def p_star(c: float, L: float, attacks: Sequence[Attack]) -> PStar:
    """D3: p_j* = min(1, max_A β c / ((q − α) L)). If q ≤ α for some A there is no solution:
    that attack is reported as undeterrable at this check (analogue of ESJ Proposition 1)."""
    bad = tuple(a.name for a in attacks if a.q - a.alpha <= 0 and a.beta > 0)
    if bad:
        return PStar(None, bad)
    worst, who = 0.0, None
    for a in attacks:
        if a.beta <= 0:
            continue
        x = a.beta * c / ((a.q - a.alpha) * L)
        if x > worst:
            worst, who = x, a.name
    return PStar(min(1.0, worst), (), who)


# ---------------------------------------------------------------- §4 D2 (collusion)
def coalition_gain(members: Sequence[tuple[float, float, float, float, float, float]]) -> float:
    """Proposition D2: a coalition's expected gain is the sum of the members' D1 gains.
    ``members``: (β, c, p, q, α, L) of each cheating member (honest members contribute 0)."""
    return sum(gain(*m) for m in members)


# ---------------------------------------------------------------- §5 D4-D5
def a_coeff(v: float, c: float, attacks: Sequence[Attack]) -> float:
    """a_j = v_j · max_A β_{A,j} c_j / (q_{A,j} − α_j)."""
    vals = [a.beta * c / (a.q - a.alpha) for a in attacks if a.beta > 0]
    if any(a.q - a.alpha <= 0 for a in attacks if a.beta > 0):
        raise ValueError("an attack with q <= alpha is undeterrable; D4 does not apply")
    return v * max(vals, default=0.0)


def stakes_sqrt_rule(a: Sequence[float], Lam: float) -> list[float]:
    """D4 (interior case): L_j* = Λ √a_j / Σ_i √a_i."""
    s = sum(math.sqrt(x) for x in a)
    return [Lam * math.sqrt(x) / s for x in a]


def stakes_waterfill(a: Sequence[float], Lam: float, P: Sequence[float]) -> list[float]:
    """D4 with the floor L_j ≥ P_j: set L_j = P_j where the rule gives less, repeat on the rest."""
    n = len(a)
    fixed: dict[int, float] = {}
    while True:
        free = [j for j in range(n) if j not in fixed]
        rest = Lam - sum(fixed.values())
        if not free:
            break
        L = dict(zip(free, stakes_sqrt_rule([a[j] for j in free], rest))) if rest > 0 else {j: 0.0 for j in free}
        low = [j for j in free if L[j] < P[j]]
        if not low:
            fixed.update(L)
            break
        for j in low:
            fixed[j] = P[j]
    return [fixed[j] for j in range(n)]


def verification_cost(a: Sequence[float], L: Sequence[float]) -> float:
    """Σ_j p_j* v_j = Σ_j a_j / L_j (interior case)."""
    return sum(x / y for x, y in zip(a, L))


def v_star(a: Sequence[float], Lam: float) -> float:
    """D5: V* = (Σ_j √a_j)² / Λ."""
    return sum(math.sqrt(x) for x in a) ** 2 / Lam


# ---------------------------------------------------------------- §6 D6 and the settlement rule
def descendants(downstream: dict[str, Sequence[str]], j: str) -> set[str]:
    out, stack = set(), list(downstream.get(j, ()))
    while stack:
        d = stack.pop()
        if d not in out:
            out.add(d)
            stack += list(downstream.get(d, ()))
    return out


def bond_floor(downstream: dict[str, Sequence[str]], P: dict[str, float], j: str) -> float:
    """D6: B_j ≥ Σ_{d ∈ desc(j)} P_d."""
    return sum(P[d] for d in descendants(downstream, j))


@dataclass
class Ledger:
    requester: float = 0.0                       # net payment by the requester (negative = paid out)
    providers: dict = field(default_factory=dict)  # provider of each sub-job (and re-runs) -> net receipt
    treasury: float = 0.0


def settle_with_fraud(subjobs: Sequence[str], downstream: dict[str, Sequence[str]], P: dict[str, float],
                      B: dict[str, float], fraud: str | None) -> Ledger:
    """The settlement rule of §6 for one workflow, fraud confirmed in ``fraud`` (or None).

    (i) j is slashed: P_j back to the requester, B_j forfeited to the treasury;
    (ii) every honest sub-job is paid in full;
    (iii) j and desc(j) are re-run (``<id>'`` providers, paid P again);
    (iv) the requester is compensated from B_j for the second payment of desc(j)
         (the ``compensate`` instruction; at most B_j).
    Signs: the requester's figure is what it pays net; providers' figures are what they receive."""
    led = Ledger()
    for s in subjobs:
        led.requester += P[s]                    # escrowed and paid on release
        led.providers[s] = P[s]
    if fraud is None:
        return led
    desc = descendants(downstream, fraud)
    led.providers[fraud] = -B[fraud]             # (i) payment returned, bond forfeited
    led.requester -= P[fraud]
    led.treasury += B[fraud]
    for r in [fraud, *sorted(desc)]:             # (iii) re-runs on other providers
        led.providers[r + "'"] = P[r]
        led.requester += P[r]
    comp = min(B[fraud], sum(P[d] for d in desc))  # (iv) compensate, at most the bond
    led.treasury -= comp
    led.requester -= comp
    return led


# ---------------------------------------------------------------- §7 D7-D8
def overhead(K: int, f: float, p_star_: float, v0: float, h: float) -> float:
    """D7: O(K) = K f + p* K v0 + h(K)."""
    return K * f + p_star_ * K * v0 + h


def best_K(M: dict[int, float], O: dict[int, float], w: float) -> int:
    """D8: K* = argmin_K [w M(K) + O(K)] over the K with a measured makespan (ties: smaller K)."""
    return min(sorted(M), key=lambda K: (w * M[K] + O[K], K))


# ---------------------------------------------------------------- §8 D9-D11 departure model
def p_complete(lam: float, d: float) -> float:
    """D9: P(complete) = exp(−λ d)."""
    return math.exp(-lam * d)


def work_lost_given_departure(lam: float, d: float) -> float:
    """D10: E[work lost | departure] = 1/λ − d e^{−λd} / (1 − e^{−λd})  (λ > 0, d > 0)."""
    if lam <= 0 or d <= 0:
        return 0.0
    x = lam * d
    if x < 1e-6:            # series of D10 near 0 (avoids cancellation): d/2 − λd²/12
        return d / 2 - lam * d * d / 12
    return 1.0 / lam - d * math.exp(-x) / (-math.expm1(-x))


def departure_cost(lam: float, d: float, delta: float) -> float:
    """D11: E[cost of departure] = (1 − e^{−λd}) (E[work lost | departure] + δ)."""
    if lam <= 0 or d <= 0:
        return 0.0
    return -math.expm1(-lam * d) * (work_lost_given_departure(lam, d) + delta)


def work_lost_empirical(survival, d: float, n: int = 2000) -> tuple[float, float]:
    """§8 validation: with an empirical survival function S(t), P(complete) = S(d) and the work lost
    given departure is the mean of the departure time truncated to [0, d], computed numerically:
    E[t | t < d] = ∫_0^d (S(t) − S(d)) dt / (1 − S(d))."""
    Sd = survival(d)
    if Sd >= 1.0:
        return 1.0, 0.0
    h = d / n
    integral = sum((survival((i + 0.5) * h) - Sd) * h for i in range(n))
    return Sd, integral / (1 - Sd)


# ---------------------------------------------------------------- sharing modes: E_m
# Not part of the C5 spec D1-D11. Taken from the DAPS manuscript (paper2/tools/build_daps_docx.py,
# Equation 7, "Departure and sharing"): for a sharing mode m with throughput gain g_m,
#     φ*_m = min_k p*_m(k) (k + c0) / T,     E_m = g_m / (1 + φ*_m),
# where p*_m(k) is the deterring sampling rate (ESJ Equation 9) with the attack detection and honest
# false-rejection rates measured under mode m (widened tolerance, D1.3), c0 the check's fixed
# overhead and T the sampler steps. φ*_m is the capacity share set aside for verification.
def phi_star(p_star_of_k, ks, c0: float, T: int) -> tuple[float, int | None]:
    """φ*_m and the k that attains it; ``p_star_of_k(k)`` may return inf (undeterrable at that k)."""
    best, kbest = math.inf, None
    for k in ks:
        p = p_star_of_k(k)
        if p is None or math.isinf(p):
            continue
        v = p * (k + c0) / T
        if v < best:
            best, kbest = v, k
    return best, kbest


def p_star_sampler_mode(k: int, attacks: Sequence[tuple[float, float]], alpha_s: float, P: float, B: float,
                        c: float) -> float:
    """p*_m(k) for a sampler sub-job under mode m: ESJ Equation 9 (trajver.theory.p_star) with the
    mode's measured r_A and α_s. ``attacks``: (β_A, r_A) pairs."""
    return esj.p_star(k, list(attacks), alpha_s, P, B, c)


def effective_capacity(g_m: float, phi: float) -> float:
    """E_m = g_m / (1 + φ*_m); 0 when no k deters (φ* infinite)."""
    return 0.0 if math.isinf(phi) else g_m / (1 + phi)


# ---------------------------------------------------------------- §9 economics (definitions)
def requester_cost_per_image(P: Sequence[float], f: float, p: Sequence[float], verifier_fee: Sequence[float]) -> float:
    """Σ_j P_j + K f + Σ_j p_j* × verifier fee_j."""
    return sum(P) + len(P) * f + sum(a * b for a, b in zip(p, verifier_fee))


def provider_earnings_per_idle_hour(P_j: float, E_j_kwh: float, elec_price_per_kwh: float, d_j_s: float) -> float:
    """(P_j − E_j × electricity price) / d_j, per hour."""
    return (P_j - E_j_kwh * elec_price_per_kwh) / (d_j_s / 3600.0)
