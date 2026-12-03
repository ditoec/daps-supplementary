#!/usr/bin/env python3
"""Image sheet for the L1-S runs: per job one row M0 | M3x2 element 0 | M3x4 element 0 | |M0 - M3x2| x8.

    python daps/tools/l1s_sheet.py <runs dir> <m0 run> <m3x2 run> <m3x4 run> <metrics.jsonl of m3x2> <out.jpg>

Rows: the jobs with the lowest, median and highest PSNR of M3x2 against M0 (two of each). Labels carry
the job ID and that PSNR. Runs in the research image (PIL, numpy).
"""
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

runs, r0, r2, r4, met, out = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4], Path(sys.argv[5]), Path(sys.argv[6])
rows = sorted((json.loads(l) for l in met.read_text().splitlines()), key=lambda r: r["psnr_db"] or 1e9)
pick = rows[:2] + rows[len(rows) // 2 - 1: len(rows) // 2 + 1] + rows[-2:]
T, PAD, HEAD = 256, 6, 22
sheet = Image.new("RGB", (4 * T + 5 * PAD, len(pick) * (T + HEAD) + PAD + HEAD), "white")
d = ImageDraw.Draw(sheet)
for c, name in enumerate(["M0", "M3x2 (element 0)", "M3x4 (element 0)", "|M0 - M3x2| x8"]):
    d.text((PAD + c * (T + PAD), 4), name, fill="black")
for i, r in enumerate(pick):
    j = r["job_id"]
    ims = [Image.open(runs / run / "raw" / "images" / f"{j}.png").convert("RGB") for run in (r0, r2, r4)]
    diff = np.clip(np.abs(np.asarray(ims[0], np.int16) - np.asarray(ims[1], np.int16)) * 8, 0, 255).astype(np.uint8)
    y = HEAD + i * (T + HEAD)
    d.text((PAD, y + 2), f"{j}  PSNR M3x2 vs M0 {r['psnr_db']:.1f} dB", fill="black")
    for c, im in enumerate(ims + [Image.fromarray(diff)]):
        sheet.paste(im.resize((T, T)), (PAD + c * (T + PAD), y + HEAD - 4))
sheet.save(out, quality=90)
print(out, file=sys.stderr)
