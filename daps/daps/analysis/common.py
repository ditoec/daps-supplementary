"""Shared by the analysis scripts: read run folders by run ID, stamp generated_by, statistics.

Statistics follow research plan §6: medians with bootstrap 95 % CIs (``trajver.stats``, seeded),
Wilson intervals for rates, paired comparisons on identical request traces.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import numpy as np
from trajver.stats import cluster_bootstrap_median, wilson

from .. import paths


def load_run(run_id: str, runs: Path | None = None) -> tuple[dict, dict, Path]:
    d = (runs or paths.RUNS) / run_id
    return json.loads((d / "manifest.json").read_text()), json.loads((d / "summary.json").read_text()), d


def generated_by(script: str) -> dict:
    try:
        commit = subprocess.check_output(["git", "-C", str(paths.REPO_ROOT), "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        commit = "unknown"
    return {"script": script, "commit": commit}


def median_ci(values, n_boot: int = 10000, seed: int = 20270101) -> tuple[float | None, float | None, float | None]:
    v = [float(x) for x in values if x is not None]
    if not v:
        return None, None, None
    lo, hi = cluster_bootstrap_median(v, list(range(len(v))), n_boot=n_boot, seed=seed)
    return float(np.median(v)), lo, hi


def quantile(values, q: float):
    v = [float(x) for x in values if x is not None]
    return float(np.quantile(v, q)) if v else None


def rate_ci(k: int, n: int) -> tuple[float | None, float, float]:
    lo, hi = wilson(k, n)
    return (k / n if n else None), lo, hi


def evidence(manifests: list[dict]):
    levels = sorted({m.get("evidence_level") for m in manifests})
    return levels[0] if len(levels) == 1 else levels
