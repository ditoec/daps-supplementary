"""Economics (runbook 3.12; C5 spec §9): calculated from run outputs and a dated price file.

* Energy per image: the power log of a run (``nvidia-smi`` samples, every ``power_sampling_ms``)
  integrated over each job (trapezoid rule), in joules and kWh.
* Requester cost per image: Σ_j P_j + K f + Σ_j p_j* × verifier fee_j (spec §9).
* Provider earnings per idle hour: (P_j − E_j × electricity price) / d_j.
* Comparison: requester cost per image against a cloud GPU rental price × measured single-GPU time.

Prices come only from ``experiments/configs/prices.json`` (supplied by Anjas: each price with a
source URL and a date). This module refuses a price without value, source or date. Results are
recomputed from run IDs (``runs/<id>/summary.json`` and the power log); nothing is typed by hand.
"""
from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

from . import paths, theory

SCHEMA = "daps.prices/v1"
KINDS = ("electricity_per_kwh", "cloud_gpu_per_hour", "sol_in_currency", "settlement_fee")


class PriceError(ValueError):
    pass


@dataclass(frozen=True)
class Price:
    id: str
    kind: str
    value: float
    currency: str
    source_url: str
    date: str
    note: str = ""


def load_prices(path: str | Path | None = None) -> dict[str, Price]:
    path = Path(path) if path else paths.CONFIGS / "prices.json"
    d = json.loads(path.read_text())
    if d.get("schema") != SCHEMA:
        raise PriceError(f"{path}: schema must be {SCHEMA}")
    out = {}
    for p in d.get("prices", []):
        missing = [k for k in ("id", "kind", "value", "currency", "source_url", "date") if p.get(k) in (None, "")]
        if missing:
            raise PriceError(f"price {p.get('id')!r}: missing {missing} (every price needs a value, source and date)")
        if p["kind"] not in KINDS:
            raise PriceError(f"price {p['id']}: kind must be one of {KINDS}")
        out[p["id"]] = Price(p["id"], p["kind"], float(p["value"]), p["currency"], p["source_url"], p["date"],
                             p.get("note", ""))
    return out


# ---------------------------------------------------------------- energy
def read_power_log(path: str | Path) -> list[tuple[float, float]]:
    """CSV with columns t_s (seconds) and power_w (watts), one row per sample."""
    with open(path) as f:
        return [(float(r["t_s"]), float(r["power_w"])) for r in csv.DictReader(f)]


def energy_j(samples: list[tuple[float, float]], t0: float, t1: float) -> float:
    """∫ P dt over [t0, t1] by the trapezoid rule, with linear interpolation at the ends."""
    pts = sorted(samples)
    if len(pts) < 2 or t1 <= t0:
        return 0.0

    def at(t):
        for (ta, pa), (tb, pb) in zip(pts, pts[1:]):
            if ta <= t <= tb:
                return pa + (pb - pa) * (t - ta) / (tb - ta) if tb > ta else pa
        return pts[0][1] if t < pts[0][0] else pts[-1][1]

    xs = [t0] + [t for t, _ in pts if t0 < t < t1] + [t1]
    return sum((xb - xa) * (at(xa) + at(xb)) / 2 for xa, xb in zip(xs, xs[1:]))


def kwh(joules: float) -> float:
    return joules / 3.6e6


# ---------------------------------------------------------------- per run
def run_economics(run_dir: str | Path, prices: dict[str, Price], electricity: str, cloud: str | None = None) -> dict:
    """Economics of one run from its own files: ``summary.json`` (per-job ``start_s``, ``end_s`` and,
    per sub-job, ``payment``, ``p``, ``verifier_fee``, ``settlement_fee``) and ``power.csv``."""
    run_dir = Path(run_dir)
    summ = json.loads((run_dir / "summary.json").read_text())
    power = read_power_log(run_dir / "power.csv")
    el = prices[electricity]
    if el.kind != "electricity_per_kwh":
        raise PriceError(f"{electricity} is not an electricity price")
    jobs = []
    for j in summ["jobs"]:
        e = energy_j(power, j["start_s"], j["end_s"])
        subs = j.get("subjobs", [])
        cost = theory.requester_cost_per_image([s["payment"] for s in subs], j.get("settlement_fee", 0.0),
                                               [s["p"] for s in subs], [s["verifier_fee"] for s in subs]) if subs else None
        earn = [theory.provider_earnings_per_idle_hour(s["payment"], kwh(energy_j(power, s["start_s"], s["end_s"])),
                                                       el.value, s["end_s"] - s["start_s"])
                for s in subs if s.get("end_s", 0) > s.get("start_s", 0)]
        row = {"job_id": j["job_id"], "energy_j": e, "energy_kwh": kwh(e), "requester_cost": cost,
               "provider_earnings_per_idle_hour": earn}
        if cloud is not None and "single_gpu_s" in j:
            cp = prices[cloud]
            row["cloud_cost"] = cp.value * j["single_gpu_s"] / 3600.0
        jobs.append(row)
    return {"run_id": summ.get("run_id", run_dir.name), "jobs": jobs,
            "prices": {k: v.__dict__ for k, v in prices.items() if k in (electricity, cloud)}}


def economics_for_runs(run_ids: list[str], prices_path: str | Path | None, electricity: str,
                       cloud: str | None = None, runs: Path | None = None) -> dict:
    runs = runs or paths.RUNS
    prices = load_prices(prices_path)
    return {"run_ids": list(run_ids), "runs": [run_economics(runs / r, prices, electricity, cloud) for r in run_ids]}
