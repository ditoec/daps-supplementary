"""Rewrite a partitioned workflow into sub-workflows (runbook items 3.1 and 3.6).

Given a DAG and an assignment of its compute nodes to partitions, each partition becomes one
ComfyUI API workflow (one sub-job):

* its compute nodes, in the original order and with their original inputs;
* the replicable loaders its nodes need (each partition loads its own models);
* for every cut edge, a ``DapsSend`` in the source partition (one per source output and
  destination partition) and a ``DapsRecv`` in the destination partition, whose output replaces
  the link. Both carry the job ID and the hand-off ID, which go into the job-bound digest;
* optionally a ``DapsMemCap`` node, so that a worker without a memory cap fails the sub-job
  (runbook 3.2: never run a worker without it).

With a single partition and no memory-cap node the sub-workflow is the original workflow,
unchanged (the runbook 3.1 round-trip acceptance; the image check needs a GPU).

Workers refuse sub-workflows with a node outside the allowlist (:func:`check_allowlist`).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field

from .dag import DAG, Edge
from .nodeschema import allowlist

SEND, RECV, MEMCAP = "DapsSend", "DapsRecv", "DapsMemCap"
ID_BASE = 90000


class RewriteError(ValueError):
    pass


class NotAllowlisted(RewriteError):
    pass


def handoff_id(src: str, slot: int, dst_partition: str) -> str:
    """ID of one hand-off: one source output sent to one destination partition."""
    return f"{src}.{slot}=>{dst_partition}"


@dataclass
class SubJob:
    partition: str
    workflow: dict
    nodes: list[str]                         # original compute nodes in this sub-job
    sends: dict[str, str] = field(default_factory=dict)   # handoff id -> DapsSend node id
    recvs: dict[str, str] = field(default_factory=dict)   # handoff id -> DapsRecv node id
    upstream: set[str] = field(default_factory=set)       # partitions it receives from
    downstream: set[str] = field(default_factory=set)     # partitions it sends to


def split(dag: DAG, assign: dict[str, str], job_id: str, endpoints: dict[str, str] | None = None,
          memcap_gb: dict[str, float] | None = None) -> dict[str, SubJob]:
    """Sub-workflows for ``assign`` (compute node -> partition). ``endpoints`` maps a destination
    partition to its hand-off endpoint (``host:port`` given at dispatch; "" = local store)."""
    errs = dag.check_assignment(assign)
    if errs:
        raise RewriteError("; ".join(errs))
    endpoints = endpoints or {}
    original = dag.to_api()
    parts = sorted(set(assign[n] for n in dag.compute_nodes()), key=lambda p: min(
        dag.topo_order().index(n) for n in dag.compute_nodes() if assign[n] == p))
    members: dict[str, set[str]] = {p: set() for p in parts}
    for n in dag.compute_nodes():
        members[assign[n]].add(n)
    for p in parts:   # replicable loaders each partition needs
        for n in list(members[p]):
            members[p] |= dag.loaders_for(n)

    cuts: list[Edge] = [e for e in dag.edges if not dag.nodes[e.src].replicable and assign[e.src] != assign[e.dst]]
    for e in cuts:
        if e.colocate:
            raise RewriteError(f"cannot cut {e.kind} edge {e.id}")

    subs = {p: SubJob(p, {nid: copy.deepcopy(original[nid]) for nid in original if nid in members[p]},
                      [n for n in dag.topo_order() if n in members[p] and not dag.nodes[n].replicable])
            for p in parts}
    next_id = [ID_BASE]

    def new_id() -> str:
        next_id[0] += 1
        return str(next_id[0])

    for e in cuts:
        sp, dp = assign[e.src], assign[e.dst]
        hid = handoff_id(e.src, e.slot, dp)
        s, d = subs[sp], subs[dp]
        if hid not in s.sends:
            sid = new_id()
            s.workflow[sid] = {"inputs": {"value": [e.src, e.slot], "job_id": job_id, "handoff_id": hid,
                                          "kind": e.kind, "endpoint": endpoints.get(dp, "")},
                               "class_type": SEND, "_meta": {"title": f"send {hid}"}}
            s.sends[hid] = sid
            s.downstream.add(dp)
        if hid not in d.recvs:
            rid = new_id()
            d.workflow[rid] = {"inputs": {"job_id": job_id, "handoff_id": hid, "kind": e.kind},
                               "class_type": RECV, "_meta": {"title": f"receive {hid}"}}
            d.recvs[hid] = rid
            d.upstream.add(sp)
        d.workflow[e.dst]["inputs"][e.input] = [d.recvs[hid], 0]

    for p, sj in subs.items():
        if memcap_gb is not None and p in memcap_gb:
            sj.workflow[new_id()] = {"inputs": {"cap_gb": float(memcap_gb[p])}, "class_type": MEMCAP,
                                     "_meta": {"title": "memory cap check"}}
        if not any(dag.nodes[n].is_output for n in sj.nodes) and not sj.sends:
            raise RewriteError(f"partition {p} has no output and sends nothing")
    return subs


def check_allowlist(workflow: dict, allowed: frozenset[str] | None = None) -> None:
    """Refuse a (sub-)workflow with any node outside the pinned allowlist (runbook §1)."""
    allowed = allowed if allowed is not None else allowlist()
    bad = sorted({n.get("class_type") for n in workflow.values()} - allowed, key=str)
    if bad:
        raise NotAllowlisted(f"nodes outside the allowlist: {bad}")
