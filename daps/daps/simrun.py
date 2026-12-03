"""One simulator run as a run folder (runbook 3.10, §8.3): config in, manifest + summary out.

    python -m daps.simrun CONFIG.json --name sim-mix-d-12p [--wp wpD5]

Config (``daps.simconfig/v1``)::

    {"policy": "D", "pool": "<name>", "link_profile": "<name>",
     "providers": [{"id": .., "owner": .., "device": .., "mem_cap_gb": .., "link": .., ...}],
     "profiles": "<path>", "links": "<path or null>", "verification": "<path>",
     "mix": {"W1": 1, "W2": 1}, "arrival_rate": <1/s>, "horizon_s": <s>, "seed": <int>,
     "trace": "<availability trace path or null>", "settle_delay_s": <s>,
     "freeze": "<path of freeze_wpD.json, optional: its hash goes into the manifest>"}

Every input file is hashed into the manifest (evidence_level ``simulator``); the request trace
(seeded Poisson, :mod:`daps.loadgen`) is written next to it, so policies compared on the same seed
see the same requests (paired comparisons). ``summary.json`` holds one row per request (workflow,
arrival, completion, latency, K) and the run's totals; analysis scripts read only that.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import availability, loadgen, manifest, policies, workloads
from .model import Links, Profiles, Provider, State, VerificationConfig
from .sim import Request, Simulator


def load_config(path: str | Path) -> dict:
    d = json.loads(Path(path).read_text())
    if d.get("schema") != "daps.simconfig/v1":
        raise ValueError(f"{path}: schema must be daps.simconfig/v1")
    return d


def build(cfg: dict, base: Path):
    rel = lambda p: None if p is None else (Path(p) if Path(p).is_absolute() else base / p)  # noqa: E731
    provs = [Provider(**p) for p in cfg["providers"]]
    links = Links.from_measured(rel(cfg["links"]), access={p.id: p.link for p in provs}) if cfg.get("links") \
        else Links(access={p.id: p.link or "local" for p in provs})
    st = State(Profiles.load(rel(cfg["profiles"])), links, VerificationConfig.load(rel(cfg["verification"])))
    trace = availability.Trace.load(rel(cfg["trace"])) if cfg.get("trace") else None
    if trace is not None:
        availability.apply_history(provs, availability.history(trace))
    return provs, st, trace, rel


def run(config_path: str | Path, name: str, wp: str = "wpD5", runs: Path | None = None) -> Path:
    config_path = Path(config_path)
    cfg = load_config(config_path)
    provs, st, trace, rel = build(cfg, config_path.parent)
    arrivals = loadgen.generate(cfg["seed"], cfg["arrival_rate"], cfg["horizon_s"], cfg["mix"], ["sim"])
    fields = manifest.daps_fields(
        policy=cfg["policy"], policy_params={}, workflow_id="+".join(sorted(cfg["mix"])),
        workflow_sha256=manifest.sha256_json({w: workloads.template(w) for w in sorted(cfg["mix"])}),
        profiles=rel(cfg["profiles"]), links=rel(cfg.get("links")),
        link_profile={p.id: p.link for p in provs}, mem_cap_gb={p.id: p.mem_cap_gb for p in provs},
        arrival_rate=cfg["arrival_rate"], verification_config=rel(cfg["verification"]),
        availability_trace=rel(cfg.get("trace")), reclaim_source="trace" if trace else "none",
        checks_freeze=rel(cfg.get("freeze")), evidence_level="simulator")
    d, m = manifest.start(wp, name, f"simulator run, policy {cfg['policy']}", fields, runs=runs,
                          config=cfg, config_sha256=manifest.sha256_file(config_path))
    loadgen.write(arrivals, d / "request_trace.json")
    m["request_trace_sha256"] = manifest.sha256_file(d / "request_trace.json")
    reqs = [Request(a["job_id"], a["t"], workloads.load(a["workflow_id"])) for a in arrivals]
    sim = Simulator(provs, st, policies.get(cfg["policy"]), trace=trace,
                    settle_delay_s=cfg.get("settle_delay_s", 0.0), seed=cfg["seed"])
    res = sim.run(reqs)
    summary = {"run_id": m["run_id"], "policy": cfg["policy"], "pool": cfg.get("pool"),
               "link_profile": cfg.get("link_profile"), "mix": cfg["mix"], "seed": cfg["seed"],
               "evidence_level": "simulator", **{k: v for k, v in res.items() if k not in ("evidence_level",)}}
    manifest.finish(d, m, summary)
    return d


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--name", required=True)
    ap.add_argument("--wp", default="wpD5")
    a = ap.parse_args(argv)
    print("run:", run(a.config, a.name, a.wp))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
