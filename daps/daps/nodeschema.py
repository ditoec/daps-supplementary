"""Node registry of a DAPS worker: what each node class takes and returns, and the allowlist.

A worker runs stock ComfyUI at the pinned commit plus exactly two custom-node packages
(runbook §1): the ESJ ``KSamplerTrajectory`` and ``comfyui_daps``. The registry is

* core ComfyUI at ``8b25bbc``: ``data/comfyui_nodes_8b25bbc.json``, written from the source by
  ``tools/extract_comfy_nodes.py`` (``comfy_api_nodes``, the paid external-API nodes, excluded);
* ``KSamplerTrajectory``: read from ``artifact/code/comfyui_trajectory/__init__.py`` (static);
* the DAPS nodes: read from ``comfyui_daps/nodes.py`` (static).

The allowlist is the set of these class names (runbook §1, "Workers run only allowlisted nodes").
"""
from __future__ import annotations

import functools
import json
from dataclasses import dataclass
from pathlib import Path

from . import paths
from .comfy_schema import custom_node_schemas

PINNED_COMFYUI = "8b25bbc371b73e876996cf14c917d075d78de2ee"
CORE_FILE = paths.DATA / "comfyui_nodes_8b25bbc.json"
TRAJECTORY_NODE_FILE = paths.ARTIFACT / "code" / "comfyui_trajectory" / "__init__.py"
DAPS_NODE_FILE = paths.DAPS_ROOT / "comfyui_daps" / "nodes.py"


@dataclass(frozen=True)
class NodeSchema:
    class_type: str
    inputs: dict          # name -> {"type": str, "optional": bool}
    outputs: tuple        # output types, by slot
    output_node: bool
    origin: str           # "core" | "trajver" | "daps"

    def input_type(self, name: str) -> str | None:
        i = self.inputs.get(name)
        return None if i is None else i["type"]

    def required(self) -> list[str]:
        return [k for k, v in self.inputs.items() if not v["optional"]]


@functools.lru_cache(maxsize=1)
def registry() -> dict[str, NodeSchema]:
    core = json.loads(CORE_FILE.read_text())
    if core["comfyui_commit"] != PINNED_COMFYUI:
        raise RuntimeError(f"{CORE_FILE} is for ComfyUI {core['comfyui_commit']}, not the pinned {PINNED_COMFYUI}")
    reg: dict[str, NodeSchema] = {}
    for name, s in core["nodes"].items():
        reg[name] = NodeSchema(name, s["inputs"] or {}, tuple(s["outputs"] or ()), bool(s.get("output_node")),
                               "core" if s["inputs"] is not None else "core-unparsed")
    for origin, f in (("trajver", TRAJECTORY_NODE_FILE), ("daps", DAPS_NODE_FILE)):
        if not f.exists():
            continue
        for name, s in custom_node_schemas(f).items():
            if name in reg:
                raise RuntimeError(f"custom node {name} shadows a core node")
            reg[name] = NodeSchema(name, s["inputs"], tuple(s["outputs"]), bool(s.get("output_node")), origin)
    return reg


def allowlist() -> frozenset[str]:
    return frozenset(registry())


def core_nodes() -> frozenset[str]:
    return frozenset(k for k, v in registry().items() if v.origin.startswith("core"))
