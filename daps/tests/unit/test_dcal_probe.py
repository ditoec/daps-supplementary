"""tools/dcal_probe.py: the fit is a pure function of measurements; the push and sub-job probes run against local
stand-ins (a loopback hand-off server, the fake ComfyUI worker). No value here is a measurement of the pool."""
import importlib.util
import json
import sys
from pathlib import Path

import pytest

from daps import handoff
from tests.unit.fakecomfy import FakeComfy

spec = importlib.util.spec_from_file_location("dcal_probe", Path(__file__).resolve().parents[2] / "tools" / "dcal_probe.py")
dp = importlib.util.module_from_spec(spec)
sys.modules["dcal_probe"] = dp
spec.loader.exec_module(dp)


def links(mbps=1000.0, rtt=0.5):
    g = {"up_mbps": {"median": mbps}, "down_mbps": {"median": mbps}}
    return {"pairs": {"a|b": {"goodput": {"50MB": g}, "rtt_ms": {"median": rtt}}}}


def measure(wall, exe, push_times):
    return {"label": "x", "sj": {"wall_s": wall, "exec_s": exe, "poll_s": 0.05, "n": len(wall)},
            "push": {"1.5": {"bytes": 1_500_000, "times_s": push_times}}}


def test_fit_is_wall_minus_exec_and_excess_over_the_transfer_term():
    # transfer term of D at 1000 Mb/s and 0.5 ms: 0.00025 + 1.5e6*8/1e9 = 0.01225 s; pushes take 0.05 s
    out = dp.fit([measure([0.30, 0.32, 0.34], [0.10, 0.10, 0.10], [0.05, 0.05, 0.05])], links(), "a", "b")
    assert out["params"]["o_sj_s"] == pytest.approx(0.22)
    assert out["params"]["o_ho_s"] == pytest.approx(0.05 - 0.01225)
    assert out["params"]["n_rtt"] == 0.5
    assert out["inputs"]["link_pair"] == "a|b"


def test_fit_never_goes_negative_when_the_model_overestimates():
    out = dp.fit([measure([0.10], [0.12], [0.001])], links(mbps=10.0, rtt=50.0), "a", "b")
    assert out["params"]["o_sj_s"] == 0.0 and out["params"]["o_ho_s"] == 0.0


def test_fit_needs_the_pair():
    with pytest.raises(SystemExit):
        dp.fit([measure([0.3], [0.1], [0.05])], links(), "a", "zzz")


def test_push_probe_against_a_loopback_hand_off_server(tmp_path):
    srv = handoff.Server(handoff.Store(tmp_path / "in"), "127.0.0.1", 0)
    host, port = srv.start()
    try:
        res = dp.measure_push(f"{host}:{port}", [0.05, 0.2], 3)
    finally:
        srv.stop()
    assert set(res) == {"0.05", "0.2"}
    for d in res.values():
        assert len(d["times_s"]) == 3 and all(t > 0 for t in d["times_s"]) and d["bytes"] > 0
    assert res["0.2"]["bytes"] > res["0.05"]["bytes"]


def test_sub_job_probe_against_the_fake_worker(tmp_path):
    f = FakeComfy(tmp_path / "w", node_sleep_s=0.01)
    try:
        res = dp.measure_sj(f.url, "127.0.0.1:1", 3, 0.01)
    finally:
        f.stop()
    assert res["n"] == 3 and len(res["wall_s"]) == 3
    assert all(w > 0 for w in res["wall_s"])
