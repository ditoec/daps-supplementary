"""C5 closed forms (spec §3-§8): symbolic checks with sympy, and the Python functions against them.
Parameter values in these tests are arbitrary test inputs, not estimates."""
import math

import pytest
import sympy as sp

from daps import theory as T

beta, c, p, q, a, L, lam, d, delta, kappa, rho, v0, f = sp.symbols(
    "beta c p q alpha L lambda d delta kappa rho v0 f", positive=True)


def test_d1_d2_d3_symbolic():
    gain = beta * c - p * (q - a) * L                                # D1
    p0 = sp.solve(sp.Eq(gain, 0), p)[0]
    assert sp.simplify(p0 - beta * c / ((q - a) * L)) == 0           # D3 interior value
    # D2: at p = p*, the gain is exactly zero; above it the gain is negative when q > α
    assert sp.simplify(gain.subs(p, p0)) == 0
    assert sp.simplify(sp.diff(gain, p) + (q - a) * L) == 0          # dΔ/dp = −(q − α) L


def test_d1_d3_python_matches_closed_form():
    att = [T.Attack("A", 0.4, 0.9, 0.05), T.Attack("B", 0.2, 0.5, 0.05)]
    ps = T.p_star(c=10.0, L=50.0, attacks=att)
    expect = max(0.4 * 10 / (0.85 * 50), 0.2 * 10 / (0.45 * 50))
    assert ps.value == pytest.approx(expect) and ps.binding == "A"
    assert T.deterred(ps.value, 10.0, 50.0, att)
    assert not T.deterred(ps.value * 0.99, 10.0, 50.0, att)
    for A in att:
        assert T.gain(A.beta, 10.0, ps.value, A.q, A.alpha, 50.0) <= 1e-12
    # q <= α: undeterrable, reported (analogue of ESJ Proposition 1)
    und = T.p_star(10.0, 50.0, att + [T.Attack("AD8", 0.1, 0.04, 0.05)])
    assert und.value is None and und.undeterrable == ("AD8",)
    assert T.p_star(10.0, 0.1, att).value == 1.0                      # capped at 1


def test_check_types():
    qs, al = T.q_alpha_sampler(0.3, 3, 0.01)
    assert qs == pytest.approx(1 - 0.7 ** 3) and al == pytest.approx(1 - 0.99 ** 3)
    assert T.q_alpha_exact() == (1.0, 0.0)
    assert T.v_sampler(30.0, 3, 1.0, 30) == pytest.approx(4.0)
    assert T.v_reexec(10.0, 1.5, 2.0) == pytest.approx(17.0)


def test_d2_coalition_is_sum_symbolic():
    b1, b2, c1, c2, p1, p2, q1, q2, a1, a2, L1, L2 = sp.symbols("b1 b2 c1 c2 p1 p2 q1 q2 a1 a2 L1 L2", positive=True)
    # under A1-A3 each member's payoff is its own D1 term; the coalition payoff is their sum
    coal = (b1 * c1 - p1 * (q1 - a1) * L1) + (b2 * c2 - p2 * (q2 - a2) * L2)
    assert sp.expand(coal - sum([b1 * c1 - p1 * (q1 - a1) * L1, b2 * c2 - p2 * (q2 - a2) * L2])) == 0
    m = [(0.3, 5.0, 0.2, 0.9, 0.01, 40.0), (0.5, 2.0, 0.1, 0.6, 0.02, 10.0)]
    assert T.coalition_gain(m) == pytest.approx(sum(T.gain(*x) for x in m))


def test_d4_d5_square_root_rule_symbolic():
    a1, a2, a3, Lam, mu = sp.symbols("a1 a2 a3 Lambda mu", positive=True)
    A = [a1, a2, a3]
    s = sum(sp.sqrt(x) for x in A)
    Lstar = [Lam * sp.sqrt(x) / s for x in A]                          # D4
    assert sp.simplify(sum(Lstar) - Lam) == 0                           # budget
    # stationarity of Σ a_j/L_j + μ(Σ L_j − Λ): a_j / L_j² equal for all j
    ratios = [sp.simplify(x / Lj ** 2) for x, Lj in zip(A, Lstar)]
    assert sp.simplify(ratios[0] - ratios[1]) == 0 and sp.simplify(ratios[1] - ratios[2]) == 0
    V = sp.simplify(sum(x / Lj for x, Lj in zip(A, Lstar)))
    assert sp.simplify(V - s ** 2 / Lam) == 0                           # D5


def test_d4_python_and_waterfill():
    a = [4.0, 1.0, 9.0]
    L = T.stakes_sqrt_rule(a, 60.0)
    assert L == pytest.approx([20.0, 10.0, 30.0])
    assert T.verification_cost(a, L) == pytest.approx(T.v_star(a, 60.0))
    W = T.stakes_waterfill(a, 60.0, P=[0.0, 15.0, 0.0])                # floor binds on sub-job 2
    assert W[1] == pytest.approx(15.0) and sum(W) == pytest.approx(60.0)
    assert W[0] / W[2] == pytest.approx(2 / 3)                          # rest still in √a ratio


def test_d6_ledger_identity_symbolic():
    P1, P2, P3, B1 = sp.symbols("P1 P2 P3 B1", positive=True)
    # chain s1 -> s2 -> s3, fraud at s1: desc = {s2, s3}
    req = (P1 + P2 + P3) - P1 + (P1 + P2 + P3) - sp.Min(B1, P2 + P3)
    assert sp.simplify(req.subs(B1, P2 + P3 + 1) - (P1 + P2 + P3)) == 0   # floor met: pays once
    floor = P2 + P3                                                       # D6
    assert sp.simplify(req.subs(B1, floor) - (P1 + P2 + P3)) == 0


def test_d6_python_settlement():
    sub = ["s1", "s2", "s3"]
    down = {"s1": ["s2"], "s2": ["s3"]}
    P = {"s1": 3.0, "s2": 2.0, "s3": 1.0}
    assert T.bond_floor(down, P, "s1") == 3.0 and T.bond_floor(down, P, "s3") == 0.0
    B = {s: T.bond_floor(down, P, s) for s in sub}
    for fr in sub:
        led = T.settle_with_fraud(sub, down, P, B, fr)
        assert led.requester == pytest.approx(6.0)                       # requester fairness
        for s in sub:
            if s != fr:
                assert led.providers[s] == P[s]                          # provider fairness
        assert led.treasury >= -1e-12
    low = dict(B, s1=1.0)                                                # below the floor
    assert T.settle_with_fraud(sub, down, P, low, "s1").requester > 6.0


def test_d7_scale_free_symbolic():
    c1, c2 = sp.symbols("c1 c2", positive=True)
    pstar = beta * c1 / ((q - a) * kappa * c1)                          # L_j = κ c_j in D3
    assert sp.diff(sp.simplify(pstar), c1) == 0                          # independent of the split
    ps = sp.Symbol("pstar", positive=True)
    K = 2
    total = ps * (rho * c1 + v0) + ps * (rho * c2 + v0)
    assert sp.expand(total - (ps * rho * (c1 + c2) + ps * K * v0)) == 0
    assert T.overhead(3, 2.0, 0.1, 5.0, 1.0) == pytest.approx(3 * 2.0 + 0.1 * 3 * 5.0 + 1.0)


def test_d8_best_k():
    assert T.best_K({1: 10.0, 2: 6.0, 3: 5.5}, {1: 0.0, 2: 1.0, 3: 3.0}, w=1.0) == 2
    assert T.best_K({1: 10.0, 2: 6.0}, {1: 0.0, 2: 4.0}, w=1.0) == 1   # tie -> smaller K


def test_d9_d10_d11_symbolic():
    t = sp.Symbol("t", positive=True)
    dens = lam * sp.exp(-lam * t)
    pc = 1 - sp.integrate(dens, (t, 0, d))
    assert sp.simplify(pc - sp.exp(-lam * d)) == 0                                   # D9
    mean_trunc = sp.integrate(t * dens, (t, 0, d)) / (1 - sp.exp(-lam * d))
    d10 = 1 / lam - d * sp.exp(-lam * d) / (1 - sp.exp(-lam * d))
    assert sp.simplify(mean_trunc - d10) == 0                                         # D10
    for lv, dv in [("1/100", 30), ("1/2", 2), ("1/1000000000", 5)]:
        ex = {lam: sp.Rational(lv), d: sp.Integer(dv)}
        lf, df = float(sp.Rational(lv)), float(dv)
        d10v = float(d10.subs(ex).evalf(60))
        assert T.p_complete(lf, df) == pytest.approx(math.exp(-lf * df))
        assert T.work_lost_given_departure(lf, df) == pytest.approx(d10v, rel=1e-6)
        d11v = float(((1 - sp.exp(-lam * d)) * (d10 + 3)).subs(ex).evalf(60))
        assert T.departure_cost(lf, df, 3.0) == pytest.approx(d11v, rel=1e-6)          # D11


def test_empirical_survival_matches_exponential():
    lv, dv = 0.1, 7.0
    s, lost = T.work_lost_empirical(lambda x: math.exp(-lv * x), dv)
    assert s == pytest.approx(T.p_complete(lv, dv))
    assert lost == pytest.approx(T.work_lost_given_departure(lv, dv), rel=1e-4)
