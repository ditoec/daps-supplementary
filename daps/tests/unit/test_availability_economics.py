"""availability.py (trace-driven part) and economics.py on synthetic data."""
import json
import math

import numpy as np
import pytest

from daps import availability as A
from daps import economics as E


def test_trace_events_history_and_rate():
    tr = A.Trace((0.0, 100.0), {"p1": [(10.0, 20.0), (50.0, 60.0)], "p2": []})
    tr.validate()
    ev = tr.events()
    assert [(e.t, e.kind) for e in ev if e.provider == "p1"] == [(10.0, "reclaim"), (20.0, "return"),
                                                                 (50.0, "reclaim"), (60.0, "return")]
    lens, dep = tr.available_intervals("p1")
    assert lens == [10.0, 30.0, 40.0] and dep == 2
    h = A.history(tr)
    assert h["p1"]["lambda"] == pytest.approx(2 / 80.0)
    assert h["p2"]["lambda"] == 0.0 and h["p2"]["intervals"] == [100.0]
    assert not tr.available_at("p1", 15.0) and tr.available_at("p1", 20.0)
    assert tr.next_reclaim("p1", 10.0) == 50.0 and tr.next_reclaim("p1", 55.0) == math.inf
    with pytest.raises(ValueError):
        A.Trace((0, 10), {"x": [(5, 3)]}).validate()


def test_trace_file_round_trip(tmp_path):
    p = tmp_path / "trace.json"
    p.write_text(json.dumps({"schema": "daps.availability_trace/v1", "source": "synthetic", "window": [0, 10],
                             "providers": {"a": [[1, 2]]}}))
    assert A.Trace.load(p).off == {"a": [(1, 2)]}


def test_exponential_fit_and_survival():
    rng = np.random.default_rng(7)
    tr = A.synthetic_onoff(rng, ["a"], (0.0, 2e6), mean_on=100.0, mean_off=10.0, shape=1.0)
    lens, dep = tr.available_intervals("a")
    lam = A.rate_mle(lens, dep)
    assert lam == pytest.approx(1 / 100.0, rel=0.05)
    ks = A.ks_exponential(lens[:-1])
    assert ks["D"] < 0.05 and (ks["p"] is None or ks["p"] > 0.001)
    weib = A.synthetic_onoff(rng, ["a"], (0.0, 2e6), mean_on=100.0, mean_off=10.0, shape=3.0)
    assert A.ks_exponential(weib.available_intervals("a")[0][:-1])["D"] > 0.1   # rejected fit
    S = A.survival([1.0, 2.0, 3.0, 4.0])
    assert S(0.5) == 1.0 and S(2.0) == 0.5 and S(5.0) == 0.0


def test_prices_must_be_dated_and_sourced(tmp_path):
    from daps import paths
    ex = json.loads((paths.CONFIGS / "prices.example.json").read_text())
    p = tmp_path / "prices.json"
    p.write_text(json.dumps(ex))
    with pytest.raises(E.PriceError, match="missing"):
        E.load_prices(p)                         # the example has no values: refused
    ok = {"schema": E.SCHEMA, "prices": [{"id": "el", "kind": "electricity_per_kwh", "value": 2.0, "currency": "X",
                                          "source_url": "https://example.org/tariff", "date": "2026-11-30"}]}
    p.write_text(json.dumps(ok))
    assert E.load_prices(p)["el"].value == 2.0


def test_energy_integration_and_run_economics(tmp_path):
    samples = [(0.0, 100.0), (1.0, 100.0), (2.0, 300.0), (3.0, 300.0)]
    assert E.energy_j(samples, 0.0, 3.0) == pytest.approx(100 + 200 + 300)
    assert E.energy_j(samples, 0.5, 1.5) == pytest.approx(50 + 0.5 * (100 + 200) / 2)
    run = tmp_path / "20270101-wpD3-test-01"
    run.mkdir()
    (run / "power.csv").write_text("t_s,power_w\n" + "\n".join(f"{t},{w}" for t, w in samples))
    (run / "summary.json").write_text(json.dumps({"run_id": run.name, "jobs": [{
        "job_id": "j1", "start_s": 0.0, "end_s": 3.0, "settlement_fee": 0.5, "single_gpu_s": 3600.0,
        "subjobs": [{"payment": 4.0, "p": 0.5, "verifier_fee": 2.0, "start_s": 0.0, "end_s": 3.0}]}]}))
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({"schema": E.SCHEMA, "prices": [
        {"id": "el", "kind": "electricity_per_kwh", "value": 2.0, "currency": "X", "source_url": "u", "date": "d"},
        {"id": "gpu", "kind": "cloud_gpu_per_hour", "value": 3.0, "currency": "X", "source_url": "u", "date": "d"}]}))
    out = E.economics_for_runs([run.name], prices, "el", "gpu", runs=tmp_path)
    job = out["runs"][0]["jobs"][0]
    assert job["energy_j"] == pytest.approx(600.0)
    assert job["requester_cost"] == pytest.approx(4.0 + 0.5 + 0.5 * 2.0)
    assert job["provider_earnings_per_idle_hour"][0] == pytest.approx((4.0 - E.kwh(600.0) * 2.0) / (3 / 3600))
    assert job["cloud_cost"] == pytest.approx(3.0)
