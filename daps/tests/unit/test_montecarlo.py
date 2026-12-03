"""Monte Carlo against each closed form within its CI (spec §10). Inputs are arbitrary test values."""
import numpy as np
import pytest

Z = 3.29   # 99.9 %: see Estimate.inside_at

from daps import montecarlo as MC
from daps import theory as T

N = 200_000


@pytest.fixture
def rng():
    return np.random.default_rng(20261130)


def test_d1_per_subjob_and_sampler_through_esj_cell(rng):
    assert MC.subjob_gain(rng, beta=0.4, c=10, p=0.2, q=0.9, alpha=0.05, L=30, n=N).inside_at(Z)
    det, g = MC.sampler_subjob_detection(rng, p=0.3, k=3, T=30, r=0.4, alpha_s=0.01, beta=0.5, c=10, P=10, B=20, n=N)
    assert det.inside_at(Z) and g.inside_at(Z)


def test_d1_joint_workflow_is_sum_of_subjobs(rng):
    subs = [dict(beta=0.4, c=10, p=0.2, q=0.9, alpha=0.05, L=30), dict(beta=0.3, c=4, p=0.1, q=0.7, alpha=0.0, L=12)]
    # one provider per sub-job, each cheating alone: joint gain = sum (separability)
    assert MC.coalition(rng, subs, N).inside_at(Z)


@pytest.mark.parametrize("size", [2, 3])
def test_d2_coalitions(rng, size):
    members = [dict(beta=0.2 + 0.1 * i, c=5 + i, p=0.15, q=0.8 - 0.1 * i, alpha=0.02, L=20 + 5 * i) for i in range(size)]
    assert MC.coalition(rng, members, N).inside_at(Z)
    # AD7: a fabricated consistent pair is caught at the single-provider rate of the upstream member
    assert MC.coalition_detection_rate(rng, 0.8, N).inside_at(Z)


def test_d3_sqrt_rule_against_grid_search():
    for a in ([4.0, 1.0], [2.0, 5.0, 0.5]):
        Lg, vg = MC.stake_grid_search(a, 50.0, steps=400 if len(a) == 2 else 150)
        vs = T.v_star(a, 50.0)
        assert vs <= vg + 1e-12 and vg == pytest.approx(vs, rel=1e-2)
        Ls = T.stakes_sqrt_rule(a, 50.0)
        assert Ls == pytest.approx(Lg, rel=0.05)


def test_d4_fraud_at_every_position():
    subs = ["s0", "s1", "s2", "s3"]
    down = {"s0": ["s1", "s2"], "s1": ["s3"], "s2": ["s3"]}
    P = {"s0": 4.0, "s1": 2.0, "s2": 3.0, "s3": 1.0}
    B = {s: T.bond_floor(down, P, s) for s in subs}
    for row in MC.fraud_every_position(subs, down, P, B):
        assert row["requester_pays_once"] and row["honest_paid"] and row["floor_met"] and row["treasury"] >= -1e-9


def test_departure_model_exponential_and_trace(rng):
    pc, lost, cost = MC.departures_exponential(rng, lam=0.05, d=12.0, delta=4.0, n=N)
    assert pc.inside_at(Z) and lost.inside_at(Z) and cost.inside_at(Z)
    trace = rng.exponential(30.0, 5000)            # synthetic available-interval lengths
    pc2, lost2 = MC.departures_trace(rng, trace, d=10.0, n=N)
    assert pc2.inside_at(Z) and lost2.inside_at(Z)
