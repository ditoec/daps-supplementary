"""The five DAPS workloads (research plan §6) and how a job fills them in.

The JSON files in ``daps/workflows/`` are ComfyUI API workflows at the pinned commit, with the
text ``PROMPT`` where a prompt goes and seed 0. :func:`instantiate` fills in one job:

* every text input whose value is ``PROMPT``: the job's prompt (W3 takes four prompts, one per
  branch in branch order; a single prompt is used for all four);
* every sampler ``seed``: the job's seed (W3 branch k gets ``seed + k - 1``, so the four branches
  differ);
* every ``KSamplerTrajectory.job_id``: ``<job_id>-n<node>``, so each sampler's trajectory has its
  own folder.

Prompts come from the ESJ PartiPrompts splits (``artifact/experiments/configs/prompts_*.txt``),
copied by hash; the test split is not read before G-D2 (runbook §0 rule 7).
"""
from __future__ import annotations

import copy
import json

from . import paths
from .dag import DAG

WORKFLOW_IDS = ("W1", "W2", "W3", "W4", "W5")
PROMPT = "PROMPT"
TEXT_INPUTS = ("text", "text_g", "text_l", "clip_l", "t5xxl")
SEED_INPUTS = ("seed", "noise_seed")


def path(wid: str):
    if wid not in WORKFLOW_IDS:
        raise KeyError(wid)
    return paths.WORKFLOWS / f"{wid}.json"


def template(wid: str) -> dict:
    return json.loads(path(wid).read_text())


def load(wid: str) -> DAG:
    return DAG.from_api(template(wid), wid)


def _branch(node_id: str, wid: str) -> int:
    """W3 node ids are '<branch><role>' for branch nodes 11..44; 0 for shared nodes."""
    if wid == "W3" and len(node_id) == 2 and node_id[0] in "1234" and node_id[1] in "1234":
        return int(node_id[0]) - 1
    return 0


def instantiate(wid: str, prompts: str | list[str], seed: int, job_id: str) -> dict:
    wf = copy.deepcopy(template(wid))
    plist = [prompts] if isinstance(prompts, str) else list(prompts)
    for nid, node in wf.items():
        b = _branch(nid, wid)
        ins = node["inputs"]
        for k in TEXT_INPUTS:
            if ins.get(k) == PROMPT:
                ins[k] = plist[b] if b < len(plist) else plist[0]
        for k in SEED_INPUTS:
            if k in ins and not isinstance(ins[k], list):
                ins[k] = seed + b
        if node["class_type"] == "KSamplerTrajectory":
            ins["job_id"] = f"{job_id}-n{nid}"
    return wf
