"""Seeded Poisson load generator (runbook 3.6), shared by the coordinator and the simulator.

    arrivals = generate(seed=1, rate_per_s=0.01, horizon_s=3600, mix={"W1": 1, "W2": 1}, prompts=[...])

Each arrival has a time, a workflow, its prompt(s), a seed and a job ID. Same seed, same list, so
every policy sees the same request trace (paired comparisons, plan §6 statistics). The trace is
written to ``request_trace.json`` and its sha256 goes into the manifest (runbook §4).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .sim.engine import poisson_arrivals


def generate(seed: int, rate_per_s: float, horizon_s: float, mix: dict[str, float], prompts: list[str],
             prompts_per_job: dict[str, int] | None = None) -> list[dict]:
    if not prompts:
        raise ValueError("need prompts (copied by hash from the ESJ splits; never the test split before G-D2)")
    rng = np.random.default_rng(seed)
    times = poisson_arrivals(rng, rate_per_s, horizon_s)
    wids = sorted(mix)
    w = np.array([mix[k] for k in wids], dtype=float)
    w /= w.sum()
    ppj = {"W3": 4, **(prompts_per_job or {})}
    out = []
    for i, t in enumerate(times):
        wid = wids[int(rng.choice(len(wids), p=w))]
        k = ppj.get(wid, 1)
        ps = [prompts[int(j)] for j in rng.integers(0, len(prompts), k)]
        out.append({"t": float(t), "workflow_id": wid, "prompts": ps, "seed": int(rng.integers(0, 2**32)),
                    "job_id": f"j{seed}-{i:05d}"})
    return out


def write(trace: list[dict], path: str | Path) -> None:
    Path(path).write_text(json.dumps({"schema": "daps.request_trace/v1", "arrivals": trace}, indent=1) + "\n")
