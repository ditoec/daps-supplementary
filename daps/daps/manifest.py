"""DAPS run manifests: the ESJ manifest (``trajver.manifest``) plus the fields of runbook §4.

The ESJ writer is used as is and is not edited. This module only

* points it at the DAPS run store (``daps/experiments/runs`` or ``$DAPS_RUNS``) for the call,
* makes run IDs with DAPS work-package prefixes (``wpD0`` … ``wpD6``),
* adds the DAPS fields, and refuses to finish a run whose manifest lacks one of them.

``git_commit`` keeps its ESJ meaning, the commit of the code that ran, which for DAPS is
``daps_commit`` (the paper repository); ``trajver_commit`` is the ``artifact/`` submodule commit.
"""
from __future__ import annotations

import contextlib
import datetime as _dt
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Iterator

from . import paths

WP_RE = re.compile(r"^wpD[0-7]$")   # wpD7: the H2b addendum (runbook 8.4)
EVIDENCE_LEVELS = ("testbed", "simulator", "analytical")
RECLAIM_SOURCES = ("trace", "spark_run", "none")
ESCROW_CLUSTERS = ("local", "devnet")

# runbook §4: required on every DAPS manifest (on top of every ESJ field)
REQUIRED = (
    "daps_commit", "trajver_commit",
    "policy", "policy_params",
    "workflow_id", "workflow_sha256",
    "profiles_sha256", "links_sha256",
    "link_profile", "mem_cap_gb",
    "request_trace_sha256", "arrival_rate",
    "verification_config_sha256", "checks_freeze_sha256",
    "availability_trace_sha256", "reclaim_source",
    "power_sampling_ms", "power_log_sha256",
    "evidence_level",
)
# required only for some runs
ESCROW_FIELDS = ("escrow_cluster", "program_id")
OPTIONAL = ("attack",)  # labelled runs only; never copied into verifier inputs


def _git(cwd: Path, *args: str) -> str:
    try:
        return subprocess.check_output(["git", "-C", str(cwd), *args], text=True,
                                       stderr=subprocess.DEVNULL).strip()
    except Exception:
        return "unknown"


def daps_commit() -> str:
    return os.environ.get("DAPS_GIT_COMMIT") or _git(paths.REPO_ROOT, "rev-parse", "HEAD")


def trajver_commit() -> str:
    """The artifact submodule commit (rule 6: trajver at the artifact/ submodule commit)."""
    return os.environ.get("DAPS_TRAJVER_COMMIT") or _git(paths.ARTIFACT, "rev-parse", "HEAD")


def sha256_file(path: str | Path | None) -> str | None:
    if path is None:
        return None
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def sha256_json(obj: Any) -> str:
    """Hash of a JSON value in canonical form (sorted keys, no spaces)."""
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def run_id(wp: str, name: str, date: _dt.date | None = None, runs: Path | None = None) -> str:
    """``YYYYMMDD-wpDn-<name>-<nn>`` with the next free nn (runbook §0 rule 2)."""
    if not WP_RE.match(wp):
        raise ValueError(f"DAPS work packages are wpD0..wpD7, got {wp!r}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name):
        raise ValueError(f"run name must be lower-case letters, digits and '-', got {name!r}")
    runs = runs or paths.RUNS
    stem = f"{(date or _dt.date.today()):%Y%m%d}-{wp}-{name}"
    n = 1
    while (runs / f"{stem}-{n:02d}").exists():
        n += 1
    return f"{stem}-{n:02d}"


def validate(m: dict, escrow: bool = False) -> list[str]:
    """Problems with the DAPS part of a manifest (empty list = complete)."""
    errs = [f"missing {k}" for k in REQUIRED if k not in m]
    if escrow:
        errs += [f"missing {k}" for k in ESCROW_FIELDS if k not in m]
    if "evidence_level" in m and m["evidence_level"] not in EVIDENCE_LEVELS:
        errs.append(f"evidence_level must be one of {EVIDENCE_LEVELS}")
    if "reclaim_source" in m and m["reclaim_source"] not in RECLAIM_SOURCES:
        errs.append(f"reclaim_source must be one of {RECLAIM_SOURCES}")
    if m.get("escrow_cluster") is not None and m["escrow_cluster"] not in ESCROW_CLUSTERS:
        errs.append(f"escrow_cluster must be one of {ESCROW_CLUSTERS}")
    if "link_profile" in m and not isinstance(m["link_profile"], dict):
        errs.append("link_profile must map 'workerA|workerB' to a profile name")
    if "mem_cap_gb" in m and not isinstance(m["mem_cap_gb"], dict):
        errs.append("mem_cap_gb must map worker to GB")
    return errs


@contextlib.contextmanager
def _esj_runs_at(runs: Path) -> Iterator[None]:
    """Point the ESJ writer at the DAPS run store for one call (it reads a module global)."""
    from trajver import manifest as esj

    old_runs, old_env = esj.RUNS, os.environ.get("TRAJVER_GIT_COMMIT")
    esj.RUNS = runs
    if old_env is None:
        os.environ["TRAJVER_GIT_COMMIT"] = daps_commit()
    try:
        yield
    finally:
        esj.RUNS = old_runs
        if old_env is None:
            os.environ.pop("TRAJVER_GIT_COMMIT", None)


def daps_fields(*, policy: str, policy_params: dict, workflow_id: str, workflow: dict | None = None,
                workflow_sha256: str | None = None, profiles: Path | None = None, links: Path | None = None,
                link_profile: dict | None = None, mem_cap_gb: dict | None = None,
                request_trace: Path | None = None, arrival_rate: float | None = None,
                verification_config: Path | None = None, checks_freeze: Path | None = None,
                availability_trace: Path | None = None, reclaim_source: str = "none",
                power_sampling_ms: int | None = None, power_log: Path | None = None,
                evidence_level: str, attack: str | None = None,
                escrow_cluster: str | None = None, program_id: str | None = None) -> dict:
    """The runbook §4 fields. Files are hashed here, so the manifest records what was read."""
    f = {
        "daps_commit": daps_commit(), "trajver_commit": trajver_commit(),
        "policy": policy, "policy_params": policy_params,
        "workflow_id": workflow_id,
        "workflow_sha256": workflow_sha256 or (sha256_json(workflow) if workflow is not None else None),
        "profiles_sha256": sha256_file(profiles), "links_sha256": sha256_file(links),
        "link_profile": link_profile or {}, "mem_cap_gb": mem_cap_gb or {},
        "request_trace_sha256": sha256_file(request_trace), "arrival_rate": arrival_rate,
        "verification_config_sha256": sha256_file(verification_config),
        "checks_freeze_sha256": sha256_file(checks_freeze),
        "availability_trace_sha256": sha256_file(availability_trace), "reclaim_source": reclaim_source,
        "power_sampling_ms": power_sampling_ms, "power_log_sha256": sha256_file(power_log),
        "evidence_level": evidence_level,
    }
    if attack is not None:
        f["attack"] = attack
    if escrow_cluster is not None or program_id is not None:
        f["escrow_cluster"], f["program_id"] = escrow_cluster, program_id
    return f


def start(wp: str, name: str, purpose: str, fields: dict, rid: str | None = None,
          runs: Path | None = None, escrow: bool = False, **esj_fields) -> tuple[Path, dict]:
    """Start a DAPS run: the ESJ manifest (every ESJ field) plus ``fields`` from :func:`daps_fields`."""
    errs = validate(fields, escrow=escrow)
    if errs:
        raise ValueError("incomplete DAPS manifest: " + "; ".join(errs))
    runs = runs or paths.RUNS
    rid = rid or run_id(wp, name, runs=runs)
    if not WP_RE.match(wp):
        raise ValueError(f"DAPS work packages are wpD0..wpD7, got {wp!r}")
    from trajver import manifest as esj

    with _esj_runs_at(runs):
        d, m = esj.start(wp, name, purpose, rid=rid, **esj_fields, **fields)
    return d, m


def finish(d: Path, manifest: dict, summary: dict, escrow: bool = False) -> None:
    errs = validate(manifest, escrow=escrow)
    if errs:
        raise ValueError("incomplete DAPS manifest: " + "; ".join(errs))
    from trajver import manifest as esj

    esj.finish(d, manifest, summary)
