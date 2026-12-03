"""Fixed locations inside the paper repository (all relative to this file, never to a host)."""
from __future__ import annotations

import os
from pathlib import Path

DAPS_ROOT = Path(__file__).resolve().parents[1]          # <repo>/daps
REPO_ROOT = DAPS_ROOT.parent                              # <repo>
ARTIFACT = REPO_ROOT / "artifact"                         # public ESJ submodule (read only)
EXPERIMENTS = DAPS_ROOT / "experiments"
CONFIGS = EXPERIMENTS / "configs"
ANALYSIS = EXPERIMENTS / "analysis"
WORKFLOWS = DAPS_ROOT / "daps" / "workflows"
DATA = DAPS_ROOT / "daps" / "data"
# On the Sparks and pods the code lives outside a checkout; DAPS_RUNS points at the run store.
RUNS = Path(os.environ.get("DAPS_RUNS", EXPERIMENTS / "runs"))
