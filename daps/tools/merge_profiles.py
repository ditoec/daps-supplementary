#!/usr/bin/env python3
"""Merge per-run ``daps.profile`` outputs into one ``Profiles`` file for the simulator and the policies.

    python daps/tools/merge_profiles.py RUN_DIR [RUN_DIR ...] --device-map spark4=spark spark6=spark \
        --model-sizes sizes.txt --out profiles_spark.json

* ``nodes``: each run's per-node entries (``"<W>/<node>" -> {device: {...}}``), with device keys renamed by
  ``--device-map`` (all GB10 Sparks are the same device type ``spark``). Later runs do not overwrite an
  entry already taken for the same key and device, so give the runs in order of preference (one cap per
  workflow and device; the cap-32 runs for the Sparks).
* ``models``: ``size_gb`` from ``--model-sizes`` (lines ``<filename> <bytes>``, read from the model folder
  on a Spark); ``load_s`` per device: each profiled unit's cold-minus-warm time (``cold_s - exec_s``, the
  extra a first run pays after ``/free``) is split over the model files the unit loads in proportion to
  their size, and a file's ``load_s`` is the largest such share over the units that load it (the first
  unit that touches a checkpoint pays its load; the simulator charges a load once per residency).
* ``outputs``: hand-off sizes measured by the runs (first one wins).
Writes ``<out>`` and prints which runs and choices were used; the ``sources`` key lists the run IDs.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from daps import workloads  # noqa: E402

GB = 1e9


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("runs", nargs="+", type=Path)
    ap.add_argument("--device-map", nargs="*", default=[])
    ap.add_argument("--model-sizes", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    dmap = dict(x.split("=", 1) for x in a.device_map)
    sizes = {}
    for line in a.model_sizes.read_text().splitlines():
        if line.strip():
            f, b = line.split()
            sizes[f] = int(b) / GB
    nodes, outputs, sources, shares = {}, {}, [], {}
    for run in a.runs:
        p = json.loads((run / "profiles.json").read_text())
        dev = dmap.get(p["device"], p["device"])
        sources.append({"run_id": p["run_id"], "device": p["device"], "as": dev, "mem_cap_gb": p.get("mem_cap_gb")})
        for key, per in p["nodes"].items():
            e = per[p["device"]]
            if dev in nodes.get(key, {}):
                continue
            nodes.setdefault(key, {})[dev] = e
            if "cold_s" in e:
                wf, nid = key.split("/", 1)
                dag = workloads.load(wf)
                files = sorted({f for n in e.get("unit", [nid]) for _, f in dag.model_files_of(n)})
                extra = max(0.0, e["cold_s"] - e["exec_s"])
                tot = sum(sizes.get(f, 0.0) for f in files)
                for f in files:
                    if tot > 0:
                        sh = extra * sizes.get(f, 0.0) / tot
                        shares.setdefault(f, {}).setdefault(dev, []).append(sh)
        for k, v in p.get("outputs", {}).items():
            outputs.setdefault(k, v)
    models = {}
    for f, gb in sizes.items():
        ld = {dev: max(v) for dev, v in shares.get(f, {}).items()}
        models[f] = {"size_gb": round(gb, 4), "load_s": ld}
    out = {"schema": "daps.profiles/v1", "evidence_level": "testbed", "nodes": nodes, "models": models,
           "outputs": outputs, "sources": sources,
           "method": "merged by tools/merge_profiles.py: device keys mapped, first run per key/device kept; "
                     "model load_s = largest size-weighted share of a unit's cold-minus-warm time"}
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    print(f"{len(nodes)} node keys, {len(models)} models, {len(outputs)} outputs from {len(sources)} runs -> {a.out}")
    for f, m in sorted(models.items()):
        if m["load_s"]:
            print(f"  {f}: {m['size_gb']} GB, load_s {m['load_s']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
