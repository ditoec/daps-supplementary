#!/usr/bin/env python3
"""Bitwise pre-check of honest-variation runs from their hand-off digests (no tensors needed).

    python3 daps/tools/hv_hash_compare.py extract <hv run dir> > spark1.digests.json   # stdlib only, on a Spark
    (on an ``hv inputs`` run folder it reads the committed inputs instead, to show that inputs regenerated
    on another Spark are the same tensors)
    python3 daps/tools/hv_hash_compare.py --ref spark4=spark4.digests.json spark1=spark1.digests.json ... [--json out.json]

All device runs replay the same committed inputs with the same job and hand-off IDs. Each output
hand-off carries its job-bound digest SHA-256(job ‖ hand-off ‖ canonical payload with the tensor bytes)
in its safetensors header (``daps_digest``), so equal digests mean bit-identical tensors. The file
sha256 in ``outputs/index.json`` is NOT usable for this: the safetensors writer does not fix the order
of the metadata keys, so identical tensors can give different files (found 2026-11-30). Per node type and device against the
reference: outputs compared, bitwise-equal count, and the jobs that differ. Where outputs differ, the
tensor metrics of ``daps.analysis.hv_nodes.compare`` are needed (they read the tensors themselves).
This is a pre-check for the ops report; it does not write ``experiments/analysis/``.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any


def extract(run: Path) -> dict:
    """The run's output index with every output's ``daps_digest`` read from its safetensors header."""
    import struct
    sub = "inputs" if (run / "inputs" / "index.json").exists() and not (run / "outputs").exists() else "outputs"
    idx = json.loads((run / sub / "index.json").read_text())
    for it in idx["items"]:
        for f in it.get(sub, {}).values():
            with open(run / f["file"], "rb") as fh:
                n = struct.unpack("<Q", fh.read(8))[0]
                f["daps_digest"] = json.loads(fh.read(n))["__metadata__"]["daps_digest"]
    return idx


def outputs(path: Path) -> dict[tuple[str, str], tuple[str, str]]:
    """(job_id, handoff_id) -> (node types, sha256); items with an error map to (types, 'ERROR')."""
    idx = json.loads(path.read_text())
    out = {}
    for it in idx["items"]:
        types = "+".join(it["node_types"])
        if "error" in it:
            out[(it["job_id"], "*")] = (types, "ERROR")
            continue
        for hid, f in it.get("outputs", it.get("inputs", {})).items():
            if "daps_digest" not in f:
                raise SystemExit(f"{path}: no daps_digest; run `extract` on the run folder first")
            out[(it["job_id"], hid)] = (types, f["daps_digest"])
    return out


def compare(ref: dict, other: dict) -> dict:
    per: defaultdict[str, dict[str, Any]] = defaultdict(lambda: {"n": 0, "equal": 0, "missing": 0, "errors": 0, "differs": []})
    for key, (types, sha) in ref.items():
        d = per[types]
        d["n"] += 1
        if key not in other:
            d["missing"] += 1
            continue
        osha = other[key][1]
        if "ERROR" in (sha, osha):
            d["errors"] += 1
        elif osha == sha:
            d["equal"] += 1
        else:
            d["differs"].append(key[0])
    return dict(per)


def main(argv=None) -> int:
    import sys
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["extract"]:
        print(json.dumps(extract(Path(argv[1]))))
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ref", required=True, help="label=path of the reference outputs/index.json")
    ap.add_argument("others", nargs="+", help="label=path")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    rl, rp = a.ref.split("=", 1)
    ref = outputs(Path(rp))
    res = {}
    for o in a.others:
        label, p = o.split("=", 1)
        res[label] = compare(ref, outputs(Path(p)))
        for types, d in sorted(res[label].items()):
            print(f"{label} vs {rl}  {types:24s} n={d['n']:4d} bitwise-equal={d['equal']:4d} "
                  f"differ={len(d['differs']):4d} missing={d['missing']} errors={d['errors']}")
    if a.json:
        a.json.write_text(json.dumps({"reference": rl, "pairs": res}, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
