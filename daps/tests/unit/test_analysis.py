"""Analysis JSON schema and the paper builder's readers (runbook 3.14), on synthetic JSON only.
The values below are synthetic test inputs, not results."""
import importlib.util
import json
import sys

import pytest

from daps import analysis, paths

RD_PATH = paths.REPO_ROOT / "paper2" / "tools" / "results_daps.py"


@pytest.fixture
def RD(tmp_path, monkeypatch):
    if not RD_PATH.exists():
        pytest.skip("paper builder (paper2/) is not part of the public repository")
    monkeypatch.setenv("DAPS_ANALYSIS_DIR", str(tmp_path))
    spec = importlib.util.spec_from_file_location("results_daps_under_test", RD_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


COMMON = {"run_ids": ["20270301-wpD3-synthetic-01"], "generated_by": {"script": "test", "commit": "synthetic"},
          "freeze_sha256": "f" * 64, "evidence_level": "simulator"}


def synthetic(name):
    fam = analysis.FAMILIES[name]
    d = dict(COMMON)
    for k in fam["keys"]:
        d[k] = 0.25 if k not in fam["rows"] else []
    for rk, cols in fam["rows"].items():
        d[rk] = [{c: (0.5 if c not in ("policy", "pool", "mix", "mode", "node_type", "workflow", "link_profile",
                                         "ablation", "point", "device_a", "device_b", "scope", "attack", "path",
                                         "result", "check", "id", "status") else f"syn-{c}") for c in cols}]
    if name == "hv_nodes.json":
        d["assigned_checks"] = {"VAEDecode": "tolerance"}
    if name == "attacks_nodes.json":
        d["fpr"] = {"split": 0.5}
    if name == "economics.json":
        d["prices"] = [{"id": "syn-price", "date": "2027-01-01"}]
    if name == "simval.json":
        d.update(median_error=0.5, max_error=0.5, n_configs=3)
    if name == "capacity.json":
        d["latency_bound_s"] = 99.0
    return d


SENTENCES = {"capacity.json": "capacity_sentence", "placement.json": "placement_sentence",
             "reclaim.json": "reclaim_sentence", "simval.json": "simval_sentence", "hv_nodes.json": "hv_sentence",
             "attacks_nodes.json": "attacks_sentence", "economics.json": "economics_sentence"}


@pytest.mark.parametrize("name,fn", sorted(SENTENCES.items()))
def test_placeholder_when_missing_generated_when_present(RD, tmp_path, name, fn):
    before = getattr(RD, fn)()
    assert before.startswith("{R|D") and "}" in before
    analysis.write(name, synthetic(name), out_dir=tmp_path)
    after = getattr(RD, fn)()
    assert "{R|" not in after and "{T|generated from " + name in after
    assert "syn-" in after or "50.0%" in after or "0.5" in after       # the synthetic values appear


def test_sharing_and_settlement_need_their_files(RD, tmp_path):
    assert RD.sharing_sentence().startswith("{R|D1.2")
    analysis.write("sharing.json", synthetic("sharing.json"), out_dir=tmp_path)
    assert "{R|" not in RD.sharing_sentence() and "{R|" not in RD.sharing_variation_sentence()
    analysis.write("settlement.json", synthetic("settlement.json"), out_dir=tmp_path)
    assert RD.settlement_sentence().startswith("{R|D4.1")             # theory_checks.json still missing
    analysis.write("theory_checks.json", synthetic("theory_checks.json"), out_dir=tmp_path)
    assert "{R|" not in RD.settlement_sentence()
    assert RD.abstract_findings().startswith("{R|D0.1")                  # always written by the authors


def test_invalid_json_keeps_the_placeholder(RD, tmp_path):
    d = synthetic("capacity.json")
    del d["rows"][0]["ci_lo"]
    (tmp_path / "capacity.json").write_text(json.dumps(d))
    s = RD.capacity_sentence()
    assert s.startswith("{R|D1.1") and "fails the schema" in s


def test_writer_refuses_results_without_runs_or_freeze(tmp_path):
    d = synthetic("capacity.json")
    with pytest.raises(analysis.SchemaError, match="run_ids is empty"):
        analysis.write("capacity.json", {**d, "run_ids": []}, out_dir=tmp_path)
    with pytest.raises(analysis.SchemaError, match="freeze_sha256"):
        analysis.write("capacity.json", {**d, "freeze_sha256": None}, out_dir=tmp_path)
    analysis.write("simval.json", {**synthetic("simval.json"), "freeze_sha256": None}, out_dir=tmp_path)  # pre-freeze
    assert analysis.validate("nope.json", {}) == ["unknown analysis family nope.json"]


def test_every_runbook_family_has_a_schema():
    runbook = {"capacity.json", "sharing.json", "placement.json", "reclaim.json", "simval.json", "hv_nodes.json",
               "attacks_nodes.json", "settlement.json", "theory_checks.json", "economics.json", "build_report.json",
               "capacity_h2b.json"}
    assert set(analysis.FAMILIES) == runbook
    ids = {i for f in analysis.FAMILIES.values() for i in f["ids"]}
    assert ids == {"D1.1", "D1.2", "D1.3", "D2.1", "D2.2", "D2.3", "D3.1", "D3.2", "D4.1", "D4.2", "D1.4"}


def test_analysis_jsons_only_after_freeze():
    """Before G-D2 only the pre-freeze families may exist; after it every result file carries the freeze hash.
    (Was: no analysis file at all, true until the first measurements of 2026-12-01.)"""
    from daps.analysis.schema import PRE_FREEZE
    files = list(paths.ANALYSIS.glob("*.json"))
    frozen = (paths.REPO_ROOT / "daps" / "experiments" / "configs" / "freeze_wpD.sha256.json").exists()
    for f in files:
        if f.name in PRE_FREEZE:
            continue
        assert frozen, f"{f.name} exists before the freeze"
        assert json.loads(f.read_text()).get("freeze_sha256"), f"{f.name} lacks freeze_sha256"
