"""Simulator on hand-built cases (synthetic profiles; every expected value follows from the inputs)."""
import pytest

from daps import workloads
from daps.availability import Trace
from daps.partition import build_plan
from daps.policies.base import Policy
from daps.sim import Request, Simulator, poisson_arrivals
from tests.unit import synth


class Fixed(Policy):
    """Test policy: compute nodes -> provider by a function."""
    name = "fixed"

    def __init__(self, fn):
        self.fn = fn

    def place(self, dag, providers, state):
        P = self.providers(providers)
        assign = {n: self.fn(n, P) for n in dag.compute_nodes()}
        return build_plan(self.name, dag, P, state, assign)


def setup(spec, link="local", **vkw):
    prov = synth.pool(spec)
    st = synth.state(link, prov, **vkw)
    return prov, st


W1 = workloads.load("W1")
# synthetic: fast exec = 1 s per node, 10 s for the sampler; SDXL checkpoint 7 GB, load 7 s
W1_EXEC = 1 + 1 + 1 + 10 + 1 + 1       # nodes 5, 6, 7, 3, 8, 9
SDXL_LOAD = 7.0


def test_single_request_time_is_loads_plus_exec():
    prov, st = setup([("a", "o1", "fast", 24), ("v", "o2", "fast", 24)], p=0.0)
    sim = Simulator(prov, st, Fixed(lambda n, P: "a"))
    r = sim.run([Request("r1", 0.0, W1)])
    (req,) = r["requests"]
    assert req["served"] and req["latency"] == pytest.approx(W1_EXEC + SDXL_LOAD)
    assert r["loads"] == 1 and r["evictions"] == 0


def test_queueing_and_warm_residency():
    prov, st = setup([("a", "o1", "fast", 24), ("v", "o2", "fast", 24)], p=0.0)
    sim = Simulator(prov, st, Fixed(lambda n, P: "a"))
    r = sim.run([Request("r1", 0.0, W1), Request("r2", 0.0, W1)])
    lat = {x["id"]: x["latency"] for x in r["requests"]}
    assert lat["r1"] == pytest.approx(W1_EXEC + SDXL_LOAD)
    assert lat["r2"] == pytest.approx(2 * W1_EXEC + SDXL_LOAD)      # waits, then runs warm
    assert r["loads"] == 1


def test_transfer_delay_on_cut_edge():
    prov, st = setup([("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("v", "o3", "fast", 24)],
                     link="home100m40ms", p=0.0)
    sim = Simulator(prov, st, Fixed(lambda n, P: "b" if n in ("8", "9") else "a"))
    r = sim.run([Request("r1", 0.0, W1)])
    latent = 1 * 4 * 128 * 128 * 4                       # SDXL latent at 1024², float32 (nominal)
    tx = 0.040 / 2 + latent * 8 / 100e6
    # a: loads 7 + nodes 5,6,7,3 = 13; b: hand-off arrives, then loads SDXL (VAE) 7 + nodes 8,9 = 2
    assert r["requests"][0]["latency"] == pytest.approx(SDXL_LOAD + 13 + tx + SDXL_LOAD + 2)
    assert r["bytes"] == latent


def test_reclaim_mid_subjob_replaces_and_keeps_finished_work():
    prov, st = setup([("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("v", "o3", "fast", 24)],
                     p=0.0, replace_delay_s=2.0)
    # sampler side on a, decode side on b; b is reclaimed at t=21 (decode runs from 20 to 29)
    trace = Trace((0.0, 1000.0), {"b": [(21.0, 500.0)]})
    sim = Simulator(prov, st, Fixed(lambda n, P: "b" if n in ("8", "9") else "a"), trace=trace)
    r = sim.run([Request("r1", 0.0, W1)])
    subs = {s["id"]: s for s in r["subjobs"]}
    assert r["reclaims"] == 1 and r["replacements"] == 1
    assert r["work_lost_s"] == pytest.approx(1.0)
    first, second = subs["s0"], subs["s1"]
    assert first["attempts"] == 1 and first["finish"] == pytest.approx(20.0)   # finished work stays
    assert second["attempts"] == 2 and second["provider"] in ("a", "v")
    # re-placed after δ = 2 s at t = 23: hand-off re-sent (local link: 0 s), cold load 7 + 2 s
    assert r["requests"][0]["latency"] == pytest.approx(23 + (0 if second["provider"] == "a" else SDXL_LOAD) + 2)


def test_verification_and_settlement_delays():
    prov, st = setup([("a", "o1", "fast", 24), ("v", "o2", "slow", 24)], p=1.0, k=3, c0=0, T=30)
    sim = Simulator(prov, st, Fixed(lambda n, P: "a"), settle_delay_s=5.0)
    r = sim.run([Request("r1", 0.0, W1)])
    req = r["requests"][0]
    # verifier re-checks on the slow device: sampler sub-job -> (k + c0)/T of its exec there
    slow_exec = 3 * W1_EXEC
    assert r["verifications"] == 1
    assert r["providers"]["v"]["verify_s"] == pytest.approx(3 / 30 * slow_exec)
    assert req["settled"] == pytest.approx(req["complete"] + 3 / 30 * slow_exec + 5.0)


def test_unserved_when_nothing_fits_or_nothing_available():
    prov, st = setup([("a", "o1", "fast", 4), ("v", "o2", "fast", 4)])
    from daps import policies
    r = Simulator(prov, st, policies.get("D")).run([Request("r1", 0.0, W1)])
    assert r["unserved"] == 1 and not r["requests"][0]["served"]


def test_same_policy_code_and_poisson_load():
    import numpy as np
    from daps import policies
    prov, st = setup([("a", "o1", "fast", 24), ("b", "o2", "fast", 24), ("v", "o3", "slow", 24)],
                     link="home100m40ms", settlement_fee=1.0)
    ts = poisson_arrivals(np.random.default_rng(3), rate_per_s=0.02, horizon_s=500)
    assert ts == poisson_arrivals(np.random.default_rng(3), rate_per_s=0.02, horizon_s=500)   # seeded
    reqs = [Request(f"r{i}", t, workloads.load(["W1", "W2", "W4"][i % 3])) for i, t in enumerate(ts)]
    r = Simulator(prov, st, policies.get("D"), seed=1).run(reqs)
    assert all(x["served"] for x in r["requests"])
    for x in r["requests"]:
        assert x["complete"] >= x["arrival"]
