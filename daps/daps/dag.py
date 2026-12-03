"""Parse a ComfyUI API-format workflow into a DAG (runbook item 3.1).

API format: ``{node_id: {"class_type": str, "inputs": {name: constant | [src_id, slot]}, "_meta": ...}}``.
A two-element list ``[str, int]`` is a link to output ``slot`` of node ``src_id``.

Per node the DAG records its class, constants, model files (for loaders) and its role
(loader, sampler, output). Per edge it records the **tensor kind** (the source output's type) and
whether the edge is a **co-location edge**:

* MODEL, CLIP, VAE (and the other weight types: CONTROL_NET, UPSCALE_MODEL, ...) are model
  objects, not tensors. They are not transferable and force co-location (runbook §1).
* CONDITIONING downstream of a ControlNet apply node carries the ControlNet object itself, so it
  is not transferable either (kind ``CONDITIONING+CONTROL``).
* LATENT, IMAGE, MASK and plain CONDITIONING are transferable hand-offs; small scalars
  (STRING, INT, FLOAT, BOOLEAN) are too.

Samplers are atomic: partitioning is node-level, so a sampler's step loop is never cut.

Loader nodes (only constant inputs, only weight outputs, e.g. ``CheckpointLoaderSimple``) are
*replicable*: a partition that uses a model loads it itself, so a loader does not tie its
consumers together. Co-location groups are therefore formed by co-location edges whose source is
not a replicable loader (e.g. a ControlNet apply node and its sampler).
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

from .nodeschema import NodeSchema, registry

WEIGHT_TYPES = frozenset({
    "MODEL", "CLIP", "VAE", "CONTROL_NET", "UPSCALE_MODEL", "CLIP_VISION", "STYLE_MODEL", "GLIGEN",
    "PHOTOMAKER", "LATENT_UPSCALE_MODEL", "HOOKS", "MODEL_PATCH", "AUDIO_ENCODER", "LORA_MODEL",
})
TENSOR_TYPES = frozenset({"LATENT", "IMAGE", "MASK", "CONDITIONING"})
SCALAR_TYPES = frozenset({"STRING", "INT", "FLOAT", "BOOLEAN"})
CONTROL_KIND = "CONDITIONING+CONTROL"
SAMPLER_CLASSES = frozenset({"KSampler", "KSamplerAdvanced", "KSamplerTrajectory", "SamplerCustom",
                             "SamplerCustomAdvanced"})
CONTROLNET_APPLY = frozenset({"ControlNetApply", "ControlNetApplyAdvanced", "ControlNetApplySD3",
                              "ControlNetInpaintingAliMamaApply"})
# loaders whose output is the content of an input file, not a model: never replicated
FILE_SOURCES = frozenset({"LoadImage", "LoadImageMask", "LoadLatent", "LoadImageOutput"})
# loader input -> ComfyUI models/ folder
MODEL_FOLDERS = {
    "ckpt_name": "checkpoints", "vae_name": "vae", "unet_name": "diffusion_models",
    "clip_name": "text_encoders", "clip_name1": "text_encoders", "clip_name2": "text_encoders",
    "clip_name3": "text_encoders", "clip_name4": "text_encoders", "control_net_name": "controlnet",
    "lora_name": "loras", "style_model_name": "style_models",
}
LOADER_FOLDER_OVERRIDES = {("UpscaleModelLoader", "model_name"): "upscale_models"}


class WorkflowError(ValueError):
    pass


def is_link(v) -> bool:
    return isinstance(v, list) and len(v) == 2 and isinstance(v[0], str) and isinstance(v[1], int) \
        and not isinstance(v[1], bool)


@dataclass
class Node:
    id: str
    class_type: str
    consts: dict                       # input name -> constant, in original order with links removed
    links: dict                        # input name -> (src_id, slot)
    input_order: list                  # every input name in original order
    meta: dict | None
    schema: NodeSchema
    model_files: list = field(default_factory=list)   # [(folder, filename)] for loaders

    @property
    def outputs(self) -> tuple:
        return self.schema.outputs

    @property
    def is_sampler(self) -> bool:
        return self.class_type in SAMPLER_CLASSES

    @property
    def is_output(self) -> bool:
        return self.schema.output_node

    @property
    def is_loader(self) -> bool:
        return not self.links and bool(self.outputs) and all(t in WEIGHT_TYPES for t in self.outputs)

    @property
    def replicable(self) -> bool:
        """A source node a partition may duplicate instead of receiving its output."""
        return self.is_loader and self.class_type not in FILE_SOURCES


@dataclass(frozen=True)
class Edge:
    src: str
    slot: int
    dst: str
    input: str
    kind: str              # type of the source output (CONDITIONING+CONTROL for ControlNet conditioning)
    colocate: bool         # True: not transferable, the endpoints must share a provider

    @property
    def id(self) -> str:
        """Stable edge id used in hand-off digests: '<src>.<slot>-><dst>.<input>'."""
        return f"{self.src}.{self.slot}->{self.dst}.{self.input}"


class DAG:
    def __init__(self, nodes: dict[str, Node], edges: list[Edge], workflow_id: str | None = None):
        self.nodes, self.edges, self.workflow_id = nodes, edges, workflow_id
        self._succ: dict[str, list[Edge]] = {n: [] for n in nodes}
        self._pred: dict[str, list[Edge]] = {n: [] for n in nodes}
        for e in edges:
            self._succ[e.src].append(e)
            self._pred[e.dst].append(e)
        self._order = self._topo()

    # ------------------------------------------------------------------ parsing
    @classmethod
    def from_api(cls, wf: dict, workflow_id: str | None = None, reg: dict | None = None) -> "DAG":
        reg = reg or registry()
        if not isinstance(wf, dict) or not wf:
            raise WorkflowError("a workflow is a non-empty object of nodes")
        nodes: dict[str, Node] = {}
        for nid, raw in wf.items():
            if not isinstance(raw, dict) or "class_type" not in raw:
                raise WorkflowError(f"node {nid}: no class_type")
            ct = raw["class_type"]
            if ct not in reg:
                raise WorkflowError(f"node {nid}: unknown or non-allowlisted class {ct!r}")
            schema = reg[ct]
            inputs = raw.get("inputs", {})
            consts, links = {}, {}
            for k, v in inputs.items():
                if is_link(v):
                    links[k] = (v[0], v[1])
                else:
                    consts[k] = v
            missing = [r for r in schema.required() if r not in inputs]
            if missing and schema.origin != "core-unparsed":
                raise WorkflowError(f"node {nid} ({ct}): missing required inputs {missing}")
            node = Node(str(nid), ct, consts, links, list(inputs), raw.get("_meta"), schema)
            for k, v in consts.items():
                folder = LOADER_FOLDER_OVERRIDES.get((ct, k)) or MODEL_FOLDERS.get(k)
                if folder and isinstance(v, str) and node.is_loader:
                    node.model_files.append((folder, v))
            nodes[node.id] = node
        edges: list[Edge] = []
        for n in nodes.values():
            for k, (src, slot) in n.links.items():
                if src not in nodes:
                    raise WorkflowError(f"node {n.id}.{k}: link to missing node {src}")
                outs = nodes[src].outputs
                if not 0 <= slot < len(outs):
                    raise WorkflowError(f"node {n.id}.{k}: {nodes[src].class_type} has no output {slot}")
                kind = outs[slot]
                want = n.schema.input_type(k)
                if want is not None and kind != want and "*" not in (kind, want) and want != "COMBO":
                    raise WorkflowError(f"node {n.id}.{k}: expects {want}, linked to {kind}")
                edges.append(Edge(src, slot, n.id, k, kind, kind in WEIGHT_TYPES))
        dag = cls(nodes, edges, workflow_id)
        dag._mark_control_conditioning()
        return dag

    @classmethod
    def load(cls, path: str | Path, workflow_id: str | None = None) -> "DAG":
        p = Path(path)
        return cls.from_api(json.loads(p.read_text()), workflow_id or p.stem)

    def _mark_control_conditioning(self) -> None:
        """CONDITIONING that has passed through a ControlNet apply node carries the ControlNet."""
        tainted: set[str] = set()
        for nid in self._order:
            n = self.nodes[nid]
            if n.class_type in CONTROLNET_APPLY or any(
                    e.kind in ("CONDITIONING", CONTROL_KIND) and e.src in tainted for e in self._pred[nid]):
                tainted.add(nid)
        new = []
        for e in self.edges:
            if e.kind == "CONDITIONING" and e.src in tainted:
                e = Edge(e.src, e.slot, e.dst, e.input, CONTROL_KIND, True)
            new.append(e)
        self.edges = new
        self._succ = {n: [] for n in self.nodes}
        self._pred = {n: [] for n in self.nodes}
        for e in self.edges:
            self._succ[e.src].append(e)
            self._pred[e.dst].append(e)

    # ------------------------------------------------------------------ export
    def to_api(self) -> dict:
        """Back to API format, in the original node and input order."""
        out = {}
        for nid, n in self.nodes.items():
            inputs = {}
            for k in n.input_order:
                inputs[k] = [n.links[k][0], n.links[k][1]] if k in n.links else copy.deepcopy(n.consts[k])
            d = {"inputs": inputs, "class_type": n.class_type}
            if n.meta is not None:
                d["_meta"] = copy.deepcopy(n.meta)
            out[nid] = d
        return out

    # ------------------------------------------------------------------ structure
    def _topo(self) -> list[str]:
        indeg = {n: len(self._pred[n]) for n in self.nodes}
        ready = [n for n in self.nodes if indeg[n] == 0]
        order: list[str] = []
        while ready:
            n = ready.pop(0)
            order.append(n)
            for e in self._succ[n]:
                indeg[e.dst] -= 1
                if indeg[e.dst] == 0:
                    ready.append(e.dst)
        if len(order) != len(self.nodes):
            raise WorkflowError("workflow has a cycle")
        return order

    def topo_order(self) -> list[str]:
        return list(self._order)

    def succ(self, nid: str) -> list[Edge]:
        return list(self._succ[nid])

    def pred(self, nid: str) -> list[Edge]:
        return list(self._pred[nid])

    def descendants(self, nid: str) -> set[str]:
        seen, stack = set(), [nid]
        while stack:
            for e in self._succ[stack.pop()]:
                if e.dst not in seen:
                    seen.add(e.dst)
                    stack.append(e.dst)
        return seen

    def outputs(self) -> list[str]:
        return [n for n in self._order if self.nodes[n].is_output]

    def samplers(self) -> list[str]:
        return [n for n in self._order if self.nodes[n].is_sampler]

    def compute_nodes(self) -> list[str]:
        """Nodes that are placed (replicable loaders travel with their consumers)."""
        return [n for n in self._order if not self.nodes[n].replicable]

    def colocation_groups(self) -> list[frozenset[str]]:
        """Units of placement: compute nodes joined by co-location edges from non-replicable sources."""
        parent = {n: n for n in self.compute_nodes()}

        def find(x):
            while parent[x] != x:
                parent[x] = parent[parent[x]]
                x = parent[x]
            return x

        for e in self.edges:
            if e.colocate and not self.nodes[e.src].replicable:
                a, b = find(e.src), find(e.dst)
                if a != b:
                    parent[a] = b
        groups: dict[str, set] = {}
        for n in parent:
            groups.setdefault(find(n), set()).add(n)
        order = {n: i for i, n in enumerate(self._order)}
        return sorted((frozenset(g) for g in groups.values()), key=lambda g: min(order[n] for n in g))

    def loaders_for(self, nid: str) -> set[str]:
        """Replicable loaders a node needs (directly or through co-located predecessors)."""
        out, stack, seen = set(), [nid], {nid}
        while stack:
            for e in self._pred[stack.pop()]:
                if not e.colocate:
                    continue
                if self.nodes[e.src].replicable:
                    out.add(e.src)
                elif e.src not in seen:
                    seen.add(e.src)
                    stack.append(e.src)
        return out

    def model_files_of(self, nid: str) -> list[tuple[str, str]]:
        files = []
        for lid in sorted(self.loaders_for(nid)):
            files += self.nodes[lid].model_files
        return files

    def transfer_edges(self) -> list[Edge]:
        return [e for e in self.edges if not e.colocate]

    def edge_by_id(self, eid: str) -> Edge:
        for e in self.edges:
            if e.id == eid:
                return e
        raise KeyError(eid)

    def check_assignment(self, assign: dict[str, str]) -> list[str]:
        """Problems with a node -> partition assignment: every compute node assigned, and no
        co-location edge cut (replicable loaders are ignored: each partition loads its own)."""
        errs = [f"node {n} not assigned" for n in self.compute_nodes() if n not in assign]
        for e in self.edges:
            if e.colocate and not self.nodes[e.src].replicable and assign.get(e.src) != assign.get(e.dst):
                errs.append(f"co-location edge {e.id} ({e.kind}) is cut")
        return errs
