#!/usr/bin/env python3
"""Compare two honest-variation run folders (``daps.hv run`` outputs on the same committed inputs).

    python daps/tools/hv_pair.py <ref run dir> <other run dir> --label-a spark4 --label-b rtx4090 > pair.json

Per node type: n, bitwise-equal fraction, and min / median / max of max-abs error and relative L2; PSNR
and SSIM for images, cosine similarity for conditioning (``daps.analysis.hv_nodes.compare``). Works on
folders outside the run store (the pods and the relay), so it takes paths, not run IDs. Pre-freeze
data for the ops report; ``daps.analysis.hv_nodes`` builds the frozen D3.1 JSON from run IDs later.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps.analysis.hv_nodes import compare  # noqa: E402


def stats(xs):
    xs = [x for x in xs if x is not None and x == x]
    if not xs:
        return None
    finite = [x for x in xs if x not in (float("inf"), float("-inf"))]
    if not finite:
        return {"min": xs[0], "median": xs[0], "max": xs[0], "n_inf": len(xs)}
    return {"min": min(finite), "median": statistics.median(finite), "max": max(finite), "n_inf": len(xs) - len(finite)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("a", type=Path)
    ap.add_argument("b", type=Path)
    ap.add_argument("--label-a", required=True)
    ap.add_argument("--label-b", required=True)
    a = ap.parse_args()
    rows = []
    for node_type, acc in sorted(compare(a.a, a.b).items()):
        n = len(acc["bitwise"])
        rows.append({"node_type": node_type, "device_a": a.label_a, "device_b": a.label_b, "n": n,
                     "bitwise_equal_fraction": sum(acc["bitwise"]) / n if n else None,
                     **{k: stats(acc[k]) for k in ("max_abs", "rel_l2", "psnr", "ssim", "cosine")}})
    print(json.dumps({"a": str(a.a.name), "b": str(a.b.name), "rows": rows}, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
