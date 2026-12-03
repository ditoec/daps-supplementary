"""Placement policies behind one interface, ``place(dag, providers, state) -> Plan`` (runbook 3.5).

    from daps.policies import get
    plan = get("D").place(dag, providers, state)
"""
from __future__ import annotations

from .base import Policy
from .daps_policy import ABLATIONS, DapsPolicy
from .heft import HEFT
from .heftm import HEFTM
from .simple import P0Whole, P1LeastLoaded, P2RoundRobin, P5ResidencyGreedy

NAMES = ("P0", "P1", "P2", "P3", "P4", "P5", "D") + tuple(f"D-{a}" for a in ABLATIONS)


def get(name: str) -> Policy:
    """A fresh policy object. Ablations may be written D-res or D−res. ``D-cal`` is not in ``NAMES``: it is the
    post-freeze variant of the H2 extension and needs its measured parameter file."""
    name = name.replace("−", "-")
    table = {"P0": P0Whole, "P1": P1LeastLoaded, "P2": P2RoundRobin, "P3": HEFT, "P4": HEFTM,
             "P5": P5ResidencyGreedy, "D": DapsPolicy}
    if name in table:
        return table[name]()
    if name == "D-cal":   # post-freeze variant (gap H2-ext): measured parameters from dcal_params.json
        from .daps_cal import DapsCalPolicy
        return DapsCalPolicy()
    if name.startswith("D-") and name[2:] in ABLATIONS:
        return DapsPolicy(without=name[2:])
    raise KeyError(f"unknown policy {name!r}; known: {', '.join(NAMES)}")


def place(name: str, dag, providers, state):
    return get(name).place(dag, providers, state)


__all__ = ["NAMES", "Policy", "get", "place"]
