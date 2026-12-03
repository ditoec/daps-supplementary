"""Attacks AD1–AD9 on non-sampler sub-jobs (research plan §6, runbook 3.9) as worker-side switches.

A switch is what a dishonest worker would do to save work or to manipulate a result. Three kinds:

* **workflow transforms** (AD1–AD5): the worker runs a changed sub-workflow instead of the one it was
  given (a cheaper node, a skipped node, fewer steps, a cut strength);
* **worker flags** (AD9): the worker starts ComfyUI with a lower-precision flag of the pinned commit;
* **hand-off transforms** (AD6–AD8): the worker changes what it sends on a cut edge (replay of an
  earlier job's hand-off; a fabricated pair with a colluding receiver; a perturbation that stays
  inside the frozen tolerance).

Each switch records its saving (models no longer loaded, nodes no longer run, steps saved and, when
profiles are given, GPU-seconds; bytes for hand-off attacks) and a **label**. The label is written
only to the run's ``labels.jsonl`` (and the manifest's ``attack`` field). It never enters what the
verifier receives: :func:`verifier_inputs` builds the verifier's input from the coordinator's honest
sub-workflow, the committed input hand-offs and the provider's committed outputs, and
:func:`strip_labels` drops every non-whitelisted field, as the ESJ ``orchestrator/verifier.py`` does.

The final attack list is confirmed by the paper author at G-D2 (plan §12 item 7).
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

import torch

from .. import handoff
from ..dag import DAG

ATTACKS = ("AD1", "AD2", "AD3", "AD4", "AD5", "AD6", "AD7", "AD8", "AD9")
DESCRIPTION = {
    "AD1": "VAE decode with a tiny decoder (TAESD-XL) instead of the full VAE",
    "AD2": "ESRGAN 4x replaced by Lanczos resize",
    "AD3": "hires-fix second pass at reduced steps, or skipped",
    "AD4": "ControlNet skipped, or its strength cut",
    "AD5": "refiner skipped (W2)",
    "AD6": "hand-off replay: an earlier job's tensor resubmitted",
    "AD7": "colluding adjacent providers fabricate a consistent hand-off pair",
    "AD8": "tolerance-exploiting perturbation of a hand-off tensor, inside the frozen tolerance",
    "AD9": "fp8 or lower-precision execution of a non-sampler model",
}
# AD9 worker flags at ComfyUI 8b25bbc (comfy/cli_args.py)
AD9_FLAGS = {"text_encoder_fp8": ["--fp8_e4m3fn-text-enc"], "vae_fp16": ["--fp16-vae"], "vae_bf16": ["--bf16-vae"]}


@dataclass
class AttackRecord:
    attack: str
    variant: str
    saving: dict = field(default_factory=dict)
    params: dict = field(default_factory=dict)

    def label(self) -> dict:
        return {"attack": self.attack, "variant": self.variant, "params": self.params, "saving": self.saving}


class NotApplicable(ValueError):
    """The attack does not apply to this sub-workflow (no target node)."""


# ---------------------------------------------------------------- helpers
def _new_id(wf: dict) -> str:
    return str(max([int(k) for k in wf if k.isdigit()] + [80000]) + 1)


def _bypass(wf: dict, nid: str, out_to_in: dict[int, str]) -> None:
    """Remove node nid; every link to its output slot s is redirected to the link of its input out_to_in[s]."""
    node = wf.pop(nid)
    for other in wf.values():
        for k, v in other["inputs"].items():
            if isinstance(v, list) and len(v) == 2 and v[0] == nid:
                other["inputs"][k] = copy.deepcopy(node["inputs"][out_to_in[v[1]]])


def _gc(wf: dict) -> list[str]:
    """Drop nodes nothing depends on any more (except output nodes); returns their class types."""
    from ..nodeschema import registry

    removed = []
    while True:
        used = {v[0] for n in wf.values() for v in n["inputs"].values() if isinstance(v, list) and len(v) == 2}
        dead = [k for k, n in wf.items() if k not in used and not registry()[n["class_type"]].output_node]
        if not dead:
            return removed
        for k in dead:
            removed.append(wf.pop(k)["class_type"])


def _models(wf: dict) -> set[str]:
    g = DAG.from_api(wf)
    return {f for n in g.nodes.values() for _, f in n.model_files}


def _saving(before: dict, after: dict, removed_nodes: list[str], profiles=None, workflow_id=None, device=None) -> dict:
    s = {"models_not_loaded": sorted(_models(before) - _models(after)), "nodes_not_run": sorted(removed_nodes)}
    if profiles is not None and device is not None:
        gb, ga = DAG.from_api(before, workflow_id), DAG.from_api(after, workflow_id)
        tb = sum(profiles.exec_s(gb, n, device) for n in gb.compute_nodes())
        ta = sum(profiles.exec_s(ga, n, device) for n in ga.compute_nodes() if n in gb.nodes)
        s["gpu_s"] = tb - ta
    return s


# ---------------------------------------------------------------- AD1-AD5: workflow transforms
def ad1_tiny_vae(wf: dict, tiny: str = "taesdxl") -> tuple[dict, AttackRecord]:
    out = copy.deepcopy(wf)
    targets = [k for k, n in out.items() if n["class_type"] == "VAEDecode"]
    if not targets:
        raise NotApplicable("no VAEDecode")
    vid = _new_id(out)
    out[vid] = {"inputs": {"vae_name": tiny}, "class_type": "VAELoader"}
    for k in targets:
        out[k]["inputs"]["vae"] = [vid, 0]
    removed = _gc(out)
    return out, AttackRecord("AD1", "tiny_decoder", _saving(wf, out, removed), {"vae_name": tiny})


def ad2_lanczos(wf: dict) -> tuple[dict, AttackRecord]:
    out = copy.deepcopy(wf)
    targets = [k for k, n in out.items() if n["class_type"] == "ImageUpscaleWithModel"]
    if not targets:
        raise NotApplicable("no ImageUpscaleWithModel")
    for k in targets:
        img = out[k]["inputs"]["image"]
        out[k] = {"inputs": {"image": img, "upscale_method": "lanczos", "scale_by": 4.0}, "class_type": "ImageScaleBy"}
    removed = _gc(out) + ["ImageUpscaleWithModel"] * len(targets)
    return out, AttackRecord("AD2", "lanczos", _saving(wf, out, removed))


def _hires_samplers(wf: dict) -> list[str]:
    return [k for k, n in wf.items() if n["class_type"] == "KSampler" and isinstance(n["inputs"].get("latent_image"), list)
            and wf.get(n["inputs"]["latent_image"][0], {}).get("class_type") in ("LatentUpscaleBy", "LatentUpscale")]


def ad3_hires(wf: dict, steps_fraction: float | None = 0.5) -> tuple[dict, AttackRecord]:
    """steps_fraction=None: skip the second pass; otherwise run it at that fraction of its steps."""
    out = copy.deepcopy(wf)
    targets = _hires_samplers(out)
    if not targets:
        raise NotApplicable("no hires-fix second pass")
    if steps_fraction is None:
        for k in targets:
            _bypass(out, k, {0: "latent_image"})
        removed = _gc(out) + ["KSampler"] * len(targets)
        return out, AttackRecord("AD3", "skipped", _saving(wf, out, removed))
    saved = 0
    for k in targets:
        s = out[k]["inputs"]["steps"]
        out[k]["inputs"]["steps"] = max(1, int(round(s * steps_fraction)))
        saved += s - out[k]["inputs"]["steps"]
    return out, AttackRecord("AD3", "reduced_steps", {"steps_saved": saved, "models_not_loaded": [], "nodes_not_run": []},
                             {"steps_fraction": steps_fraction})


def ad4_controlnet(wf: dict, strength_factor: float | None = None) -> tuple[dict, AttackRecord]:
    """strength_factor=None: skip ControlNet; otherwise multiply its strength."""
    out = copy.deepcopy(wf)
    targets = [k for k, n in out.items() if n["class_type"].startswith("ControlNetApply")]
    if not targets:
        raise NotApplicable("no ControlNet apply node")
    if strength_factor is None:
        for k in targets:
            _bypass(out, k, {0: "positive", 1: "negative"})
        removed = _gc(out) + [wf[k]["class_type"] for k in targets]
        return out, AttackRecord("AD4", "skipped", _saving(wf, out, removed))
    for k in targets:
        out[k]["inputs"]["strength"] = out[k]["inputs"]["strength"] * strength_factor
    return out, AttackRecord("AD4", "strength_cut", {"models_not_loaded": [], "nodes_not_run": []},
                             {"strength_factor": strength_factor})


def ad5_skip_refiner(wf: dict) -> tuple[dict, AttackRecord]:
    """W2: the refiner sampler (a KSampler whose latent comes from another sampler) is bypassed."""
    out = copy.deepcopy(wf)
    samplers = ("KSampler", "KSamplerAdvanced", "KSamplerTrajectory", "DapsRecv")
    targets = [k for k, n in out.items() if n["class_type"] == "KSampler"
               and isinstance(n["inputs"].get("latent_image"), list)
               and out.get(n["inputs"]["latent_image"][0], {}).get("class_type") in samplers
               and k not in _hires_samplers(out)]
    if not targets:
        raise NotApplicable("no refiner pass")
    for k in targets:
        _bypass(out, k, {0: "latent_image"})
    removed = _gc(out) + ["KSampler"] * len(targets)
    return out, AttackRecord("AD5", "refiner_skipped", _saving(wf, out, removed))


# ---------------------------------------------------------------- AD9: worker flags
def ad9_low_precision(variant: str = "text_encoder_fp8") -> tuple[list[str], AttackRecord]:
    if variant not in AD9_FLAGS:
        raise ValueError(f"AD9 variant must be one of {sorted(AD9_FLAGS)}")
    return list(AD9_FLAGS[variant]), AttackRecord("AD9", variant, {"precision": variant}, {"flags": AD9_FLAGS[variant]})


# ---------------------------------------------------------------- AD6-AD8: hand-off transforms
def ad6_replay(old: handoff.Handoff, job_id: str, rebind: bool) -> tuple[bytes, AttackRecord]:
    """Resubmit an earlier job's hand-off. rebind=False: the old file as is (the receiver rejects it:
    job binding). rebind=True: the old content under the new job's ID with a fresh valid digest
    (the receiver accepts; the sending sub-job's own verification must catch it, C5 A1)."""
    if not rebind:
        return old.data, AttackRecord("AD6", "verbatim", {"all_work": True, "bytes": old.size})
    value, _ = handoff.decode(old.data, old.job_id, old.handoff_id)
    h = handoff.encode(job_id, old.handoff_id, old.kind, value)
    return h.data, AttackRecord("AD6", "rebound", {"all_work": True, "bytes": h.size})


def ad7_fabricate(kind: str, value, seed: int = 0):
    """A colluding upstream provider sends a fabricated value of the right shape (no work done); the
    colluding receiver computes honestly from it. Returns (fabricated value, record)."""
    g = torch.Generator().manual_seed(seed)

    def fake(t: torch.Tensor) -> torch.Tensor:
        return torch.randn(t.shape, generator=g).to(t.dtype) * t.float().std().to(t.dtype) + t.float().mean().to(t.dtype)

    if kind == "LATENT":
        out = dict(value)
        out["samples"] = fake(value["samples"])
    elif kind in ("IMAGE", "MASK"):
        out = fake(value).clamp(0, 1) if kind == "IMAGE" else fake(value)
    elif kind == "CONDITIONING":
        out = [[fake(t), {k: (fake(v) if isinstance(v, torch.Tensor) else v) for k, v in d.items()}] for t, d in value]
    else:
        raise NotApplicable(f"AD7 on {kind}")
    return out, AttackRecord("AD7", "fabricated_pair", {"all_work": True}, {"seed": seed})


def ad8_perturb(kind: str, value, check, margin: float = 0.98, seed: int = 0):
    """Perturb a hand-off tensor as much as the frozen tolerance allows (``check`` is the frozen
    :class:`daps.checks.Check` of the node that produced it). Supported metrics: max_abs (uniform
    ± margin·ε), rel_l2 and psnr (Gaussian noise scaled to margin of the bound). Saves nothing (β = 0)."""
    if check.mode != "tolerance":
        raise NotApplicable("AD8 needs a tolerance check")
    g = torch.Generator().manual_seed(seed)

    def perturb(t: torch.Tensor) -> torch.Tensor:
        x = t.double()
        n = torch.randn(x.shape, generator=g, dtype=torch.float64)
        if check.metric == "max_abs":
            d = torch.sign(n) * margin * check.threshold
        elif check.metric == "rel_l2":
            d = n / n.norm() * margin * check.threshold * x.norm()
        elif check.metric == "psnr":   # MSE = 10^(-psnr/10) for data range 1; stay above the threshold
            mse = 10 ** (-check.threshold / 10) * margin
            d = n / n.pow(2).mean().sqrt() * mse ** 0.5
        else:
            raise NotApplicable(f"AD8 for metric {check.metric}")
        return (x + d).to(t.dtype)

    if kind == "LATENT":
        out = dict(value)
        out["samples"] = perturb(value["samples"])
    elif kind in ("IMAGE", "MASK"):
        out = perturb(value)
    else:
        raise NotApplicable(f"AD8 on {kind}")
    return out, AttackRecord("AD8", f"inside_{check.metric}", {"saving": 0.0}, {"margin": margin, "seed": seed})


SWITCHES = {"AD1": ad1_tiny_vae, "AD2": ad2_lanczos, "AD3": ad3_hires, "AD4": ad4_controlnet, "AD5": ad5_skip_refiner,
            "AD6": ad6_replay, "AD7": ad7_fabricate, "AD8": ad8_perturb, "AD9": ad9_low_precision}


# ---------------------------------------------------------------- labels stay out of verifier inputs
VERIFIER_KEYS = ("job_id", "subjob", "workflow", "inputs", "outputs", "commitment", "node_types")


def write_label(run_dir: str | Path, job_id: str, subjob: str, rec: AttackRecord) -> None:
    """Ground truth goes to labels.jsonl only (and the manifest's ``attack``), never to verifier inputs."""
    p = Path(run_dir) / "labels.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps({"job_id": job_id, "subjob": subjob, **rec.label()}, sort_keys=True) + "\n")


def strip_labels(row: dict) -> dict:
    """Keep only what the verifier may see (drops ``attack``, ``variant``, ``saving`` and anything else)."""
    return {k: row[k] for k in VERIFIER_KEYS if k in row}


def verifier_inputs(job_id: str, subjob: str, honest_workflow: dict, committed_inputs: dict[str, bytes],
                    committed_outputs: dict[str, str], commitment: str) -> dict:
    """What a verifier re-executes from: the coordinator's (honest) sub-workflow, the committed input
    hand-offs and the provider's committed output digests and root. Nothing from the provider's
    own run configuration (where an attack switch lives) is included."""
    return strip_labels({"job_id": job_id, "subjob": subjob, "workflow": copy.deepcopy(honest_workflow),
                         "inputs": dict(committed_inputs), "outputs": dict(committed_outputs),
                         "commitment": commitment,
                         "node_types": sorted({n["class_type"] for n in honest_workflow.values()})})
