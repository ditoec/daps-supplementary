#!/usr/bin/env python3
"""wpD5: pseudonymise the machine name in simulator run manifests before commit (the repository is public).

    python daps/tools/wpd5_scrub.py experiments/runs/*-wpD5-sim-*

``manifest.json`` → ``node.hostname``: a Spark host name (``<site>-dgx-N``) becomes ``sparkN``; the operator's
laptop (macOS) becomes ``operator-mac``. Nothing else changes (tools/sanitize_runs.py covers the Spark container
names, which simulator runs do not have). Idempotent; exits 1 if a host-like string is left.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DGX = re.compile(r"^[a-z]+-dgx-(\d+)$")
LEAK = re.compile(r"[a-z]+-dgx-\d|MacBook|\.local\b|10\.\d+\.\d+\.\d+")


def main() -> int:
    bad = 0
    for d in map(Path, sys.argv[1:]):
        p = d / "manifest.json"
        if not p.exists():
            continue
        m = json.loads(p.read_text())
        h = (m.get("node") or {}).get("hostname")
        if h and h not in ("operator-mac",) and not re.fullmatch(r"spark\d+", h):
            g = DGX.match(h)
            m["node"]["hostname"] = f"spark{g[1]}" if g else ("operator-mac" if "macOS" in m["node"].get("os", "") else "redacted")
            p.write_text(json.dumps(m, indent=1) + "\n")
        if LEAK.search(p.read_text()):
            print("left:", p)
            bad = 1
    return bad


if __name__ == "__main__":
    raise SystemExit(main())
