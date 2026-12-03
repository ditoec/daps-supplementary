"""Schema of the analysis JSON files (runbook §10). DRAFT v0: the exact keys are fixed at G-D2
together with the placeholder table, and any later change is logged in daps/docs/ops/LOG.md.

Every file carries:
    run_ids          the runs it was computed from (non-empty, except build_report.json)
    generated_by     {"script": ..., "commit": ...}
    freeze_sha256    hash of freeze_wpD.json (null only for files from before G-D2: build_report, simval)
    evidence_level   testbed | simulator | analytical (a list if the file mixes them)
and the family's own keys below. Rows are lists of objects; each listed row key is required.
Values are produced by scripts only; this module never contains a value.
"""
from __future__ import annotations

import json
from pathlib import Path

SCHEMA_VERSION = "daps.analysis/v0-draft"
COMMON = ("run_ids", "generated_by", "freeze_sha256", "evidence_level")
EVIDENCE = ("testbed", "simulator", "analytical")

# family file -> (paper ID(s), required top-level keys, {rows key: required row keys})
FAMILIES: dict[str, dict] = {
    "capacity.json": {"ids": ["D1.1"], "keys": ["latency_bound_s", "rows"],
                      "rows": {"rows": ["policy", "pool", "mix", "served_share", "ci_lo", "ci_hi",
                                        "latency_p50_s", "latency_p95_s", "n"]}},
    "sharing.json": {"ids": ["D1.2", "D1.3"], "keys": ["modes", "variation"],
                     "rows": {"modes": ["mode", "slots", "g_m", "g_m_ci_lo", "g_m_ci_hi", "latency_p50_s",
                                        "latency_p95_s", "peak_mem_gb", "oom_rate", "E_m"],
                              "variation": ["mode", "slots", "node_type", "bitwise_equal_fraction",
                                            "frozen_check_holds", "widened_threshold", "p_star", "E_m"]}},
    "placement.json": {"ids": ["D2.1"], "keys": ["rows", "terms"],
                       "rows": {"rows": ["policy", "workflow", "link_profile", "makespan_s_median", "ci_lo", "ci_hi",
                                         "model_loads", "bytes_transferred", "n"],
                                "terms": ["ablation", "makespan_delta_s_median", "ci_lo", "ci_hi"]}},
    "reclaim.json": {"ids": ["D2.2"], "keys": ["rows"],
                     "rows": {"rows": ["point", "time_to_yield_s_median", "time_to_yield_s_p95", "work_lost_s_median",
                                       "replacement_delay_s_median", "payments_correct_fraction", "n"]}},
    "simval.json": {"ids": ["D2.3"], "keys": ["median_error", "max_error", "n_configs"], "rows": {}},
    "hv_nodes.json": {"ids": ["D3.1"], "keys": ["rows", "assigned_checks"],
                      "rows": {"rows": ["node_type", "device_a", "device_b", "scope", "n", "bitwise_equal_fraction",
                                        "max_abs_median", "rel_l2_median"]}},
    "attacks_nodes.json": {"ids": ["D3.2"], "keys": ["rows", "fpr"],
                           "rows": {"rows": ["attack", "workflow", "n", "detected", "sensitivity", "ci_lo", "ci_hi"]}},
    "settlement.json": {"ids": ["D4.1"], "keys": ["rows"],
                        "rows": {"rows": ["path", "fee_per_subjob", "compute_units", "confirm_latency_s", "n"]}},
    "theory_checks.json": {"ids": ["D4.1"], "keys": ["rows"],
                           "rows": {"rows": ["result", "check", "closed_form", "estimate", "ci_lo", "ci_hi", "inside"]}},
    "economics.json": {"ids": ["D4.2"], "keys": ["rows", "prices"],
                       "rows": {"rows": ["workflow", "energy_j_per_image", "requester_cost_per_image",
                                         "provider_earnings_per_idle_hour", "cloud_cost_per_image"]}},
    "capacity_h2b.json": {"ids": ["D1.4"], "keys": ["rows", "comparisons", "verdict", "addendum"],
                          "rows": {"rows": ["cell", "block", "workflow", "policy", "load", "n", "served_share", "ci_lo",
                                            "ci_hi", "latency_p50_s", "latency_p95_s"]}},
    "build_report.json": {"ids": [], "keys": ["components", "tests"],
                          "rows": {"components": ["id", "status"]}},
}
PRE_FREEZE = {"build_report.json", "simval.json", "hv_nodes.json"}   # hv_nodes informs the freeze (wpD2)
NO_RUNS = {"build_report.json"}


class SchemaError(ValueError):
    pass


def validate(name: str, d: dict) -> list[str]:
    if name not in FAMILIES:
        return [f"unknown analysis family {name}"]
    fam = FAMILIES[name]
    errs = [f"missing {k}" for k in COMMON if k not in d]
    errs += [f"missing {k}" for k in fam["keys"] if k not in d]
    if "run_ids" in d and not d["run_ids"] and name not in NO_RUNS:
        errs.append("run_ids is empty: results come from runs only")
    if d.get("freeze_sha256") in (None, "") and name not in PRE_FREEZE:
        errs.append("freeze_sha256 missing: this family is computed after G-D2")
    ev = d.get("evidence_level")
    evs = ev if isinstance(ev, list) else [ev]
    if "evidence_level" in d and not all(e in EVIDENCE for e in evs):
        errs.append(f"evidence_level must be in {EVIDENCE}")
    gb = d.get("generated_by")
    if "generated_by" in d and not (isinstance(gb, dict) and gb.get("script") and gb.get("commit")):
        errs.append("generated_by needs script and commit")
    for rk, cols in fam["rows"].items():
        rows = d.get(rk)
        if rows is None:
            continue
        if not isinstance(rows, list):
            errs.append(f"{rk} must be a list")
            continue
        for i, r in enumerate(rows):
            miss = [c for c in cols if c not in r]
            if miss:
                errs.append(f"{rk}[{i}] missing {miss}")
    return errs


def write(name: str, d: dict, out_dir: str | Path | None = None) -> Path:
    """The only writer analysis scripts use: validates, stamps the schema version, writes."""
    from .. import paths

    errs = validate(name, d)
    if errs:
        raise SchemaError(f"{name}: " + "; ".join(errs))
    p = Path(out_dir or paths.ANALYSIS) / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"schema": SCHEMA_VERSION, **d}, indent=1, sort_keys=False) + "\n")
    return p
