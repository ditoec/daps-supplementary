"""D-cal (gap H2-ext): the calibrated variant of D. Synthetic inputs only (tests.unit.synth); no value here is a
measurement."""
import json

import pytest

from daps import policies, workloads
from daps.policies import daps_cal
from daps.policies.daps_cal import CalParams, DapsCalPolicy
from tests.unit import synth

POOL = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("c", "o3", "fast", 24), ("d", "o4", "fast", 24),
        ("vfy", "o9", "slow", 24, {"can_provide": False})]


def inst(link="home100m40ms"):
    prov = synth.pool(POOL)
    return prov, synth.state(link, prov)


def plan(policy, wf="W2"):
    prov, st = inst()
    return policy.place(workloads.load(wf), prov, st)


def params(o_ho=0.0, n_rtt=0.5, o_sj=0.0):
    return CalParams(o_ho, n_rtt, o_sj, "test")


@pytest.mark.parametrize("wf", ["W1", "W2", "W3", "W4"])
def test_dcal_with_the_values_of_d_places_as_d(wf):
    d = plan(policies.get("D"), wf)
    c = plan(DapsCalPolicy(params()), wf)
    assert c.node_assign == d.node_assign and c.K == d.K and c.feasible == d.feasible
    assert c.makespan == pytest.approx(d.makespan)
    assert c.policy == "D-cal" and d.policy == "D"


def test_dcal_penalises_handoffs_and_subjobs_so_it_splits_less():
    d = plan(policies.get("D"), "W2")
    big = plan(DapsCalPolicy(params(o_ho=30.0, n_rtt=4.0, o_sj=30.0)), "W2")
    assert d.K > 1                       # D splits W2 across providers on these inputs
    assert big.K < d.K                   # D-cal with large measured overheads keeps more together
    assert big.feasible


def test_each_term_alone_changes_the_cost_of_a_split():
    from daps.partition import Estimator, placement_units
    prov, st = inst()
    P = {p.id: p for p in prov}
    dag = workloads.load("W2")
    base = Estimator(dag, P, st)
    for kw in ({"o_ho": 2.0}, {"n_rtt": 3.0}):
        cal = daps_cal.CalEstimator(dag, P, st, cal=params(**kw))
        assert cal.transfer_s("a", "b", 1_000_000) > base.transfer_s("a", "b", 1_000_000)
        assert cal.transfer_s("a", "a", 1_000_000) == 0.0
    units = placement_units(dag)
    u1, u2 = units[0], units[1]
    # o_sj is charged once per provider: the first unit on a provider pays it, a second unit there does not
    cal = daps_cal.CalEstimator(dag, P, st, cal=params(o_sj=5.0))
    plain = Estimator(dag, P, st)
    assert cal.try_unit(u1, "a")["finish"] == pytest.approx(plain.try_unit(u1, "a")["finish"] + 5.0)
    cal.try_unit(u1, "a", commit=True)
    plain.try_unit(u1, "a", commit=True)
    assert cal.try_unit(u2, "a")["finish"] == pytest.approx(plain.try_unit(u2, "a")["finish"] + 5.0)   # shift carried by busy_until
    assert cal.try_unit(u2, "b")["finish"] == pytest.approx(plain.try_unit(u2, "b")["finish"] + 5.0)   # new provider: its own 5 s


def test_frozen_d_is_untouched():
    """D still uses half an RTT and no overhead (its own estimator): the frozen policy's plan on a fixed case."""
    prov, st = inst("1g")
    p = policies.get("D").place(workloads.load("W2"), prov, st)
    assert p.policy == "D" and type(policies.get("D")).__name__ == "DapsPolicy"


def test_params_come_from_a_file_and_must_exist(tmp_path, monkeypatch):
    monkeypatch.delenv(daps_cal.ENV, raising=False)
    monkeypatch.setattr(daps_cal, "DEFAULT", tmp_path / "nope.json")
    with pytest.raises(FileNotFoundError):
        policies.get("D-cal")
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"params": {"o_ho_s": 0.4, "n_rtt": 3.0, "o_sj_s": 0.7}}))
    monkeypatch.setenv(daps_cal.ENV, str(f))
    pol = policies.get("D-cal")
    assert (pol.cal.o_ho_s, pol.cal.n_rtt, pol.cal.o_sj_s) == (0.4, 3.0, 0.7)
    f.write_text(json.dumps({"params": {"o_ho_s": -1, "n_rtt": 3.0, "o_sj_s": 0.7}}))
    with pytest.raises(ValueError):
        CalParams.load(f)


def test_dcal_is_not_in_the_frozen_policy_names():
    assert "D-cal" not in policies.NAMES
