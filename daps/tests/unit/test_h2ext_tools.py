"""tools/h2ext.py (grids, workers file) and tools/h2ext_report.py (table, intervals, the frozen H2 rule per cell).
Synthetic latencies only."""
import importlib.util
import json
import stat
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"


def load(name):
    spec = importlib.util.spec_from_file_location(name, TOOLS / f"{name}.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


h2ext, rep = load("h2ext"), load("h2ext_report")


def test_grids_cover_the_frozen_cells(tmp_path):
    files = h2ext.grids(tmp_path)
    cells = {c["name"]: c for f in files for c in json.loads(f.read_text())["cells"]}
    assert len(cells) == 20 and all(c["reps"] == 10 and c["link_profile"] == "fabric" for c in cells.values())
    assert {c["policy"] for c in cells.values()} == {"P0", "D", "D-ver", "D-cal"}
    assert {(c["workflow"], c["mem_cap_gb"]) for c in cells.values()} == {("W2", 12), ("W4", 12), ("W2", 16), ("W4", 16), ("W5", 24)}


def test_workers_file_is_private_and_not_world_readable(tmp_path):
    out = tmp_path / "w.json"
    h2ext.workers({"pod1": "10.0.0.1", "pod2": "10.0.0.2"}, out)
    d = json.loads(out.read_text())
    assert [w["id"] for w in d["workers"]] == ["pod1", "pod2"] and d["workers"][0]["url"] == "http://10.0.0.1:47130"
    assert d["workers"][0]["handoff"] == "10.0.0.1:47103" and d["verifier"]["device"] == "spark"
    assert not (out.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO))


def cell(name, wf, pol, cap, lats):
    return {"run_id": f"20261201-wpD3-{name}-01", "name": name, "workflow": wf, "policy": pol, "cap_gb": cap,
            "n": len(lats), "n_done": len(lats), "lat": lats, "K": [1] * len(lats), "freeze_sha256": None}


def test_report_applies_the_frozen_rule_per_cell():
    cells = [cell("h2x-w2-c12-p0", "W2", "P0", 12, [30, 20, 20, 21, 20, 19]),
             cell("h2x-w2-c12-d", "W2", "D", 12, [30, 17, 17, 18, 17, 16]),      # -15 %: rule met
             cell("h2x-w2-c12-dcal", "W2", "D-cal", 12, [30, 19, 20, 20, 19, 20]),  # about -3 %: not met
             cell("h2x-w4-c12-p0", "W4", "P0", 12, [90, 80, 81, 80, 80, 79]),
             cell("h2x-w4-c12-d", "W4", "D", 12, [90, 81, 80, 81, 82, 80])]
    res = rep.build(cells, {"params": {"o_sj_s": 0.1, "o_ho_s": 0.0, "n_rtt": 0.5}}, None)
    by = {(r["workflow"], r["policy"]): r for r in res["vs_p0"]}
    assert by[("W2", "D")]["h2_rule_met"] and by[("W2", "D")]["rel_change_median"] < -0.10
    assert not by[("W2", "D-cal")]["h2_rule_met"]
    assert not by[("W4", "D")]["h2_rule_met"]
    assert res["h2_rule_summary"]["D"]["cells"] == 2 and res["h2_rule_summary"]["D"]["rule_met_cells"] == 1
    assert res["exploratory"] and res["split"] == "dev" and res["dcal"]["o_sj_s"] == 0.1
    assert all("latency_s" not in r for r in res["rows"])


def test_load_cells_reads_only_h2x_runs(tmp_path):
    def mk(name, cellname):
        d = tmp_path / name
        d.mkdir()
        (d / "summary.json").write_text(json.dumps({"run_id": name, "policy": "P0", "workflow": "W2", "mem_cap_gb": 12,
                                                    "requests": [{"status": "done", "latency": 5.0, "K": 1}]}))
        (d / "manifest.json").write_text(json.dumps({"cell": {"name": cellname, "mem_cap_gb": 12}}))
        return d
    a, b = mk("r1", "h2x-w2-c12-p0"), mk("r2", "e5-w2-p0")
    cells = rep.load_cells([a, b])
    assert [c["name"] for c in cells] == ["h2x-w2-c12-p0"] and cells[0]["lat"] == [5.0]
