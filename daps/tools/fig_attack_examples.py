#!/usr/bin/env python3
"""Figure: what the image-producing attacks look like, one test job, verifier re-execution vs provider output.

    python tools/fig_attack_examples.py --job W1-p000 --subjob u8 --ref REF_RUN --panel AD1=PROV_RUN:VER_RUN ... \
        --out /runs/<run>/fig_attack_examples_w1.png

Runs where the output tensors are (a research container on the verifier Spark: torch, PIL). Each panel is the
committed IMAGE output of the sub-job (VAEDecode or upscaler), decoded from its hand-off file; the label under
it is the verifier's verdict and check score for that sub-job (from the verify run's label-free
``verdicts.jsonl``), and the attack name comes from the operator's panel list, not from any file the verifier
read. Large images are downscaled to --size pixels on the long side (a centre crop of --crop pixels first, if
given, so the upscaler's detail is visible). Writes ``<out>.json`` with the plotted numbers.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

WS = Path(os.environ.get("DAPS_WS", Path(__file__).resolve().parents[2]))
for p in (WS / "daps", WS / "artifact" / "code"):
    sys.path.insert(0, str(p))

from PIL import Image, ImageDraw  # noqa: E402

from daps import handoff, paths  # noqa: E402


def _img(run: str, job: str, subjob: str, crop: int | None, size: int):
    idx = json.loads((paths.RUNS / run / "outputs" / "index.json").read_text())
    it = next(r for r in idx["items"] if r["job"] == job and r["subjob"] == subjob)
    hid, f = next(iter(it["outputs"].items()))
    v, _ = handoff.decode((paths.RUNS / run / f["file"]).read_bytes(), it["job_id"], hid)
    a = (v[0].float().clamp(0, 1) * 255).round().byte().cpu().numpy()
    im = Image.fromarray(a)
    if crop:
        w, h = im.size
        im = im.crop(((w - crop) // 2, (h - crop) // 2, (w + crop) // 2, (h + crop) // 2))
    im.thumbnail((size, size), Image.LANCZOS)
    return im, list(v.shape)


def _verdict(run: str, job: str, subjob: str) -> dict:
    for x in (paths.RUNS / run / "verdicts.jsonl").read_text().splitlines():
        r = json.loads(x)
        if r["job_id"] == job and r["subjob"] == subjob:
            c = r["checks"][0] if r.get("checks") else {}
            return {"verdict": r["verdict"], "metric": c.get("metric") or c.get("mode"), "score": c.get("score")}
    return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--job", required=True)
    ap.add_argument("--subjob", required=True)
    ap.add_argument("--ref", required=True)
    ap.add_argument("--panel", action="append", default=[], help="NAME=PROVIDER_RUN:VERIFY_RUN")
    ap.add_argument("--crop", type=int, default=None)
    ap.add_argument("--size", type=int, default=384)
    ap.add_argument("--out", required=True, type=Path)
    a = ap.parse_args()
    panels = [("verifier re-execution", *_img(a.ref, a.job, a.subjob, a.crop, a.size), {})]
    for p in a.panel:
        name, runs = p.split("=", 1)
        prov, ver = runs.split(":")
        im, shape = _img(prov, a.job, a.subjob, a.crop, a.size)
        panels.append((name, im, shape, _verdict(ver, a.job, a.subjob)))
    pad, text_h = 8, 34
    W = sum(im.size[0] for _, im, _, _ in panels) + pad * (len(panels) + 1)
    H = max(im.size[1] for _, im, _, _ in panels) + 2 * pad + text_h
    canvas = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(canvas)
    x = pad
    rows = []
    for name, im, shape, v in panels:
        canvas.paste(im, (x, pad))
        s = v.get("score")
        sc = "" if s is None else (f" {v['metric']} {'inf' if s == float('inf') else f'{s:.3g}'}")
        d.text((x, pad + im.size[1] + 4), name, fill=(31, 31, 30))
        d.text((x, pad + im.size[1] + 18), (v.get("verdict", "") + sc) if v else "reference", fill=(107, 106, 100))
        rows.append({"panel": name, "shape": shape, **v})
        x += im.size[0] + pad
    a.out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(a.out)
    a.out.with_suffix(".json").write_text(json.dumps({"job": a.job, "subjob": a.subjob, "ref": a.ref, "crop": a.crop,
                                                     "panels": rows}, indent=1, default=str))
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
