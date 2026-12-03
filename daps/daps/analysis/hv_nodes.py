"""hv_nodes.json (D3.1): honest variation per non-sampler node type and device pair.

    python -m daps.analysis.hv_nodes --scope generation RUN_A:RUN_B [RUN_A:RUN_B ...] \
        [--assigned assigned_checks.json] [--freeze <sha256>]

Each pair is two ``daps.hv`` device runs on the same committed inputs (scope ``unit`` for Spark to
Spark, ``generation`` across GPU generations, ``sharing`` for a mode against M0). Per node type: the
bitwise-equal fraction, and medians of max-abs and relative L2 error; for images PSNR and SSIM, for
embeddings (CONDITIONING) cosine similarity. The check assigned to each node type is Anjas's decision
at G-D2 (a JSON {node_type: mode}); before that the file has an empty mapping.
"""
from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path

from .. import handoff
from ..checks import metrics
from . import write
from .common import generated_by, load_run

IMAGE_KINDS = ("IMAGE",)


def _load(d: Path, rel: str, job: str, hid: str):
    value, _ = handoff.decode((d / rel).read_bytes(), job, hid)
    return value


def _tensors(value):
    if isinstance(value, dict) and "samples" in value:
        return "LATENT", [value["samples"]]
    if isinstance(value, list):
        out = []
        for t, extra in value:
            out.append(t)
            if extra.get("pooled_output") is not None:
                out.append(extra["pooled_output"])
        return "CONDITIONING", out
    return ("IMAGE" if value.dim() == 4 and value.shape[-1] in (1, 3, 4) else "MASK"), [value]


def compare(dir_a: Path, dir_b: Path) -> dict[str, dict]:
    ia = json.loads((dir_a / "outputs" / "index.json").read_text())
    ib = {it["job_id"]: it for it in json.loads((dir_b / "outputs" / "index.json").read_text())["items"]}
    acc = defaultdict(lambda: defaultdict(list))
    for it in ia["items"]:
        other = ib.get(it["job_id"])
        if not other or "outputs" not in it or "outputs" not in other:
            continue
        key = "+".join(it["node_types"])
        for hid, f in it["outputs"].items():
            if hid not in other["outputs"]:
                continue
            ka, ta = _tensors(_load(dir_a, f["file"], it["job_id"], hid))
            _, tb = _tensors(_load(dir_b, other["outputs"][hid]["file"], it["job_id"], hid))
            a = acc[key]
            a["bitwise"].append(all(metrics.bitwise_equal(x, y) for x, y in zip(ta, tb)))
            a["max_abs"].append(max(metrics.max_abs(x, y) for x, y in zip(ta, tb)))
            a["rel_l2"].append(max(metrics.rel_l2(x, y) for x, y in zip(ta, tb)))
            if ka == "IMAGE":
                a["psnr"].append(metrics.psnr(ta[0], tb[0]))
                if min(ta[0].shape[1:3]) >= 7:
                    a["ssim"].append(metrics.ssim(ta[0], tb[0]))
            if ka == "CONDITIONING":
                a["cosine"].append(min(metrics.cosine(x, y) for x, y in zip(ta, tb)))
    return acc


def build(pairs: list[tuple[str, str]], scope: str, assigned: dict | None = None, freeze_sha256: str | None = None,
          runs=None) -> dict:
    rows, ids, levels = [], [], set()
    for ra, rb in pairs:
        ma, _, da = load_run(ra, runs)
        mb, _, db = load_run(rb, runs)
        levels |= {ma.get("evidence_level"), mb.get("evidence_level")}
        ids += [ra, rb]
        for node_type, a in sorted(compare(da, db).items()):
            med = lambda k: statistics.median(a[k]) if a.get(k) else None  # noqa: E731
            rows.append({"node_type": node_type, "device_a": ma.get("device", ra), "device_b": mb.get("device", rb),
                         "scope": scope, "n": len(a["bitwise"]),
                         "bitwise_equal_fraction": sum(a["bitwise"]) / len(a["bitwise"]),
                         "max_abs_median": med("max_abs"), "rel_l2_median": med("rel_l2"),
                         "psnr_median": med("psnr"), "ssim_median": med("ssim"), "cosine_median": med("cosine")})
    lv = sorted(x for x in levels if x)
    return {"run_ids": ids, "generated_by": generated_by("daps/analysis/hv_nodes.py"),
            "freeze_sha256": freeze_sha256, "evidence_level": lv[0] if len(lv) == 1 else lv,
            "rows": rows, "assigned_checks": assigned or {}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pairs", nargs="+", help="RUN_A:RUN_B")
    ap.add_argument("--scope", required=True, choices=["unit", "generation", "sharing"])
    ap.add_argument("--assigned", type=Path)
    ap.add_argument("--freeze")
    a = ap.parse_args(argv)
    assigned = json.loads(a.assigned.read_text()) if a.assigned else None
    print(write("hv_nodes.json", build([tuple(p.split(":", 1)) for p in a.pairs], a.scope, assigned, a.freeze)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
