"""profile.py against a fake ComfyUI worker and a fake nvidia-smi (synthetic; no GPU)."""
import sys
from pathlib import Path

import pytest

from daps import memcap, workloads
from daps.comfyclient import ComfyClient
from daps.model import Profiles
from daps.partition import placement_units
from daps.profile import PowerSampler, profile_workflow, profiling_workflows
from tests.unit.fakecomfy import FakeComfy

FAKE_SMI = [sys.executable, str(Path(__file__).with_name("fake_nvidia_smi.py")), "-lms", "10", "--watts", "100"]


@pytest.fixture
def worker(tmp_path):
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    f = FakeComfy(tmp_path / "w", node_sleep_s=0.02)
    yield f
    f.stop()
    memcap.reset()


def test_profiling_workflows_isolate_each_unit():
    dag = workloads.load("W4")
    for unit in placement_units(dag):
        up, target = profiling_workflows(dag, unit, "prof", "127.0.0.1:1")
        classes = {n["class_type"] for n in target.values()}
        for n in unit:
            assert n in target                           # the unit itself
        others = set(dag.compute_nodes()) - set(unit)
        assert not (others & set(target))                # no other compute node is timed with it
        if up is not None:
            assert "DapsRecv" in classes
    # the ControlNet apply node is profiled together with its sampler (co-location)
    assert any(set(u) == {"21", "3"} for u in placement_units(dag))


def test_power_sampler_with_fake_nvidia_smi():
    import time
    with PowerSampler(command=FAKE_SMI) as s:
        t0 = time.monotonic()
        time.sleep(0.3)
        t1 = time.monotonic()
        time.sleep(0.05)
    w = s.window(t0, t1)
    assert w["n_samples"] >= 5
    assert w["energy_j"] == pytest.approx(100 * (t1 - t0), rel=0.05)
    assert w["peak_mem_gb"] == pytest.approx(2.0)


def test_power_sampler_falls_back_to_cgroup_memory(tmp_path):
    import time
    cg = tmp_path / "memory.current"
    cg.write_text(str(3 * 1024 ** 3))                    # 3 GiB resident in the container
    with PowerSampler(command=[*FAKE_SMI, "--mem", "[N/A]"], cgroup_mem=str(cg)) as s:
        t0 = time.monotonic()
        time.sleep(0.2)
        t1 = time.monotonic()
    assert s.window(t0, t1)["peak_mem_gb"] == pytest.approx(3.0)
    assert s.mem_source == "cgroup memory.current"
    with PowerSampler(command=[*FAKE_SMI, "--mem", "[N/A]"], cgroup_mem=str(tmp_path / "missing")) as s:
        time.sleep(0.1)
    assert s.window(0, time.monotonic())["peak_mem_gb"] is None and s.mem_source is None


def test_profile_workflow_end_to_end_on_fake_worker(worker):
    dag = workloads.load("W1")
    c = ComfyClient(worker.url)
    with PowerSampler(command=FAKE_SMI) as s:
        prof = profile_workflow(c, dag, "fakegpu", 24.0, "20270101-wpD2-prof-test-01", worker.handoff_ep,
                                cold=2, warm=3, sampler=s)
    nodes = prof["nodes"]
    assert set(k.split("/")[1] for k in nodes) == set(dag.compute_nodes())
    sampler = nodes["W1/3"]["fakegpu"]
    assert sampler["n_warm"] == 3 and sampler["n_cold"] == 2 and sampler["exec_s"] > 0
    assert sampler["energy_j"] is not None and sampler["energy_j"] > 0
    assert prof["outputs"]["W1/3.0"] > 0                 # latent hand-off size, measured
    assert ("POST", "/free") in worker.calls             # cold repetitions after /free
    P = Profiles(prof["nodes"], {}, prof["outputs"])
    assert P.exec_s(dag, "3", "fakegpu") == sampler["exec_s"]


def test_cli_writes_a_run_folder(worker, tmp_path, monkeypatch):
    import json

    from daps import paths, profile
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(profile, "NVSMI", FAKE_SMI[:-2] + ["--watts", "50", "-lms"])   # fake nvidia-smi
    assert profile.main(["--worker", worker.url, "--handoff", worker.handoff_ep, "--workflow", "W1", "--device",
                         "fakegpu", "--cap", "24", "--name", "prof-w1-test", "--cold", "1", "--warm", "2"]) == 0
    (d,) = (tmp_path / "runs").iterdir()
    m = json.loads((d / "manifest.json").read_text())
    assert m["wp"] == "wpD2" and m["evidence_level"] == "testbed" and m["power_log_sha256"]
    assert (d / "power.csv").read_text().startswith("t_s,power_w")
    assert json.loads((d / "profiles.json").read_text())["nodes"]
