#!/usr/bin/env python3
"""Assemble hv_nodes.json (D3.1) from the honest-variation comparisons already computed.

    python daps/tools/hv_nodes_assemble.py --unit W1=<unit_digest_compare_vs_spark4.json> ... \
        --pair <a-vs-b.pair.json> ... --freeze experiments/configs/freeze_wpD.json

``daps.analysis.hv_nodes`` computes the same rows from the two runs' tensors, which must sit side by side. The
RunPod tensors were deleted with the pods, so this tool reads what was computed while they existed:

* scope ``generation``: ``tools/hv_pair.py`` outputs, computed on the pods and on Spark-4 with
  ``daps.analysis.hv_nodes.compare`` itself (the same metrics); per row the medians of max-abs and
  relative L2, PSNR, SSIM, cosine are taken from the pair's statistics;
* scope ``unit``: the digest comparisons of ``tools/hv_hash_compare.py`` (every output bitwise equal on the six
  Sparks, so the error medians are 0 and PSNR/SSIM/cosine are not applicable).

The rows have exactly the keys ``hv_nodes.build`` writes; ``assigned_checks`` is the frozen file's mode per
node type. All inputs are calibration-split runs (this file informs the freeze; schema PRE_FREEZE).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "artifact" / "code")]
from daps.analysis import write  # noqa: E402
from daps.analysis.common import generated_by  # noqa: E402

SPARK_LABEL = "spark"


def _med(stats, key="median"):
    return None if not stats else stats.get(key)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--unit", action="append", default=[], help="WORKFLOW=unit_digest_compare json")
    ap.add_argument("--pair", action="append", default=[], help="hv_pair json")
    ap.add_argument("--freeze", required=True, type=Path)
    a = ap.parse_args()
    rows, run_ids = [], []
    for spec in a.unit:
        wf, p = spec.split("=", 1)
        d = json.loads(Path(p).read_text())
        for dev, nodes in sorted(d["pairs"].items()):
            for nt, v in sorted(nodes.items()):
                if v["n"] == 0:
                    continue
                rows.append({"node_type": nt, "workflow": wf, "device_a": d["reference"], "device_b": dev,
                             "scope": "unit", "n": v["n"], "bitwise_equal_fraction": v["equal"] / v["n"],
                             "max_abs_median": 0.0 if v["equal"] == v["n"] else None,
                             "rel_l2_median": 0.0 if v["equal"] == v["n"] else None,
                             "psnr_median": None, "ssim_median": None, "cosine_median": None,
                             "source": Path(p).name})
    for p in a.pair:
        d = json.loads(Path(p).read_text())
        run_ids += [d["a"], d["b"]]
        for r in d["rows"]:
            rows.append({"node_type": r["node_type"], "device_a": r["device_a"], "device_b": r["device_b"],
                         "scope": "generation", "n": r["n"], "bitwise_equal_fraction": r["bitwise_equal_fraction"],
                         "max_abs_median": _med(r.get("max_abs")), "rel_l2_median": _med(r.get("rel_l2")),
                         "psnr_median": _med(r.get("psnr")), "ssim_median": _med(r.get("ssim")),
                         "cosine_median": _med(r.get("cosine")),
                         "psnr_min": _med(r.get("psnr"), "min"), "rel_l2_max": _med(r.get("rel_l2"), "max"),
                         "source": Path(p).name})
    fz = json.loads(a.freeze.read_text())
    assigned = {k: v["mode"] for k, v in fz["checks"].items()}
    out = {"run_ids": sorted(set(run_ids)), "generated_by": generated_by("daps/tools/hv_nodes_assemble.py"),
           "freeze_sha256": hashlib.sha256(a.freeze.read_bytes()).hexdigest(), "evidence_level": "testbed",
           "split": "calibration", "rows": rows, "assigned_checks": assigned}
    print(write("hv_nodes.json", out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
