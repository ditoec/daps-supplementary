"""build_report.json (methods text, wpD1): which components are built and how their tests ended.

    python -m daps.analysis.build_report --junit pytest.xml [--localnet localnet.xml]

The test counts come from pytest's JUnit XML of the run named on the command line (``pytest
daps/tests --junitxml=pytest.xml``); the component list is the runbook's. Nothing is typed by hand.
"""
from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

from . import write
from .common import generated_by

COMPONENTS = {"2.1": "test_manifest", "2.3": "test_shaper_linkprobe", "3.1": "test_dag", "3.2": "test_handoff",
              "3.3": "test_profile", "3.4": "test_shaper_linkprobe", "3.5": "test_policies",
              "3.6": "test_coordinator", "3.6b": "test_coordinator", "3.7": "test_checks", "3.8": "test_escrow_localnet",
              "3.9": "test_attacks", "3.10": "test_sim", "3.11": "test_theory", "3.12": "test_availability_economics",
              "3.13": "test_sharing", "3.14": "test_analysis", "6.3": "test_hv"}


def parse(junit: Path) -> dict[str, dict]:
    per = defaultdict(lambda: {"passed": 0, "failed": 0, "skipped": 0})
    for tc in ET.parse(junit).getroot().iter("testcase"):
        mod = tc.get("classname", "").split(".")[-1]
        r = per[mod]
        if tc.find("failure") is not None or tc.find("error") is not None:
            r["failed"] += 1
        elif tc.find("skipped") is not None:
            r["skipped"] += 1
        else:
            r["passed"] += 1
    return per


def build(junits: list[Path]) -> dict:
    per = defaultdict(lambda: {"passed": 0, "failed": 0, "skipped": 0})
    for j in junits:
        for mod, r in parse(j).items():
            for k in r:
                per[mod][k] += r[k]
    comps = []
    for cid, mod in COMPONENTS.items():
        r = per.get(mod, {"passed": 0, "failed": 0, "skipped": 0})
        status = "failing" if r["failed"] else "tested" if r["passed"] else "skipped" if r["skipped"] else "no tests run"
        comps.append({"id": cid, "status": status, "tests": mod, **r})
    tot = {k: sum(r[k] for r in per.values()) for k in ("passed", "failed", "skipped")}
    return {"run_ids": [], "generated_by": generated_by("daps/analysis/build_report.py"), "freeze_sha256": None,
            "evidence_level": "testbed", "components": comps, "tests": tot,
            "junit": [str(j) for j in junits]}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--junit", type=Path, action="append", required=True)
    a = ap.parse_args(argv)
    print(write("build_report.json", build(a.junit)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
