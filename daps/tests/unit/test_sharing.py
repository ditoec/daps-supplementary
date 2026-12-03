"""Sharing modes M0/M1/M3 (runbook 3.13) on fakes, and E_m (DAPS manuscript Equation 7). Synthetic inputs."""
import math

import pytest

from daps import handoff, memcap, sharing, theory, workloads
from tests.unit.fakecomfy import FakeComfy


def test_modes_and_mps_refused():
    assert sharing.mode("M1", 3).label == "M1x3"
    with pytest.raises(ValueError, match="MPS"):
        sharing.mode("M2", 2)
    for bad in (("M1", 5), ("M3", 3), ("M0", 2)):
        with pytest.raises(ValueError):
            sharing.mode(*bad)


def test_m1_launch_plan():
    m = sharing.mode("M1", 3)
    plan = sharing.m1_launch_plan(m, "main.py", "127.0.0.1", [47121, 47122, 47123], cap_each_gb=24, total_gb=120,
                                  port_range=(47100, 47199))
    assert [p["slot"] for p in plan] == [0, 1, 2]
    for p in plan:
        assert p["env"]["DAPS_MEM_CAP_GB"] == "24" and "--reserve-vram" in p["cmd"]
        assert p["cmd"][p["cmd"].index("--listen") + 1] == "127.0.0.1"
        assert p["env"]["DAPS_SHARING_MODE"] == "M1"
    assert len({p["env"]["DAPS_HANDOFF_DIR"] for p in plan}) == 3
    with pytest.raises(ValueError, match="exceeds"):
        sharing.m1_launch_plan(sharing.mode("M1", 4), "main.py", "127.0.0.1", [1, 2, 3, 4], 32, 120)
    with pytest.raises(Exception):
        sharing.m1_launch_plan(m, "main.py", "0.0.0.0", [1, 2, 3], 24, 120)


def test_m3_batches_only_seed_differences():
    a = workloads.instantiate("W1", "same prompt", 1, "ja")
    b = workloads.instantiate("W1", "same prompt", 2, "jb")
    c = workloads.instantiate("W1", "another prompt", 3, "jc")
    assert sharing.batchable(a, b) and not sharing.batchable(a, c)
    wf, meta = sharing.batch_jobs(sharing.mode("M3", 2), [("ja", a), ("jb", b)])
    assert wf["5"]["inputs"]["batch_size"] == 2
    assert [m["batch_index"] for m in meta] == [0, 1] and meta[0]["batch_seed"] == 1
    with pytest.raises(ValueError, match="more than its seed"):
        sharing.batch_jobs(sharing.mode("M3", 2), [("ja", a), ("jc", c)])


def test_mode_is_part_of_the_commitment():
    d = {"3.0=>s1": "ab" * 32}
    m0 = handoff.subjob_commitment(d, None, sharing.commitment_meta(sharing.mode("M0")))
    m1 = handoff.subjob_commitment(d, None, sharing.commitment_meta(sharing.mode("M1", 2), slot=1))
    assert m0 != m1 != handoff.subjob_commitment(d)
    # the hand-off digest is still provable against the root with metadata
    meta = sharing.commitment_meta(sharing.mode("M1", 2), slot=1)
    from trajver.commit import verify_inclusion
    proof = handoff.handoff_proof(d, None, "3.0=>s1", meta)
    assert verify_inclusion(handoff.handoff_leaf("3.0=>s1", d["3.0=>s1"]),
                            [(s, bytes.fromhex(x)) for s, x in proof], bytes.fromhex(m1))


def test_run_jobs_on_fake_m1_workers(tmp_path):
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    fakes = [FakeComfy(tmp_path / f"s{i}", node_sleep_s=0.01) for i in range(2)]
    try:
        jobs = [(f"j{i}", workloads.instantiate("W1", "p", i, f"j{i}")) for i in range(4)]
        m1 = sharing.run_jobs([f.url for f in fakes], jobs, poll_s=0.005)
        m0 = sharing.run_jobs([fakes[0].url], jobs, poll_s=0.005)
        assert m1["n_ok"] == m0["n_ok"] == 4 and m1["n_failed"] == 0
        assert {j.worker for j in m1["jobs"]} == {0, 1}
        assert sharing.throughput_gain(m1, m0) > 0
        assert m1["latency_p50_s"] > 0 and m1["latency_p95_s"] >= m1["latency_p50_s"]
    finally:
        for f in fakes:
            f.stop()
        memcap.reset()


def test_e_m_equation_7():
    # synthetic: one attack (β, r), honest per-step rate α_s; φ* minimizes p*(k)(k + c0)/T over k
    att = [(0.5, 0.6)]
    pk = lambda k: theory.p_star_sampler_mode(k, att, 0.01, P=10, B=20, c=10)  # noqa: E731
    phi, k = theory.phi_star(pk, range(1, 11), c0=1.0, T=30)
    assert k in range(1, 11)
    assert phi == pytest.approx(min(pk(j) * (j + 1.0) / 30 for j in range(1, 11)))
    assert theory.effective_capacity(1.8, phi) == pytest.approx(1.8 / (1 + phi))
    # a mode whose variation makes the attack undeterrable at every k: no sellable verified capacity
    undeterrable = lambda k: math.inf  # noqa: E731
    phi2, k2 = theory.phi_star(undeterrable, range(1, 5), 1.0, 30)
    assert math.isinf(phi2) and k2 is None and theory.effective_capacity(2.0, phi2) == 0.0
