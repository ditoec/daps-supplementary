"""Inputs of placement: providers, profiles, links, verification parameters, and system state.

Every number here comes from a file written by a measurement or by the paper author:
``profiles`` from ``profile.py`` runs (3.3), ``links`` from ``tools/linkprobe.py`` (2.3) or a shaper
profile, ``verification`` from ``experiments/configs/verification.json`` (filled by Anjas from ESJ
outputs). Nothing is assumed in code; unit tests build synthetic instances.
"""
from __future__ import annotations

import copy
import json
from collections import OrderedDict
from dataclasses import dataclass, field
from pathlib import Path

from .dag import DAG


def _val(x):
    """Config entries may be bare values or {"value": ..., "source": ...}."""
    return x["value"] if isinstance(x, dict) and "value" in x else x


# ---------------------------------------------------------------- providers
@dataclass
class Provider:
    id: str
    owner: str
    device: str                    # device type, e.g. "spark", "rtx4090" (profile key)
    mem_cap_gb: float
    link: str | None = None        # shaper profile of its access link (if no measured pair)
    price_per_s: float | None = None   # payment rate (money / GPU-s); None = config default
    max_bond: float = float("inf")     # largest bond it can post
    departure_rate: float = 0.0        # λ (1/s) while idle-available, from its availability history
    can_verify: bool = True
    can_provide: bool = True           # False: a verifier-only node, never given sub-jobs
    available: bool = True

    @property
    def placeable(self) -> bool:
        return self.available and self.can_provide


# ---------------------------------------------------------------- profiles
class ProfileMissing(KeyError):
    pass


@dataclass
class Profiles:
    """Per-node execution time and working memory per device, model sizes and load times, output
    sizes. Keys: ``"<workflow>/<node>"`` first, then the node's class type."""
    nodes: dict = field(default_factory=dict)      # key -> device -> {"exec_s", "act_gb"}
    models: dict = field(default_factory=dict)     # filename -> {"size_gb", "load_s": {device: s}}
    outputs: dict = field(default_factory=dict)    # "<workflow>/<node>.<slot>" -> bytes

    @classmethod
    def load(cls, path: str | Path) -> "Profiles":
        d = json.loads(Path(path).read_text())
        return cls(d.get("nodes", {}), d.get("models", {}), d.get("outputs", {}))

    def _node(self, dag: DAG, nid: str, device: str) -> dict:
        for key in (f"{dag.workflow_id}/{nid}", dag.nodes[nid].class_type):
            if key in self.nodes and device in self.nodes[key]:
                return self.nodes[key][device]
        raise ProfileMissing(f"no profile for node {nid} ({dag.nodes[nid].class_type}) on {device}")

    def exec_s(self, dag: DAG, nid: str, device: str) -> float:
        return float(self._node(dag, nid, device)["exec_s"])

    def act_gb(self, dag: DAG, nid: str, device: str) -> float:
        return float(self._node(dag, nid, device).get("act_gb", 0.0))

    def model_gb(self, filename: str) -> float:
        if filename not in self.models:
            raise ProfileMissing(f"no size for model {filename}")
        return float(self.models[filename]["size_gb"])

    def load_s(self, filename: str, device: str) -> float:
        m = self.models.get(filename)
        if m is None or device not in m.get("load_s", {}):
            raise ProfileMissing(f"no load time for {filename} on {device}")
        return float(m["load_s"][device])

    def out_bytes(self, dag: DAG, nid: str, slot: int, nominal: dict | None = None) -> int:
        k = f"{dag.workflow_id}/{nid}.{slot}"
        if k in self.outputs:
            return int(self.outputs[k])
        if nominal is not None and nominal.get((nid, slot)) is not None:
            return int(nominal[(nid, slot)])
        raise ProfileMissing(f"no output size for {k}")


# ---------------------------------------------------------------- links
# Access-link profiles (tools/shaper.py): Mbit/s up, Mbit/s down, added RTT ms
LINK_PROFILES = {"local": (None, None, 0.0), "10g": (10_000, 10_000, 0.0), "1g": (1_000, 1_000, 0.0),
                 "home100m40ms": (100, 100, 40.0), "home20u100d60ms": (20, 100, 60.0)}


@dataclass
class Links:
    """Transfer time between providers: measured pairs first (links_measured.json, medians), then
    each provider's access-link profile (rate = min(up of sender, down of receiver),
    one-way latency = half the larger RTT)."""
    pairs: dict = field(default_factory=dict)       # "a|b" -> {"mbps": float, "rtt_ms": float}
    access: dict = field(default_factory=dict)      # provider id -> profile name
    mean_override: tuple | None = None              # (mbps, rtt_ms): D-link and HEFTM's single beta

    @classmethod
    def from_measured(cls, path: str | Path, size_key: str = "50MB", access: dict | None = None) -> "Links":
        d = json.loads(Path(path).read_text())
        pairs = {}
        for k, v in d["pairs"].items():
            a, b = k.split("|")
            g = v["goodput"][size_key]
            pairs[f"{a}|{b}"] = {"mbps": g["up_mbps"]["median"], "rtt_ms": v["rtt_ms"]["median"]}
            pairs[f"{b}|{a}"] = {"mbps": g["down_mbps"]["median"], "rtt_ms": v["rtt_ms"]["median"]}
        return cls(pairs, access or {})

    def rate_rtt(self, a: str, b: str) -> tuple[float | None, float]:
        if self.mean_override is not None:
            return self.mean_override
        if f"{a}|{b}" in self.pairs:
            p = self.pairs[f"{a}|{b}"]
            return p["mbps"], p["rtt_ms"]
        ua, _, ra = LINK_PROFILES[self.access.get(a, "local")]
        _, db, rb = LINK_PROFILES[self.access.get(b, "local")]
        rates = [r for r in (ua, db) if r is not None]
        return (min(rates) if rates else None), max(ra, rb)

    def transfer_s(self, a: str, b: str, nbytes: int) -> float:
        if a == b:
            return 0.0
        mbps, rtt = self.rate_rtt(a, b)
        t = rtt / 2000.0
        if mbps:
            t += nbytes * 8 / (mbps * 1e6)
        return t

    def mean(self, providers: list[str]) -> tuple[float | None, float]:
        rates, rtts = [], []
        for a in providers:
            for b in providers:
                if a != b:
                    r, t = self.rate_rtt(a, b)
                    if r:
                        rates.append(r)
                    rtts.append(t)
        return (sum(rates) / len(rates) if rates else None), (sum(rtts) / len(rtts) if rtts else 0.0)


# ---------------------------------------------------------------- verification and money
@dataclass
class VerificationConfig:
    """Parameters given by the paper author (verification.json; runbook §1: given, not derived).
    Money values are in one currency unit; times in seconds."""
    calibrated_pairs: set = field(default_factory=set)   # {(provider_device, verifier_device)}
    p: float | dict = 0.0                  # sampling rate: one value, or {"sampler": .., "<class>": ..}
    k: int = 3                             # ESJ: checked steps of a sampler sub-job
    c0: float = 0.0                        # ESJ: fixed check overhead in step units
    T: int = 30                            # sampler steps
    rho: float = 1.0                       # verifier / provider speed ratio (re-execution)
    v0: float = 0.0                        # fixed verification overhead (money)
    settlement_fee: float = 0.0            # f: per sub-job (create, commit, draw, close)
    value_of_time: float = 1.0             # w: money per second of makespan (D8)
    price_per_s: float = 1.0               # default payment rate (money per GPU-second)
    base_bond: float = 0.0                 # minimum bond of every sub-job
    replace_delay_s: float = 0.0           # δ in D11

    @classmethod
    def load(cls, path: str | Path) -> "VerificationConfig":
        d = json.loads(Path(path).read_text())
        kw = {k: _val(v) for k, v in d.items() if k in cls.__dataclass_fields__ and k != "calibrated_pairs"}
        pairs = {tuple(p) for p in _val(d.get("calibrated_pairs", []))}
        return cls(calibrated_pairs=pairs, **kw)

    def rate(self, has_sampler: bool, classes: set[str]) -> float:
        if isinstance(self.p, dict):
            vals = [self.p[c] for c in classes if c in self.p]
            if has_sampler and "sampler" in self.p:
                vals.append(self.p["sampler"])
            return max(vals) if vals else float(self.p.get("default", 0.0))
        return float(self.p)

    def verify_cost(self, cost: float, has_sampler: bool) -> float:
        """v_j (C5 spec §2): sampler (k + c0) c / T; otherwise ρ c + v0."""
        if has_sampler:
            return (self.k + self.c0) * cost / self.T
        return self.rho * cost + self.v0


# ---------------------------------------------------------------- state
@dataclass
class State:
    profiles: Profiles
    links: Links
    verification: VerificationConfig
    now: float = 0.0
    busy_until: dict = field(default_factory=dict)       # provider -> time it is free
    resident: dict = field(default_factory=dict)         # provider -> OrderedDict(filename -> gb), LRU first

    def free_at(self, pid: str) -> float:
        return max(self.now, self.busy_until.get(pid, 0.0))

    def resident_of(self, pid: str) -> OrderedDict:
        return self.resident.setdefault(pid, OrderedDict())

    def copy(self) -> "State":
        s = copy.copy(self)
        s.busy_until = dict(self.busy_until)
        s.resident = {k: OrderedDict(v) for k, v in self.resident.items()}
        return s
