"""sharing.json (D1.2 modes, D1.3 variation).

    python -m daps.analysis.sharing_json --m0 M0_RUN --phi phi.json --freeze <sha256> MODE_RUN [MODE_RUN ...] \
        [--variation HV_PAIRS.json --checks freeze_wpD.json]

Mode runs: summary.json of a ``daps.sharing.run_jobs`` measurement, with ``mode``, ``slots``,
``throughput_per_s``, ``latency_p50_s``, ``latency_p95_s``, ``n_ok``, ``n_failed`` and optionally
``peak_mem_gb``. g_m = throughput / the M0 run's throughput (same jobs). OOM rate = failed / all.
E_m = g_m / (1 + φ*_m) (DAPS manuscript Eq. 7) with φ*_m from ``phi.json`` ({"M1x2": φ, ...}),
computed by ``theory.phi_star`` from the mode's measured rates; a mode missing there gets E_m null.

Variation (optional): a JSON list of {"mode", "slots", "pair": "HV_RUN_M0:HV_RUN_MODE"} and the frozen
check file. For every node type the bitwise-equal fraction against M0 and whether every compared output
passes the frozen check unchanged (frozen_check_holds). widened_threshold, p_star and E_m for modes whose
check does not hold are Anjas's analytical step (left null here).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .. import checks, handoff
from . import write
from .common import evidence, generated_by, load_run
from .hv_nodes import _load, _tensors, compare


def build(mode_runs: list[str], m0_run: str, phi: dict, freeze_sha256: str, variation: list | None = None,
          frozen: dict | None = None, runs=None) -> dict:
    m0m, m0, _ = load_run(m0_run, runs)
    mans = [m0m]
    modes = []
    for rid in mode_runs:
        m, s, _ = load_run(rid, runs)
        mans.append(m)
        label = f"{s['mode']}x{s['slots']}"
        g = s["throughput_per_s"] / m0["throughput_per_s"] if s.get("throughput_per_s") and m0.get("throughput_per_s") else None
        n = (s.get("n_ok") or 0) + (s.get("n_failed") or 0)
        f = phi.get(label)
        modes.append({"mode": s["mode"], "slots": s["slots"], "g_m": g, "g_m_ci_lo": None, "g_m_ci_hi": None,
                      "latency_p50_s": s.get("latency_p50_s"), "latency_p95_s": s.get("latency_p95_s"),
                      "peak_mem_gb": s.get("peak_mem_gb"), "oom_rate": (s.get("n_failed", 0) / n) if n else None,
                      "E_m": (g / (1 + f)) if (g is not None and f is not None) else None, "run_id": rid})
    var = []
    ids = [m0_run, *mode_runs]
    cks = checks.checks_from_freeze(frozen) if frozen else {}
    for v in variation or []:
        ra, rb = v["pair"].split(":", 1)
        ids += [ra, rb]
        _, _, da = load_run(ra, runs)
        _, _, db = load_run(rb, runs)
        holds = _check_holds(da, db, cks)
        for node_type, a in sorted(compare(da, db).items()):
            var.append({"mode": v["mode"], "slots": v["slots"], "node_type": node_type,
                        "bitwise_equal_fraction": sum(a["bitwise"]) / len(a["bitwise"]),
                        "frozen_check_holds": holds.get(node_type), "widened_threshold": None, "p_star": None,
                        "E_m": None})
    return {"run_ids": ids, "generated_by": generated_by("daps/analysis/sharing_json.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": evidence(mans), "modes": modes, "variation": var}


def _check_holds(da: Path, db: Path, cks: dict) -> dict:
    ia = json.loads((da / "outputs" / "index.json").read_text())
    ib = {it["job_id"]: it for it in json.loads((db / "outputs" / "index.json").read_text())["items"]}
    out = {}
    for it in ia["items"]:
        key = "+".join(it["node_types"])
        ck = cks.get(it["node_types"][-1])
        other = ib.get(it["job_id"])
        if ck is None or not other or "outputs" not in it:
            out.setdefault(key, None)
            continue
        ok = True
        for hid, f in it["outputs"].items():
            _, ta = _tensors(_load(da, f["file"], it["job_id"], hid))
            _, tb = _tensors(_load(db, other["outputs"][hid]["file"], it["job_id"], hid))
            r = ck.run(ta, tb)
            ok = ok and (r.passed is not False)
        out[key] = ok if out.get(key, True) is not False else False
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode_runs", nargs="+")
    ap.add_argument("--m0", required=True)
    ap.add_argument("--phi", type=Path, required=True)
    ap.add_argument("--freeze", required=True)
    ap.add_argument("--variation", type=Path)
    ap.add_argument("--checks", type=Path, help="freeze_wpD.json (its sha256 must equal --freeze)")
    a = ap.parse_args(argv)
    frozen = checks.load(a.checks, a.freeze) if a.checks else None
    var = json.loads(a.variation.read_text()) if a.variation else None
    print(write("sharing.json", build(a.mode_runs, a.m0, json.loads(a.phi.read_text()), a.freeze, var, frozen)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
