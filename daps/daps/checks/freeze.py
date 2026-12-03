"""The frozen check file (runbook 3.7, §7): thresholds are read only from a frozen, hashed file.

Anjas writes ``experiments/configs/freeze_wpD.json`` at G-D2 and hashes it; every later manifest
carries the hash (``checks_freeze_sha256``). :func:`load` refuses a file

* whose SHA-256 differs from the hash the run was started with,
* that is not marked ``"frozen": true``,
* that gives a tolerance check without a metric and a numeric threshold.

Layout (the per-node part; the freeze file has other sections too)::

    {"schema": "daps.freeze/v1", "frozen": true,
     "checks": {"VAEDecode": {"mode": "tolerance", "metric": "psnr", "threshold": <number>},
                "CLIPTextEncode": {"mode": "exact"},
                "Canny": {"mode": "inherit"}}}

No thresholds are written in code or in this repository before G-D2.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .metrics import DIRECTION

MODES = ("exact", "tolerance", "inherit")


class FreezeError(ValueError):
    pass


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load(path: str | Path, expected_sha256: str) -> dict:
    raw = Path(path).read_bytes()
    got = hashlib.sha256(raw).hexdigest()
    if not expected_sha256 or got != expected_sha256:
        raise FreezeError(f"{path}: sha256 {got} does not match the frozen hash {expected_sha256!r}")
    d = json.loads(raw)
    if d.get("frozen") is not True:
        raise FreezeError(f"{path} is not marked frozen")
    checks = d.get("checks")
    if not isinstance(checks, dict):
        raise FreezeError(f"{path} has no 'checks' section")
    for node, c in checks.items():
        if c.get("mode") not in MODES:
            raise FreezeError(f"{node}: mode must be one of {MODES}")
        if c["mode"] == "tolerance":
            if c.get("metric") not in DIRECTION:
                raise FreezeError(f"{node}: tolerance needs a metric in {sorted(DIRECTION)}")
            if not isinstance(c.get("threshold"), (int, float)) or isinstance(c.get("threshold"), bool):
                raise FreezeError(f"{node}: tolerance needs a numeric threshold")
    return d
