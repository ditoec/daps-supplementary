"""One interface for every placement policy (runbook 3.5): ``place(dag, providers, state) -> Plan``.

``providers`` is a list or dict of :class:`daps.model.Provider`; ``state`` a :class:`daps.model.State`
(profiles, links, verification parameters, provider ready times and resident models). A policy
never changes ``state``; the caller (coordinator or simulator) applies the plan it chooses.
"""
from __future__ import annotations

from ..model import Provider


class Policy:
    name = "?"

    @staticmethod
    def providers(providers) -> dict[str, Provider]:
        if isinstance(providers, dict):
            return dict(providers)
        return {p.id: p for p in providers}

    def place(self, dag, providers, state):  # pragma: no cover - interface
        raise NotImplementedError

    def __repr__(self) -> str:
        return f"<policy {self.name}>"
