#!/usr/bin/env python3
"""Run the ESJ ``spark_run.py`` unchanged except for its free-disk floor (``DISK_MIN_GB``, 200 GB there).

    DAPS_DISK_MIN_GB=50 python3 spark_run_disk.py <spark_run.py arguments>

Operator decision 2026-12-01: the 200 GB disk guard may be set aside for DAPS runs; the floor kept here
(default 50 GB) still stops a run before the disk fills. Everything else (memory guard, labels, co-tenant log)
is the ESJ code as deployed in ``~/esj/code/tools/spark_run.py``. ``DAPS_DOCKER_NETWORK=host`` adds
``--network host`` to the container (multi-Spark testbed: workers bind on the internal fabric address).
"""
import importlib.util
import os
import sys
from pathlib import Path

path = Path.home() / "esj" / "code" / "tools" / "spark_run.py"
spec = importlib.util.spec_from_file_location("spark_run", path)
mod = importlib.util.module_from_spec(spec)
sys.argv[0] = str(path)
spec.loader.exec_module(mod)
mod.DISK_MIN_GB = float(os.environ.get("DAPS_DISK_MIN_GB", "50"))
if os.environ.get("DAPS_DOCKER_NETWORK") == "host":
    # opt-in (testbed across Sparks, 2026-12-01): the container shares the host's network namespace so a
    # worker can bind its proxy and hand-off server on the Spark's internal fabric address
    _sh = mod.sh

    def _sh_host(*args, **kw):
        if args[:3] == ("docker", "run", "-d"):
            args = (*args[:3], "--network", "host", *args[3:])
        return _sh(*args, **kw)
    mod.sh = _sh_host
sys.exit(mod.main())
