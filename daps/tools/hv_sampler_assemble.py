#!/usr/bin/env python3
"""Gap E4 (exploratory, after the G-D2 freeze): honest cross-generation variation of the plain KSampler units.

    python daps/tools/hv_sampler_assemble.py --pair ks-w2-rtx4090-vs-rtx3090.pair.json [--pair ...] \
        --freeze daps/experiments/configs/freeze_wpD.json \
        --out daps/docs/ops/2026-12-01-e4-ksampler/hv_sampler_xgen.json

Inputs are ``tools/hv_pair.py`` outputs of ``daps.hv --samplers plain`` runs on the DEV split (the RunPod pass 3
of ``tools/gpu_pass.sh`` and the Spark-4 replay of the same committed inputs). The pair file's name gives the
workflow (``ks-<w>-<a>-vs-<b>.pair.json``). One row per (workflow, device pair): n, bitwise-equal fraction and
the min / median / max of max-abs and relative L2 of the sampler's output latent.

This is not an analysis family of runbook §10 (that set is fixed) and it does not change the frozen checks:
``freeze_wpD.json`` keeps plain KSampler exact by a same-class verifier only. The file says so, records the
freeze hash and the split, and is reported in the paper as exploratory data.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "artifact" / "code")]
from daps.analysis.common import generated_by  # noqa: E402

NAME = re.compile(r"^ks-(w[1-5])-([a-z0-9]+)-vs-([a-z0-9]+)\.pair\.json$")


def rows_from_pair(p: Path) -> list[dict]:
    m = NAME.match(p.name)
    if not m:
        raise SystemExit(f"{p.name}: expected ks-<w>-<a>-vs-<b>.pair.json")
    d = json.loads(p.read_text())
    out = []
    for r in d["rows"]:
        if r["node_type"] != "KSampler":
            continue
        g = lambda k, s: (r.get(k) or {}).get(s)  # noqa: E731
        out.append({"workflow": m.group(1).upper(), "node_type": "KSampler", "device_a": r["device_a"],
                    "device_b": r["device_b"], "n": r["n"], "bitwise_equal_fraction": r["bitwise_equal_fraction"],
                    "max_abs_median": g("max_abs", "median"), "max_abs_max": g("max_abs", "max"),
                    "rel_l2_median": g("rel_l2", "median"), "rel_l2_max": g("rel_l2", "max"),
                    "source": p.name, "runs": [d.get("a"), d.get("b")]})
    return out


def build(pairs: list[Path], freeze: Path) -> dict:
    rows = [r for p in pairs for r in rows_from_pair(p)]
    return {"schema": "daps.hv_sampler_xgen/v1", "gap": "E4", "exploratory": True, "split": "dev",
            "evidence_level": "testbed", "generated_by": generated_by("daps/tools/hv_sampler_assemble.py"),
            "freeze_sha256": hashlib.sha256(freeze.read_bytes()).hexdigest(),
            "note": "After the freeze; the frozen checks are unchanged (plain KSampler stays exact, same-class verifier "
                    "only). Output latents of the plain KSampler units compared across GPU generations.",
            "run_ids": sorted({x for r in rows for x in r["runs"] if x}), "rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pair", action="append", type=Path, required=True)
    ap.add_argument("--freeze", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if "experiments/analysis" in str(a.out.resolve()):
        raise SystemExit("exploratory data does not go into experiments/analysis (runbook §10 families only)")
    out = build(a.pair, a.freeze)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    print(a.out, len(out["rows"]), "rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
