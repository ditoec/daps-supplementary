"""tools/testbed_run.py against fake ComfyUI workers (synthetic; no GPU): one cell end to end."""
import json
import sys
from pathlib import Path

import pytest

from daps import memcap, paths
from tests.unit import synth
from tests.unit.fakecomfy import FakeComfy

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import testbed_run  # noqa: E402


@pytest.fixture
def fakes(tmp_path):
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    fs = [FakeComfy(tmp_path / f"w{i}", node_sleep_s=0.01) for i in range(3)]
    yield fs
    for f in fs:
        f.stop()
    memcap.reset()


def test_one_cell_writes_a_testbed_run(fakes, tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    prof = synth.profiles()
    (tmp_path / "p.json").write_text(json.dumps({"nodes": prof.nodes, "models": prof.models, "outputs": prof.outputs}))
    v = synth.vcfg()
    vj = {k: getattr(v, k) for k in v.__dataclass_fields__ if k != "calibrated_pairs"}
    vj["calibrated_pairs"] = sorted(v.calibrated_pairs)
    (tmp_path / "v.json").write_text(json.dumps(vj))
    dev = sorted(v.calibrated_pairs)[0][0]
    workers = {"workers": [{"id": f"w{i}", "owner": f"o{i}", "device": dev, "mem_cap_gb": 24, "url": f.url,
                            "handoff": f.handoff_ep, "shaped": {"home100m40ms": f.handoff_ep}}
                           for i, f in enumerate(fakes)],
               "verifier": {"id": "v", "owner": "ov", "device": sorted(v.calibrated_pairs)[0][1]}}
    (tmp_path / "w.json").write_text(json.dumps(workers))
    (tmp_path / "g.json").write_text(json.dumps({"cells": [{"name": "w1-d-home", "workflow": "W1", "policy": "D",
                                                            "link_profile": "home100m40ms", "reps": 2}]}))
    (tmp_path / "prompts_cal.txt").write_text("1\ta red apple\n2\ta blue car\n")
    monkeypatch.setattr(sys, "argv", ["testbed_run.py", "--grid", str(tmp_path / "g.json"), "--workers", str(tmp_path / "w.json"),
                                      "--profiles", str(tmp_path / "p.json"), "--verification", str(tmp_path / "v.json"),
                                      "--prompts", str(tmp_path / "prompts_cal.txt"), "--cap", "24"])
    assert testbed_run.main() == 0
    (run,) = list((tmp_path / "runs").iterdir())
    s = json.loads((run / "summary.json").read_text())
    m = json.loads((run / "manifest.json").read_text())
    assert m["evidence_level"] == "testbed" and s["n"] == 2
    assert all(r["status"] == "done" and r["latency"] > 0 for r in s["requests"]), s["requests"]


def test_test_split_needs_the_freeze(tmp_path):
    p = tmp_path / "prompts_test.txt"
    p.write_text("1\tx\n")
    with pytest.raises(SystemExit):
        testbed_run.guard_split(p, None)
    testbed_run.guard_split(p, tmp_path / "freeze_wpD.json")


def test_reclaim_point_replaces_and_finishes(fakes, tmp_path, monkeypatch):
    """A cell with ``reclaim_point``: the provider of the target's sub-job is reclaimed (offset 0 here), the
    sub-job is re-placed, the request still finishes, and the summary records the point."""
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(testbed_run, "_exec_s", lambda *a, **k: 0.0)
    prof = synth.profiles()
    (tmp_path / "p.json").write_text(json.dumps({"nodes": prof.nodes, "models": prof.models, "outputs": prof.outputs}))
    v = synth.vcfg()
    vj = {k: getattr(v, k) for k in v.__dataclass_fields__ if k != "calibrated_pairs"}
    vj["calibrated_pairs"] = sorted(v.calibrated_pairs)
    (tmp_path / "v.json").write_text(json.dumps(vj))
    dev = sorted(v.calibrated_pairs)[0][0]
    workers = {"workers": [{"id": f"w{i}", "owner": f"o{i}", "device": dev, "mem_cap_gb": 24, "url": f.url,
                            "handoff": f.handoff_ep, "shaped": {"home100m40ms": f.handoff_ep}}
                           for i, f in enumerate(fakes)],
               "verifier": {"id": "v", "owner": "ov", "device": sorted(v.calibrated_pairs)[0][1]}}
    (tmp_path / "w.json").write_text(json.dumps(workers))
    (tmp_path / "g.json").write_text(json.dumps({"cells": [{"name": "w4-rc", "workflow": "W4", "policy": "D",
                                                            "link_profile": "home100m40ms", "reps": 1,
                                                            "reclaim_point": "mid-upscale"}]}))
    (tmp_path / "prompts_cal.txt").write_text("1\ta red apple\n")
    monkeypatch.setattr(sys, "argv", ["testbed_run.py", "--grid", str(tmp_path / "g.json"), "--workers", str(tmp_path / "w.json"),
                                      "--profiles", str(tmp_path / "p.json"), "--verification", str(tmp_path / "v.json"),
                                      "--prompts", str(tmp_path / "prompts_cal.txt"), "--cap", "24", "--job-timeout-s", "60"])
    assert testbed_run.main() == 0
    (run,) = list((tmp_path / "runs").iterdir())
    s = json.loads((run / "summary.json").read_text())
    assert s["reclaim_point"] == "mid-upscale"
    (r,) = s["requests"]
    assert r["status"] == "done" and r["reclaim"]["fired"], r
    ev = [json.loads(x) for x in (run / "events.jsonl").read_text().splitlines()]
    assert any(e["event"] == "reclaimed" for e in ev)


@pytest.mark.parametrize("policy", ["P1", "D"])
def test_open_loop_cell_queues_and_spreads(fakes, tmp_path, monkeypatch, policy):
    """H2b open loop: requests overlap, P1 spreads whole jobs over idle workers, warm-up excluded, bound counted."""
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    prof = synth.profiles()
    (tmp_path / "p.json").write_text(json.dumps({"nodes": prof.nodes, "models": prof.models, "outputs": prof.outputs}))
    v = synth.vcfg()
    vj = {k: getattr(v, k) for k in v.__dataclass_fields__ if k != "calibrated_pairs"}
    vj["calibrated_pairs"] = sorted(v.calibrated_pairs)
    (tmp_path / "v.json").write_text(json.dumps(vj))
    dev = sorted(v.calibrated_pairs)[0][0]
    workers = {"workers": [{"id": f"w{i}", "owner": f"o{i}", "device": dev, "mem_cap_gb": 24, "url": f.url,
                            "handoff": f.handoff_ep, "shaped": {"home100m40ms": f.handoff_ep}}
                           for i, f in enumerate(fakes)]}
    (tmp_path / "w.json").write_text(json.dumps(workers))
    cell = {"name": f"w1-{policy.lower()}-open", "workflow": "W1", "policy": policy, "link_profile": "home100m40ms",
            "reps": 6, "arrival_rate": 50.0, "warmup": 1, "latency_bound_s": 600}
    (tmp_path / "g.json").write_text(json.dumps({"cells": [cell]}))
    (tmp_path / "prompts_cal.txt").write_text("1\ta red apple\n2\ta blue car\n")
    monkeypatch.setattr(sys, "argv", ["testbed_run.py", "--grid", str(tmp_path / "g.json"), "--workers", str(tmp_path / "w.json"),
                                      "--profiles", str(tmp_path / "p.json"), "--verification", str(tmp_path / "v.json"),
                                      "--prompts", str(tmp_path / "prompts_cal.txt"), "--cap", "24"])
    assert testbed_run.main() == 0
    (run,) = list((tmp_path / "runs").iterdir())
    s = json.loads((run / "summary.json").read_text())
    assert s["closed_loop"] is False and s["arrival_rate"] == 50.0
    assert len(s["requests"]) == 6 and s["n"] == 5 and s["requests"][0]["warmup"]
    assert all(r["status"] == "done" for r in s["requests"]), s["requests"]
    assert s["served_within_bound"] == s["n_done"] == 5
    used = {p for r in s["requests"] for p in r["assign"].values()}
    if policy == "P1":
        assert len(used) > 1, used        # least loaded sees the queue: whole jobs go to more than one worker
