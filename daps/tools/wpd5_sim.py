#!/usr/bin/env python3
"""wpD5 simulator study (runbook §8.3, freeze grid ``wpD5_simulator``): configs, runs, run list.

    python daps/tools/wpd5_sim.py setup               # verification + availability trace + configs
    python daps/tools/wpd5_sim.py run [--pools 6 12 32] [--policies ...] [--avail none trace] [--reps 50]

Pools of 6, 12 and 32 providers in equal shares of RTX 3090 / 4090 / 5090 / GB10 (round robin), one owner each,
every provider may verify; caps = card memory minus a 1 GB margin (RTX 3090/4090 23 GB, RTX 5090 31 GB) and
32 GB for a GB10's idle share (the memory-cap check's largest cap). Access link ``home100m40ms`` for every
provider (volunteer GPUs at home; links: null). Mix W1-W5 equal; arrival rate 0.012 requests/s per provider
(set from one measured cell so the pool is loaded but not saturated under D; see the wpD5 README); horizon
3600 s; settlement delay 1.03 s (Devnet median time to confirmed, 2026-12-01). Seeds 1..reps, the same seed for
every policy (paired comparisons). Profiles: ``experiments/configs/wpD5/profiles_mixed.json`` (merge_profiles.py
from the Spark cap-32 and RunPod profile runs). Verification from the freeze's ``verification`` section.
Availability ``trace``: a SYNTHETIC churn trace (no public trace was converted in the compressed schedule):
per provider, alternating available and off periods, exponential with means 1800 s and 300 s, seed 20261201.
Every manifest carries the freeze hash (``checks_freeze_sha256``). Run IDs go to ``runs_<grid>.txt``.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

D = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(D), str(D.parent / "artifact" / "code")]
from daps import simrun  # noqa: E402

CFG = D / "experiments" / "configs" / "wpD5"
FREEZE = D / "experiments" / "configs" / "freeze_wpD.json"
DEVICES = ["rtx3090", "rtx4090", "rtx5090", "spark"]
CAP = {"rtx3090": 23, "rtx4090": 23, "rtx5090": 31, "spark": 32}
HORIZON, RATE_PER_PROVIDER = 3600, 0.03
POLICIES = ["P0", "P1", "P2", "P3", "P4", "P5", "D", "D-res", "D-link", "D-ver", "D-set", "D-avail", "D-part"]


def setup() -> None:
    CFG.mkdir(parents=True, exist_ok=True)
    fz = json.loads(FREEZE.read_text())["verification"]
    ver = {"calibrated_pairs": fz["calibrated_pairs"], "p": fz["sampling_rate"], "k": 3, "c0": 0.0, "T": 30,
           "rho": 1.0, "v0": 0.0, "settlement_fee": 0.0, "value_of_time": 1.0, "price_per_s": 1.0,
           "base_bond": 0.0, "replace_delay_s": 0.0,
           "_note": "from freeze_wpD.json verification; money terms 0 (no dated price for SOL or electricity); "
                    "the settlement delay is modelled as time (settle_delay_s 1.03 s)"}
    (CFG / "verification_wpD5.json").write_text(json.dumps(ver, indent=1) + "\n")
    rng = random.Random(20261201)
    provs = {}
    for i in range(32):
        t, iv = 0.0, []
        while t < HORIZON:
            t += rng.expovariate(1 / 1800)
            if t >= HORIZON:
                break
            off = min(HORIZON, t + rng.expovariate(1 / 300))
            iv.append([round(t, 3), round(off, 3)])
            t = off
        provs[f"p{i:02d}"] = iv
    (CFG / "availability_synthetic.json").write_text(json.dumps(
        {"schema": "daps.availability_trace/v1", "window": [0, HORIZON], "providers": provs,
         "source": "SYNTHETIC (not a measured trace): exponential available 1800 s / off 300 s, seed 20261201"}, indent=1) + "\n")
    print("setup written to", CFG)


def config(n: int, policy: str, avail: str, seed: int) -> dict:
    provs = [{"id": f"p{i:02d}", "owner": f"o{i:02d}", "device": DEVICES[i % 4], "mem_cap_gb": CAP[DEVICES[i % 4]],
              "link": "home100m40ms"} for i in range(n)]
    return {"schema": "daps.simconfig/v1", "policy": policy, "pool": f"mixed{n}", "link_profile": "home100m40ms",
            "providers": provs, "profiles": "../profiles_mixed.json", "links": None,
            "verification": "../verification_wpD5.json", "mix": {w: 1 for w in ("W1", "W2", "W3", "W4", "W5")},
            "arrival_rate": RATE_PER_PROVIDER * n, "horizon_s": HORIZON, "seed": seed,
            "trace": "../availability_synthetic.json" if avail == "trace" else None, "settle_delay_s": 1.03,
            "freeze": "../../freeze_wpD.json"}


def _one(args):
    n, pol, av, seed, name = args
    p = CFG / "cfg" / f"{name}.json"
    p.write_text(json.dumps(config(n, pol, av, seed)))
    t0 = time.time()
    try:
        d = simrun.run(p, name, wp="wpD5")
        return d.name, time.time() - t0, None
    except Exception as e:  # noqa: BLE001
        return name, time.time() - t0, f"{type(e).__name__}: {str(e)[:200]}"


def run(pools, pols, avails, reps, tag, workers=6, reps32=None, seed_from=1) -> None:
    from concurrent.futures import ProcessPoolExecutor
    out = CFG / f"runs_{tag}.txt"
    done = set(out.read_text().split()) if out.exists() else set()
    (CFG / "cfg").mkdir(exist_ok=True)
    jobs = []
    for n in pools:
        for av in avails:
            for seed in range(seed_from, (reps32 if (n == 32 and reps32) else reps) + 1):
                for pol in pols:
                    name = f"sim-mixed{n}-{av}-{pol.lower()}-s{seed:02d}"
                    if not any(name in r for r in done):
                        jobs.append((n, pol, av, seed, name))
    jobs.sort(key=lambda j: (j[3], -j[0]))  # seed-major: every cell gains repetitions evenly, big pools first per seed
    print(f"{len(jobs)} runs, {workers} workers", flush=True)
    with ProcessPoolExecutor(workers) as ex:
        for rid, dt, err in ex.map(_one, jobs, chunksize=1):
            if err:
                print(f"FAILED {rid}: {err}", flush=True)
            else:
                with out.open("a") as f:
                    f.write(rid + "\n")
                print(f"{rid} {dt:.1f}s", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["setup", "run"])
    ap.add_argument("--pools", nargs="*", type=int, default=[6, 12, 32])
    ap.add_argument("--policies", nargs="*", default=POLICIES)
    ap.add_argument("--avail", nargs="*", default=["none", "trace"])
    ap.add_argument("--reps", type=int, default=50)
    ap.add_argument("--tag", default="main")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--seed-from", type=int, default=1, help="first seed (to add repetitions beside a running grid)")
    ap.add_argument("--reps32", type=int, default=None, help="repetitions for the 32-provider pool")
    a = ap.parse_args()
    setup() if a.cmd == "setup" else run(a.pools, a.policies, a.avail, a.reps, a.tag, a.workers, a.reps32, a.seed_from)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
