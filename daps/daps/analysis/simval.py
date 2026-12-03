"""simval.json (D2.3): makespan prediction error of the simulator against the testbed (runbook §6.4).

    python -m daps.analysis.simval TESTBED_RUN:SIM_RUN[:N] [...] [--freeze freeze_wpD.json]

Each pair is one configuration (workflow, policy, link profile) run on the testbed and replayed in
the simulator with the measured profiles and the same seeded trace. ``N``: compare the first N requests
(by job id, i.e. arrival order) of both runs, so a short testbed trace meets the same prefix of the
simulator's trace (default: all requests). Error per configuration = |median sim − median testbed| /
median testbed of the request latencies; the file reports the median, 90th percentile (nearest rank) and
maximum over configurations.

Best policy (freeze ``simulator_acceptance.best_policy_agreement_min``): within a (workflow, link profile)
group, a configuration is "best" if its median is within ``tol`` of the group's lowest median, where ``tol``
is the larger testbed spread (IQR / median) of the group's cells and at least 5 % (ties within the testbed's
own spread count as agreement); the same ``tol`` is applied to the simulator's medians. A configuration
agrees when it is best in both or in neither. With ``--freeze`` the acceptance bars are read from the freeze
file, the verdicts are written, and the file carries the freeze hash.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
from pathlib import Path

from . import write
from .common import generated_by, load_run


def _latencies(s: dict, n: int | None) -> list[float]:
    rs = sorted(s["requests"], key=lambda r: str(r.get("id")))
    rs = rs[:n] if n else rs
    return [r["latency"] for r in rs if r.get("latency") is not None]


def _median_makespan(s, n=None):
    v = _latencies(s, n)
    return statistics.median(v) if v else None


def _spread(v: list[float]) -> float:
    if len(v) < 2:
        return 0.0
    q = statistics.quantiles(v, n=4, method="inclusive")
    return (q[2] - q[0]) / statistics.median(v)


def _nearest_rank(xs: list[float], f: float):
    return xs[min(len(xs) - 1, int(round(f * (len(xs) - 1))))] if xs else None


def build(pairs, runs=None, freeze: Path | None = None) -> dict:
    errs, ids, rows = [], [], []
    for pair in pairs:
        tb, sim = pair[0], pair[1]
        n = int(pair[2]) if len(pair) > 2 and pair[2] not in (None, "") else None
        mt, st, _ = load_run(tb, runs)
        ms, ss, _ = load_run(sim, runs)
        if mt.get("evidence_level") != "testbed" or ms.get("evidence_level") != "simulator":
            raise ValueError(f"pair {tb}:{sim} must be (testbed, simulator)")
        tv, sv = _latencies(st, n), _latencies(ss, n)
        a = statistics.median(tv) if tv else None
        b = statistics.median(sv) if sv else None
        err = abs(b - a) / a if a and b is not None else None
        if err is not None:
            errs.append(err)
        ids += [tb, sim]
        rows.append({"testbed_run": tb, "sim_run": sim, "n": n, "workflow": st.get("workflow") or mt.get("workflow_id"),
                     "policy": st.get("policy") or mt.get("policy"), "link_profile": st.get("link_profile"),
                     "testbed_median_s": a, "sim_median_s": b, "error": err, "testbed_latencies_s": tv,
                     "sim_latencies_s": sv, "testbed_iqr_over_median": _spread(tv)})
    groups: dict = {}
    for r in rows:
        if r["testbed_median_s"] and r["sim_median_s"] is not None:
            groups.setdefault((r["workflow"], r["link_profile"]), []).append(r)
    ranking = []
    for (w, lp), rs in sorted(groups.items(), key=lambda kv: (str(kv[0][0]), str(kv[0][1]))):
        if len(rs) < 2:
            continue
        tol = max([0.05] + [r["testbed_iqr_over_median"] for r in rs])
        tmin, smin = min(r["testbed_median_s"] for r in rs), min(r["sim_median_s"] for r in rs)
        for r in rs:
            r["best_testbed"] = r["testbed_median_s"] <= tmin * (1 + tol)
            r["best_sim"] = r["sim_median_s"] <= smin * (1 + tol)
            r["best_agree"] = r["best_testbed"] == r["best_sim"]
            r["tie_tol"] = tol
        ranking.append({"workflow": w, "link_profile": lp, "tol": tol,
                        "best_testbed": [r["policy"] for r in rs if r["best_testbed"]],
                        "best_sim": [r["policy"] for r in rs if r["best_sim"]],
                        "agree": all(r["best_agree"] for r in rs)})
    srt = sorted(errs)
    out = {"run_ids": ids, "generated_by": generated_by("daps/analysis/simval.py"), "freeze_sha256": None,
           "evidence_level": ["simulator", "testbed"], "median_error": statistics.median(errs) if errs else None,
           "p90_error": _nearest_rank(srt, 0.9), "max_error": max(errs) if errs else None, "n_configs": len(errs),
           "best_policy_agreement": sum(1 for r in rows if r.get("best_agree")),
           "best_policy_configs": sum(1 for r in rows if "best_agree" in r), "ranking": ranking, "configs": rows}
    if freeze is not None:
        fz = json.loads(Path(freeze).read_text())
        acc = fz["simulator_acceptance"]
        out["freeze_sha256"] = hashlib.sha256(Path(freeze).read_bytes()).hexdigest()
        out["acceptance"] = acc
        out["passes"] = {
            "median": out["median_error"] is not None and out["median_error"] <= acc["median_makespan_error"],
            "p90": out["p90_error"] is not None and out["p90_error"] <= acc["p90_makespan_error"],
            "best_policy": out["best_policy_agreement"] >= acc["best_policy_agreement_min"]}
        out["accepted"] = all(out["passes"].values())
        out["consequence"] = acc["below"] if out["accepted"] else acc["above"]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pairs", nargs="+", help="TESTBED_RUN:SIM_RUN[:N]")
    ap.add_argument("--freeze", type=Path, default=None)
    ap.add_argument("--out-dir", type=Path, default=None, help="default: experiments/analysis")
    a = ap.parse_args(argv)
    d = build([tuple(p.split(":")) for p in a.pairs], freeze=a.freeze)
    print(write("simval.json", d, **({"out_dir": a.out_dir} if a.out_dir else {})))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
