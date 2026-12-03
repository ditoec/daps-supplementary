"""Placement policies (runbook 3.5) on hand-built and synthetic cases."""
import math

import pytest

from daps import partition, policies, workloads
from daps.policies.heft import heft
from daps.policies.heftm import heftm
from tests.unit import synth

# ---------------------------------------------------------------- P3: Topcuoglu et al. (2002) Fig. 2
FIG2_W = [[14, 16, 9], [13, 19, 18], [11, 13, 19], [13, 8, 17], [12, 13, 10], [13, 16, 9], [7, 15, 11],
          [5, 11, 14], [18, 12, 20], [21, 7, 16]]
FIG2_E = {(1, 2): 18, (1, 3): 12, (1, 4): 9, (1, 5): 11, (1, 6): 14, (2, 8): 19, (2, 9): 16, (3, 7): 23,
          (4, 8): 27, (4, 9): 23, (5, 9): 13, (6, 8): 15, (7, 10): 17, (8, 10): 11, (9, 10): 13}


def test_heft_reproduces_topcuoglu_fig2():
    """The sample DAG of Fig. 2 (10 tasks, 3 processors): ranks, order and the HEFT schedule
    with makespan 80 (Fig. 4(a)); data as in the mackncheesiest/heft reproduction of the example."""
    r = heft(10, {(a - 1, b - 1): c for (a, b), c in FIG2_E.items()}, FIG2_W)
    assert r["makespan"] == 80
    expect_rank = [108.0, 77.0, 80.0, 80.0, 69.0, 63.333, 42.667, 35.667, 44.333, 14.667]
    assert [round(x, 3) for x in r["rank"]] == expect_rank
    assert [i + 1 for i in r["order"]] == [1, 3, 4, 2, 5, 6, 9, 7, 8, 10]
    sched = {i + 1: (r["proc"][i] + 1, r["start"][i], r["finish"][i]) for i in range(10)}
    assert sched == {1: (3, 0, 9), 2: (1, 27, 40), 3: (3, 9, 28), 4: (2, 18, 26), 5: (3, 28, 38),
                     6: (2, 26, 42), 7: (3, 38, 49), 8: (1, 57, 62), 9: (2, 56, 68), 10: (2, 73, 80)}


def test_heft_insertion_fills_a_gap():
    # a -> c (long comm), b independent; with insertion, b fills the idle gap before c on p0
    W = [[1, 100], [1, 100], [1, 100]]
    r = heft(3, {(0, 2): 5}, W)
    assert r["proc"] == [0, 0, 0]
    assert r["makespan"] == 3


# ---------------------------------------------------------------- P4: HEFTM (Kulagina et al.)
def test_heftm_matches_heft_order_with_ample_memory():
    E = {(a - 1, b - 1): c for (a, b), c in FIG2_E.items()}
    m = [[0] * 3 for _ in range(10)]
    r = heftm(10, E, FIG2_W, m, [1e9] * 3, [1e9] * 3, beta=1.0)
    assert r["valid"]
    # bottom levels with w = mean cost equal HEFT's upward ranks, so the order is HEFT's
    assert [i + 1 for i in r["order"]] == [1, 3, 4, 2, 5, 6, 9, 7, 8, 10]


def test_heftm_memory_constraint_moves_task():
    # one task; p0 faster but too small
    r = heftm(1, {}, [[1, 2]], [[10, 10]], M=[5, 20], MC=[0, 0], beta=1.0)
    assert r["valid"] and r["proc"] == [1]
    r = heftm(1, {}, [[1, 2]], [[10, 10]], M=[5, 5], MC=[0, 0], beta=1.0)
    assert not r["valid"] and r["makespan"] == math.inf


def test_heftm_evicts_largest_pending_file_into_buffer():
    # 0 -> 2 (big file), 1 -> 3; only processor 0 usable; running 1 needs eviction of 0's output
    W = [[1, 1e9], [1, 1e9], [1, 1e9], [1, 1e9]]
    m = [[1, 1], [6, 6], [1, 1], [1, 1]]
    c = {(0, 2): 5, (1, 3): 1}
    r = heftm(4, c, W, m, M=[10, 10], MC=[5, 0], beta=1.0)
    assert r["valid"] and r["proc"][0] == r["proc"][1] == 0
    assert (1, 0, (0, 2)) in r["evicted"]          # task 1 on p0 evicted file (0,2) to the buffer
    # Step 1: task 2's input is no longer in p0's memory, so p0 is invalid for it -> p1
    assert r["proc"][2] == 1
    # buffer too small to take the file: task 1 cannot evict on p0 and goes to p1
    r2 = heftm(4, c, W, m, M=[10, 10], MC=[4, 0], beta=1.0)
    assert r2["valid"] and r2["proc"][1] == 1


# ---------------------------------------------------------------- DAPS policies on workloads
POOL = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("c", "o3", "slow", 32), ("v1", "o4", "fast", 24),
        ("v2", "o5", "slow", 24)]


def setup(spec=POOL, link="home100m40ms", **vkw):
    prov = synth.pool(spec)
    return prov, synth.state(link, prov, **vkw)


@pytest.mark.parametrize("name", policies.NAMES)
@pytest.mark.parametrize("wid", workloads.WORKFLOW_IDS)
def test_every_plan_is_vram_feasible_or_flagged(name, wid):
    prov, st = setup()
    dag = workloads.load(wid)
    plan = policies.get(name).place(dag, prov, st)
    est = partition.Estimator(dag, {p.id: p for p in prov}, st)
    if plan.feasible:
        assert not plan.violations
        assert sorted(plan.node_assign) == sorted(dag.compute_nodes())
        for sj in plan.subjobs:
            assert est.fits(frozenset(sj.nodes), sj.provider)
        assert dag.check_assignment(plan.node_assign) == []
    else:
        assert plan.violations


def test_capacity_case_split_avoids_offloading_and_oversize_is_flagged():
    """W5 with synthetic sizes: the UNet (20 GB) and T5 (9 GB) do not fit one 24 GB card together.
    Whole-job P0 runs it with offloading (an eviction); D's plan is feasible and its estimated
    makespan is no worse than P0's on this pool.
    On caps below a single node's need, every plan is flagged infeasible."""
    spec = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("v", "o3", "fast", 24)]
    prov, st = setup(spec)
    dag = workloads.load("W5")
    p0 = policies.get("P0").place(dag, prov, st)
    d = policies.get("D").place(dag, prov, st)
    assert p0.feasible and p0.K == 1 and p0.evictions >= 1
    assert d.feasible and d.makespan <= p0.makespan + 1e-9
    small = [("a", "o1", "fast", 16), ("b", "o2", "fast", 16), ("v", "o3", "fast", 16)]
    prov2, st2 = setup(small)
    for name in policies.NAMES:
        plan = policies.get(name).place(dag, prov2, st2)
        assert not plan.feasible and any("VRAM" in v or "hold" in v or "constraints" in v for v in plan.violations), name


def test_known_optimum_fast_provider_for_linear_w1():
    spec = [("fast1", "o1", "fast", 24), ("slow1", "o2", "slow", 24), ("v", "o3", "fast", 24),
            ("v2", "o4", "slow", 24)]
    prov, st = setup(spec, settlement_fee=100.0)    # a cut costs a sub-job's settlement
    plan = policies.get("D").place(workloads.load("W1"), prov, st)
    assert plan.feasible and {sj.provider for sj in plan.subjobs} == {"fast1"}
    assert plan.K == 1                                    # nothing to gain by splitting a linear job
    p0 = policies.get("P0").place(workloads.load("W1"), prov, st)
    assert [sj.provider for sj in p0.subjobs] == ["fast1"]


def test_verifier_independence_is_enforced_and_flagged():
    # only one verifier-capable provider whose owner is not o1: if D uses a provider of owner o2,
    # the verifier must not be o2's
    spec = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24, {"can_verify": True}),
            ("v", "o2", "fast", 24, {"can_verify": True})]
    prov, st = setup(spec)
    dag = workloads.load("W1")
    d = policies.get("D").place(dag, prov, st)
    owners = d.owners({p.id: p for p in prov})
    for sj in d.subjobs:
        assert sj.verifier is not None and {p.id: p for p in prov}[sj.verifier].owner not in owners
    # a pool where every verifier shares an owner with the only provider: flagged infeasible
    spec2 = [("a", "o1", "fast", 24), ("v", "o1", "fast", 24)]
    prov2, st2 = setup(spec2)
    for name in ("D", "P0", "P3"):
        plan = policies.get(name).place(dag, prov2, st2)
        assert not plan.feasible and any("verifier" in v or "constraints" in v for v in plan.violations)
    assert policies.get("D-ver").place(dag, prov2, st2).feasible   # the ablation drops the constraint


def test_calibrated_pair_required():
    prov, st = setup(calibrated_pairs={("fast", "fast")})
    plan = policies.get("D").place(workloads.load("W2"), prov, st)
    assert plan.feasible
    assert all({p.id: p for p in prov}[sj.provider].device == "fast" for sj in plan.subjobs)


def test_bond_floor_checked_exactly():
    spec = [("a", "o1", "fast", 24, {"max_bond": 0.0}), ("b", "o2", "fast", 24, {"max_bond": 0.0}),
            ("v", "o3", "fast", 24)]
    prov, st = setup(spec)
    dag = workloads.load("W3")
    # force a split: P2 round robin puts branches on a and b, so sub-jobs with downstream payments exist
    plan = policies.get("P2").place(dag, prov, st)
    if plan.K > 1 and any(sj.downstream for sj in plan.subjobs):
        assert not plan.feasible and any("bond floor" in v for v in plan.violations)
    for sj in plan.subjobs:
        assert sj.bond_floor == pytest.approx(sum(s.payment for s in plan.subjobs if s.id in _desc(plan, sj.id)))


def _desc(plan, sid):
    by = {s.id: s for s in plan.subjobs}
    out, stack = set(), list(by[sid].downstream)
    while stack:
        d = stack.pop()
        if d not in out:
            out.add(d)
            stack += by[d].downstream
    return out


def test_departure_term_avoids_leaving_provider():
    spec = [("a", "o1", "fast", 24, {"departure_rate": 0.5}), ("b", "o2", "fast", 24), ("v", "o3", "fast", 24)]
    prov, st = setup(spec, replace_delay_s=100.0, settlement_fee=100.0)
    dag = workloads.load("W1")
    d = policies.get("D").place(dag, prov, st)
    assert {sj.provider for sj in d.subjobs} == {"b"}
    assert d.expected_departure_delay_s == 0.0


def test_ablations():
    prov, st = setup(settlement_fee=5.0)
    dag = workloads.load("W3")
    assert policies.get("D-part").place(dag, prov, st).K == 1
    dver = policies.get("D-ver").place(dag, prov, st)
    assert all(sj.verifier is None for sj in dver.subjobs)
    for a in ("res", "link", "set", "avail"):
        assert policies.get(f"D-{a}").name == f"D-{a}"
        assert policies.get(f"D−{a}").place(dag, prov, st).subjobs
    with pytest.raises(KeyError):
        policies.get("P9")


def test_settlement_term_reduces_cuts():
    prov, st = setup(settlement_fee=0.0)
    dag = workloads.load("W3")
    free = policies.get("D").place(dag, prov, st)
    costly = policies.get("D").place(dag, prov, synth.state("home100m40ms", prov, settlement_fee=1e6))
    assert costly.K <= free.K


def test_subjob_levels_split_aba_pattern():
    dag = workloads.load("W1")
    # sampler on a, decode on b, save back on a -> three sub-jobs, acyclic
    assign = {n: "a" for n in dag.compute_nodes()}
    assign["8"] = "b"
    groups = partition.subjob_groups(dag, assign)
    assert [(p, lv) for p, lv, _ in groups] == [("a", 0), ("b", 1), ("a", 2)]


def test_policies_do_not_mutate_state():
    prov, st = setup()
    before = (dict(st.busy_until), {k: dict(v) for k, v in st.resident.items()})
    for name in policies.NAMES:
        policies.get(name).place(workloads.load("W4"), prov, st)
    assert before == (dict(st.busy_until), {k: dict(v) for k, v in st.resident.items()})


def test_residency_prefers_warm_provider():
    spec = [("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("v", "o3", "fast", 24)]
    prov, st = setup(spec, link="local", settlement_fee=100.0)
    from collections import OrderedDict
    st.resident["b"] = OrderedDict({"sd_xl_base_1.0.safetensors": 7.0})
    plan = policies.get("D").place(workloads.load("W1"), prov, st)
    assert {sj.provider for sj in plan.subjobs} == {"b"}
    # P5 decides per unit: the sampler (which needs the SDXL checkpoint) goes to the warm provider;
    # model-less units go to the earliest-free one
    assert policies.get("P5").place(workloads.load("W1"), prov, st).node_assign["3"] == "b"


@pytest.mark.parametrize("name", policies.NAMES)
def test_plans_rewrite_into_subworkflows(name):
    from daps import rewrite
    prov, st = setup(settlement_fee=0.0)
    dag = workloads.load("W4")
    plan = policies.get(name).place(dag, prov, st)
    if not plan.feasible:
        pytest.skip("infeasible plan")
    subs = rewrite.split(dag, plan.partition_of(), "job-x")
    assert set(subs) == {sj.id for sj in plan.subjobs}
    for sj in plan.subjobs:
        assert set(subs[sj.id].upstream) == set(sj.upstream)
