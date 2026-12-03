#!/usr/bin/env python3
"""Size of the L1-S difference of a sharing run against M0, job by job (W1, runs of ``worker_smoke.py share``).

    python daps/tools/l1s_metrics.py <runs dir> <m0 run id> <mode run id> <batch> > metrics.jsonl

Per job: image PSNR (8-bit RGB) and maximum absolute pixel difference; for the trajectory, relative L2 and
maximum absolute error of the final latent (last committed ``x``) and of the first denoised prediction
D_000 (element 0 for M3, ``batch`` > 1). Runs inside the research image (torch, safetensors, PIL).
Descriptive pre-check for the ops report only; the checks themselves are calibrated at G-D2.
"""
import json
import math
import sys
from pathlib import Path

import numpy as np
import torch
from PIL import Image
from safetensors.torch import load_file

runs, r0, rm, batch = Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])


def traj(run: str, job: str) -> Path:
    hits = sorted((runs / run / "raw").glob(f"output_S*/trajectories/{job}-n3/trajectory.safetensors"))
    return hits[0]


def el0(t: torch.Tensor) -> torch.Tensor:
    return t[0:1] if batch > 1 and t.dim() > 0 and t.shape[0] == batch else t


def err(a: torch.Tensor, b: torch.Tensor) -> tuple[float, float]:
    a, b = a.double(), b.double()
    return float((a - b).norm() / a.norm()), float((a - b).abs().max())


for line in (runs / rm / "jobs.jsonl").read_text().splitlines():
    r = json.loads(line)
    if not r.get("ok"):
        continue
    j = r["job_id"]
    ia = np.asarray(Image.open(runs / r0 / "raw" / "images" / f"{j}.png").convert("RGB"), dtype=np.float64)
    ib = np.asarray(Image.open(runs / rm / "raw" / "images" / f"{j}.png").convert("RGB"), dtype=np.float64)
    mse = float(((ia - ib) ** 2).mean())
    ta, tb = load_file(str(traj(r0, j))), load_file(str(traj(rm, j)))
    xs = sorted(k for k in ta if k.startswith("x_"))
    rl_x, ma_x = err(ta[xs[-1]], el0(tb[xs[-1]]))
    rl_d, ma_d = err(ta["D_000"], el0(tb["D_000"]))
    print(json.dumps({"job_id": j, "psnr_db": None if mse == 0 else round(10 * math.log10(255 ** 2 / mse), 3),
                      "max_abs_px": int(np.abs(ia - ib).max()), "x_last": xs[-1],
                      "x_last_rel_l2": rl_x, "x_last_max_abs": ma_x, "d0_rel_l2": rl_d, "d0_max_abs": ma_d}))
