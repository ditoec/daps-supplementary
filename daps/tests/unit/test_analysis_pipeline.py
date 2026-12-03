"""Runs -> analysis JSON -> paper readers, on synthetic simulator runs in a temporary run store.
Every input is synthetic and every output stays in tmp_path; no file in experiments/ is written."""
import importlib.util
import json
import sys

import pytest

from daps import analysis, paths, simrun
from daps.analysis import capacity, placement, reclaim, simval
from tests.unit import synth


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "RUNS", tmp_path / "runs")
    prof = synth.profiles()
    (tmp_path / "profiles.json").write_text(json.dumps({"nodes": prof.nodes, "models": prof.models, "outputs": prof.outputs}))
    v = synth.vcfg(settlement_fee=1.0)
    vj = {k: getattr(v, k) for k in v.__dataclass_fields__ if k != "calibrated_pairs"}
    vj["calibrated_pairs"] = sorted(v.calibrated_pairs)
    (tmp_path / "verification.json").write_text(json.dumps(vj))
    base = {"schema": "daps.simconfig/v1", "pool": "syn-pool", "link_profile": "home100m40ms",
            "providers": [{"id": "a", "owner": "o1", "device": "fast", "mem_cap_gb": 24, "link": "home100m40ms"},
                          {"id": "b", "owner": "o2", "device": "fast", "mem_cap_gb": 24, "link": "home100m40ms"},
                          {"id": "c", "owner": "o3", "device": "slow", "mem_cap_gb": 32, "link": "home100m40ms"},
                          {"id": "v", "owner": "o4", "device": "fast", "mem_cap_gb": 24, "link": "home100m40ms",
                           "can_provide": False}],
            "profiles": "profiles.json", "links": None, "verification": "verification.json",
            "mix": {"W1": 1, "W2": 1, "W4": 1}, "arrival_rate": 0.01, "horizon_s": 2000, "seed": 7,
            "trace": None, "settle_delay_s": 1.0}
    ids = {}
    for pol in ("D", "D-res", "P0"):
        cfg = tmp_path / f"cfg_{pol}.json"
        cfg.write_text(json.dumps({**base, "policy": pol}))
        ids[pol] = simrun.run(cfg, f"sim-{pol.lower()}", runs=tmp_path / "runs").name
    return tmp_path, ids


def test_simrun_writes_complete_run_folders(setup):
    tmp, ids = setup
    for rid in ids.values():
        m = json.loads((tmp / "runs" / rid / "manifest.json").read_text())
        s = json.loads((tmp / "runs" / rid / "summary.json").read_text())
        assert m["evidence_level"] == "simulator" and m["request_trace_sha256"] and m["profiles_sha256"]
        assert s["requests"] and all("workflow_id" in r for r in s["requests"])
    # same seed -> identical request trace for every policy (paired comparisons)
    shas = {json.loads((tmp / "runs" / r / "manifest.json").read_text())["request_trace_sha256"] for r in ids.values()}
    assert len(shas) == 1


def test_capacity_and_placement_json_and_paper_sentences(setup, monkeypatch):
    tmp, ids = setup
    out = tmp / "analysis"
    cap = capacity.build(list(ids.values()), latency_bound_s=10_000.0, freeze_sha256="f" * 64, runs=tmp / "runs")
    pl = placement.build(list(ids.values()), freeze_sha256="f" * 64, runs=tmp / "runs")
    analysis.write("capacity.json", cap, out_dir=out)
    analysis.write("placement.json", pl, out_dir=out)
    assert {r["policy"] for r in cap["rows"]} == {"D", "D-res", "P0"}
    assert all(0.0 <= r["ci_lo"] <= r["served_share"] <= r["ci_hi"] <= 1.0 for r in cap["rows"])
    assert [t["ablation"] for t in pl["terms"]] == ["D-res"]          # paired with D on the same trace
    assert {r["workflow"] for r in pl["rows"]} == {"W1", "W2", "W4"}
    rd_path = paths.REPO_ROOT / "paper2" / "tools" / "results_daps.py"
    if not rd_path.exists():
        return                                                     # public repository: no paper builder
    monkeypatch.setenv("DAPS_ANALYSIS_DIR", str(out))
    spec = importlib.util.spec_from_file_location("rd_pipeline", rd_path)
    RD = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = RD
    spec.loader.exec_module(RD)
    for s in (RD.capacity_sentence(), RD.placement_sentence()):
        assert "{R|" not in s and "{T|generated from" in s


def _fake_run(root, rid, level, latencies, events=None, escrow=None, extra=None):
    d = root / rid
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"run_id": rid, "evidence_level": level}))
    (d / "summary.json").write_text(json.dumps({"requests": [{"id": f"r{i}", "latency": x} for i, x in enumerate(latencies)],
                                                **(extra or {})}))
    if events:
        (d / "events.jsonl").write_text("\n".join(json.dumps(e) for e in events))
    if escrow:
        (d / "escrow.jsonl").write_text("\n".join(json.dumps(c) for c in escrow))


def test_reclaim_and_simval(tmp_path):
    ev = [{"event": "reclaimed", "time_to_yield_s": 0.5, "work_lost_s": {"j/s1": 3.0}},
          {"event": "subjob_dispatched", "replacement_delay_s": 2.0},
          {"event": "subjob_done", "job_id": "j", "subjob": "s0"}, {"event": "subjob_done", "job_id": "j", "subjob": "s1"}]
    _fake_run(tmp_path, "tb-rc", "testbed", [10.0], ev, [["release", "j", "s0"], ["release", "j", "s1"]],
              {"reclaim_point": "mid-VAE"})
    rc = reclaim.build(["tb-rc"], "f" * 64, runs=tmp_path)
    (row,) = rc["rows"]
    assert row["point"] == "mid-VAE" and row["time_to_yield_s_median"] == 0.5 and row["work_lost_s_median"] == 3.0
    assert row["replacement_delay_s_median"] == 2.0 and row["payments_correct_fraction"] == 1.0
    assert analysis.validate("reclaim.json", rc) == []
    _fake_run(tmp_path, "tb1", "testbed", [10.0, 10.0])
    _fake_run(tmp_path, "sim1", "simulator", [11.0, 11.0])
    _fake_run(tmp_path, "tb2", "testbed", [20.0])
    _fake_run(tmp_path, "sim2", "simulator", [19.0])
    sv = simval.build([("tb1", "sim1"), ("tb2", "sim2")], runs=tmp_path)
    assert sv["n_configs"] == 2 and sv["max_error"] == pytest.approx(0.1) and sv["median_error"] == pytest.approx(0.075)
    assert analysis.validate("simval.json", sv) == []
    with pytest.raises(ValueError):
        simval.build([("sim1", "tb1")], runs=tmp_path)
