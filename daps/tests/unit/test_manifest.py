"""Manifest extension of runbook §4 on top of the ESJ writer (synthetic values only)."""
import json

import pytest

from daps import manifest


def _fields(tmp_path, **over):
    prof = tmp_path / "profiles.json"
    prof.write_text("{}")
    f = manifest.daps_fields(policy="D", policy_params={"w": 1}, workflow_id="W1", workflow={"1": {}},
                             profiles=prof, links=prof, link_profile={"a|b": "home100m40ms"},
                             mem_cap_gb={"a": 24}, evidence_level="simulator", **over)
    return f


def test_run_id_prefix(tmp_path):
    assert manifest.run_id("wpD2", "hv-vae-spark4", runs=tmp_path).endswith("-wpD2-hv-vae-spark4-01")
    (tmp_path / manifest.run_id("wpD2", "x", runs=tmp_path)).mkdir()
    assert manifest.run_id("wpD2", "x", runs=tmp_path).endswith("-02")
    with pytest.raises(ValueError):
        manifest.run_id("wp2", "x", runs=tmp_path)


def test_all_runbook_fields_present_and_hashed(tmp_path):
    f = _fields(tmp_path)
    assert manifest.validate(f) == []
    assert f["profiles_sha256"] == manifest.sha256_file(tmp_path / "profiles.json")
    assert f["workflow_sha256"] == manifest.sha256_json({"1": {}})
    assert set(manifest.REQUIRED) <= set(f)
    assert "attack" not in f


def test_validation_rejects_bad_values(tmp_path):
    f = _fields(tmp_path)
    del f["policy"]
    f["evidence_level"] = "guess"
    errs = manifest.validate(f)
    assert "missing policy" in errs and any("evidence_level" in e for e in errs)
    assert manifest.validate(_fields(tmp_path), escrow=True)  # escrow runs need cluster + program id
    assert manifest.validate(_fields(tmp_path, escrow_cluster="local", program_id="PLACEHOLDER"), escrow=True) == []


def test_start_extends_esj_manifest(tmp_path):
    from trajver import manifest as esj
    before = esj.RUNS
    d, m = manifest.start("wpD1", "unit", "unit test", _fields(tmp_path, attack="AD1"), runs=tmp_path)
    assert esj.RUNS == before                     # ESJ module state restored
    on_disk = json.loads((d / "manifest.json").read_text())
    for k in ("run_id", "wp", "git_commit", "comfyui_commit", "node", "start_time"):  # ESJ fields
        assert k in on_disk
    assert on_disk["wp"] == "wpD1" and on_disk["attack"] == "AD1" and on_disk["policy"] == "D"
    assert (d / "raw").is_dir()
    manifest.finish(d, m, {"ok": True})
    assert json.loads((d / "summary.json").read_text()) == {"ok": True}
