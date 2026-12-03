"""Honest-variation tooling (runbook §6.3) on fake workers: committed inputs once, replay per device,
comparison per node type. One fake "device" perturbs VAE decode slightly (synthetic)."""
import json

import pytest

from daps import analysis, hv, memcap, workloads
from daps.analysis import hv_nodes
from daps.comfyclient import ComfyClient
from tests.unit.fakecomfy import FakeComfy


@pytest.fixture
def workers(tmp_path):
    memcap.STATE.cap_gb, memcap.STATE.total_gb, memcap.STATE.fraction = 1.0, 1.0, 1.0
    f = {"ref": FakeComfy(tmp_path / "ref"), "a": FakeComfy(tmp_path / "a"),
         "b": FakeComfy(tmp_path / "b", perturb={"VAEDecode": 1e-3})}
    yield f
    for x in f.values():
        x.stop()
    memcap.reset()


def run_dir(root, rid, device):
    d = root / rid
    d.mkdir(parents=True)
    (d / "manifest.json").write_text(json.dumps({"run_id": rid, "device": device, "evidence_level": "testbed"}))
    (d / "summary.json").write_text("{}")
    return d


def test_units_exclude_samplers_and_outputs():
    dag = workloads.load("W4")
    types = [{dag.nodes[n].class_type for n in u} for u in hv.units_to_study(dag)]
    assert all(not t & {"KSampler", "KSamplerTrajectory"} for t in types)
    assert {"VAEDecode"} in types and {"ImageUpscaleWithModel"} in types and {"CLIPTextEncode"} in types


def test_inputs_once_replay_per_device_and_compare(workers, tmp_path):
    runs = tmp_path / "runs"
    ref = run_dir(runs, "hv-inputs", "ref")
    idx = hv.make_inputs(ComfyClient(workers["ref"].url), workers["ref"].handoff_ep, "W1", ["p0", "p1"], 0, ref)
    assert {tuple(i["node_types"]) for i in idx["items"]} >= {("VAEDecode",), ("CLIPTextEncode",)}
    vae = next(i for i in idx["items"] if i["node_types"] == ["VAEDecode"])
    assert vae["inputs"] and all(len(f["sha256"]) == 64 for f in vae["inputs"].values())
    for dev in ("a", "b"):
        d = run_dir(runs, f"hv-{dev}", dev)
        out = hv.run_device(ComfyClient(workers[dev].url), workers[dev].handoff_ep, ref, d)
        assert all("outputs" in i for i in out["items"])
    res = hv_nodes.build([("hv-a", "hv-b")], scope="generation", runs=runs)
    rows = {r["node_type"]: r for r in res["rows"]}
    assert rows["VAEDecode"]["bitwise_equal_fraction"] == 0.0 and rows["VAEDecode"]["max_abs_median"] > 0
    assert rows["CLIPTextEncode"]["bitwise_equal_fraction"] == 1.0 and rows["CLIPTextEncode"]["cosine_median"] == pytest.approx(1.0)
    assert rows["VAEDecode"]["n"] == 2 and rows["VAEDecode"]["psnr_median"] > 0
    assert analysis.validate("hv_nodes.json", res) == []


def test_tampered_committed_input_is_refused(workers, tmp_path):
    ref = run_dir(tmp_path / "runs", "hv-inputs", "ref")
    idx = hv.make_inputs(ComfyClient(workers["ref"].url), workers["ref"].handoff_ep, "W1", ["p0"], 0, ref)
    f = next(f for i in idx["items"] for f in i["inputs"].values())
    p = ref / f["file"]
    b = bytearray(p.read_bytes())
    b[-1] ^= 1
    p.write_bytes(bytes(b))
    with pytest.raises(ValueError, match="committed sha256"):
        hv.run_device(ComfyClient(workers["a"].url), workers["a"].handoff_ep, ref, run_dir(tmp_path / "runs", "x", "a"))
