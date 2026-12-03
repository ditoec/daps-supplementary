"""Analysis scripts for attacks, settlement, theory checks, economics, sharing and the build report,
on synthetic run folders in tmp_path. All values are synthetic test inputs."""
import json

import pytest

from daps import analysis, hv, memcap
from daps.analysis import attacks_nodes, build_report, economics_json, settlement, sharing_json, theory_checks
from daps.comfyclient import ComfyClient
from tests.unit.fakecomfy import FakeComfy


def run(root, rid, manifest=None, summary=None, files=None):
    d = root / rid
    d.mkdir(parents=True, exist_ok=True)
    (d / "manifest.json").write_text(json.dumps({"run_id": rid, "evidence_level": "testbed", **(manifest or {})}))
    (d / "summary.json").write_text(json.dumps(summary or {}))
    for name, text in (files or {}).items():
        (d / name).write_text(text)
    return d


def jl(rows):
    return "\n".join(json.dumps(r) for r in rows)


def test_attacks_join_labels_after_verification(tmp_path):
    verdicts = [{"job_id": f"j{i}", "subjob": "s1", "verdict": "fail" if i < 3 else "pass"} for i in range(4)] + \
               [{"job_id": f"h{i}", "subjob": "s1", "verdict": "pass"} for i in range(5)]
    labels = [{"job_id": f"j{i}", "subjob": "s1", "attack": "AD2"} for i in range(4)]
    run(tmp_path, "att", {"workflow_id": "W4"}, {"split": True},
        {"verdicts.jsonl": jl(verdicts), "labels.jsonl": jl(labels)})
    d = attacks_nodes.build(["att"], "f" * 64, runs=tmp_path)
    (row,) = d["rows"]
    assert (row["attack"], row["detected"], row["n"]) == ("AD2", 3, 4) and row["sensitivity"] == 0.75
    assert d["fpr"]["split"] == 0.0 and d["fpr"]["split_n"] == 5
    assert analysis.validate("attacks_nodes.json", d) == []
    run(tmp_path, "leak", {}, {}, {"verdicts.jsonl": jl([{"job_id": "x", "subjob": "s", "verdict": "pass", "attack": "AD1"}])})
    with pytest.raises(ValueError, match="label"):
        attacks_nodes.build(["leak"], "f" * 64, runs=tmp_path)


def test_settlement_from_escrow_records(tmp_path):
    rec = lambda op, sub, fee, cu: [op, "j", sub, {"fee": fee, "cu": cu, "ms_confirmed": 400}]  # noqa: E731
    lines = [rec("create_job", "s0", 5000, 100), rec("release", "s0", 5000, 50),
             rec("create_job", "s1", 5000, 100), rec("slash", "s1", 5000, 60), rec("compensate", "s1", 5000, 70)]
    run(tmp_path, "esc", {"escrow_cluster": "local"}, {}, {"escrow.jsonl": jl(lines)})
    d = settlement.build(["esc"], "f" * 64, runs=tmp_path)
    rows = {r["path"]: r for r in d["rows"]}
    assert rows["release"]["fee_per_subjob"] == 10000 and rows["release"]["compute_units"] == 150
    assert rows["slash+compensate"]["fee_per_subjob"] == 15000 and rows["release"]["confirm_latency_s"] == 0.4
    assert analysis.validate("settlement.json", d) == []


def test_settlement_separates_verified_release(tmp_path):
    rec = lambda op, sub, fee: [op, "j", sub, {"fee": fee, "cu": 10, "ms_confirmed": 400}]  # noqa: E731
    lines = [rec("create_job", "s0", 5000), rec("release", "s0", 5000),
             rec("create_job", "s1", 5000), rec("submit_verdict", "s1", 5000), rec("submit_verdict", "s1", 5000),
             rec("release", "s1", 5000)]
    run(tmp_path, "esc", {"escrow_cluster": "devnet"}, {}, {"escrow.jsonl": jl(lines)})
    rows = {r["path"]: r for r in settlement.build(["esc"], "f" * 64, runs=tmp_path)["rows"]}
    assert rows["release"]["fee_per_subjob"] == 10000 and rows["release"]["n"] == 1
    assert rows["release (verified)"]["fee_per_subjob"] == 20000 and rows["release (verified)"]["n"] == 1


def test_theory_checks_from_params():
    params = {"schema": "daps.c5_params/v1", "run_ids": ["synthetic"],
              "subjobs": [{"name": "s0", "beta": 0.4, "c": 10, "p": 0.2, "q": 0.9, "alpha": 0.05, "L": 30}],
              "coalitions": [[{"beta": 0.3, "c": 5, "p": 0.1, "q": 0.8, "alpha": 0.0, "L": 20}] * 2],
              "stakes": {"a": [4.0, 1.0], "Lambda": 30.0},
              "settlement": {"subjobs": ["a", "b"], "downstream": {"a": ["b"]}, "P": {"a": 2.0, "b": 1.0},
                             "B": {"a": 1.0, "b": 0.0}},
              "departure": {"lambda": 0.05, "d": 10.0, "delta": 2.0}}
    d = theory_checks.build(params, "f" * 64, n=50_000)
    assert {r["result"] for r in d["rows"]} == {"D1", "D2", "D3", "D4", "D9", "D10", "D11"}
    assert all(isinstance(r["inside"], bool) for r in d["rows"])
    assert analysis.validate("theory_checks.json", d) == []


def test_economics_json(tmp_path):
    samples = "t_s,power_w\n0,100\n1,100\n2,100"
    summ = {"jobs": [{"job_id": "j1", "start_s": 0, "end_s": 2, "settlement_fee": 0.1, "single_gpu_s": 3600,
                      "subjobs": [{"payment": 1.0, "p": 0.5, "verifier_fee": 0.2, "start_s": 0, "end_s": 2}]}]}
    run(tmp_path, "eco", {"workflow_id": "W1"}, summ, {"power.csv": samples})
    prices = tmp_path / "prices.json"
    prices.write_text(json.dumps({"schema": "daps.prices/v1", "prices": [
        {"id": "el", "kind": "electricity_per_kwh", "value": 1.0, "currency": "X", "source_url": "u", "date": "d"},
        {"id": "gpu", "kind": "cloud_gpu_per_hour", "value": 2.0, "currency": "X", "source_url": "u", "date": "d"}]}))
    d = economics_json.build(["eco"], prices, "el", "gpu", "f" * 64, runs=tmp_path)
    (row,) = d["rows"]
    assert row["energy_j_per_image"] == pytest.approx(200.0) and row["cloud_cost_per_image"] == pytest.approx(2.0)
    assert analysis.validate("economics.json", d) == []


def test_sharing_json_modes_and_variation(tmp_path):
    run(tmp_path, "m0", {}, {"mode": "M0", "slots": 1, "throughput_per_s": 1.0, "n_ok": 10, "n_failed": 0})
    run(tmp_path, "m1", {}, {"mode": "M1", "slots": 2, "throughput_per_s": 1.5, "latency_p50_s": 2.0,
                             "latency_p95_s": 3.0, "n_ok": 9, "n_failed": 1})
    # variation: hv runs of M0 and M1 workers (fake; the M1 "worker" perturbs VAE decode)
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    fk = {"ref": FakeComfy(tmp_path / "wref"), "m0": FakeComfy(tmp_path / "w0"),
          "m1": FakeComfy(tmp_path / "w1", perturb={"VAEDecode": 1e-4})}
    try:
        ref = run(tmp_path, "hv-in")
        hv.make_inputs(ComfyClient(fk["ref"].url), fk["ref"].handoff_ep, "W1", ["p"], 0, ref)
        for k in ("m0", "m1"):
            hv.run_device(ComfyClient(fk[k].url), fk[k].handoff_ep, ref, run(tmp_path, f"hv-{k}"))
    finally:
        for f in fk.values():
            f.stop()
        memcap.reset()
    frozen = {"frozen": True, "checks": {"VAEDecode": {"mode": "tolerance", "metric": "max_abs", "threshold": 1e-3},
                                         "CLIPTextEncode": {"mode": "exact"}}}
    d = sharing_json.build(["m1"], "m0", {"M1x2": 0.25}, "f" * 64,
                           [{"mode": "M1", "slots": 2, "pair": "hv-m0:hv-m1"}], frozen, runs=tmp_path)
    (mode,) = d["modes"]
    assert mode["g_m"] == pytest.approx(1.5) and mode["oom_rate"] == pytest.approx(0.1)
    assert mode["E_m"] == pytest.approx(1.5 / 1.25)
    v = {x["node_type"]: x for x in d["variation"]}
    assert v["VAEDecode"]["bitwise_equal_fraction"] == 0.0 and v["VAEDecode"]["frozen_check_holds"] is True
    assert v["CLIPTextEncode"]["bitwise_equal_fraction"] == 1.0 and v["CLIPTextEncode"]["frozen_check_holds"] is True
    assert analysis.validate("sharing.json", d) == []


def test_build_report_from_junit(tmp_path):
    x = tmp_path / "pytest.xml"
    x.write_text('<testsuites><testsuite>'
                 '<testcase classname="tests.unit.test_dag" name="a"/>'
                 '<testcase classname="tests.unit.test_dag" name="b"/>'
                 '<testcase classname="tests.unit.test_policies" name="c"><failure/></testcase>'
                 '<testcase classname="tests.integration.test_escrow_localnet" name="d"><skipped/></testcase>'
                 '</testsuite></testsuites>')
    d = build_report.build([x])
    comps = {c["id"]: c for c in d["components"]}
    assert comps["3.1"]["status"] == "tested" and comps["3.5"]["status"] == "failing"
    assert comps["3.8"]["status"] == "skipped" and d["tests"] == {"passed": 2, "failed": 1, "skipped": 1}
    assert analysis.validate("build_report.json", d) == []
