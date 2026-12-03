"""One entry per node type: which output tensors a check compares (runbook 3.7, "one module per
node type"; each node type is a small adapter, kept in one file so they share the registry).

Every adapter maps the node's ComfyUI output to a list of tensors. The thresholds are not here:
they come from the frozen file (:mod:`daps.checks.freeze`). Samplers are not checked here: the ESJ
trajectory check (``trajver``) applies unchanged to sampler sub-jobs.
"""
from __future__ import annotations

from typing import Callable

import torch

from .base import Check, CheckResult


def _image(v) -> list[torch.Tensor]:
    return [v]


def _latent(v) -> list[torch.Tensor]:
    return [v["samples"]]


def _conditioning(v) -> list[torch.Tensor]:
    out = []
    for t, d in v:
        out.append(t)
        if isinstance(d.get("pooled_output"), torch.Tensor):
            out.append(d["pooled_output"])
    return out


# node class -> (output adapter, kind of output); the honest-variation study (§6.3) covers these
NODE_TYPES: dict[str, tuple[Callable, str]] = {
    "CLIPTextEncode": (_conditioning, "embedding"),
    "CLIPTextEncodeSDXL": (_conditioning, "embedding"),
    "CLIPTextEncodeSDXLRefiner": (_conditioning, "embedding"),
    "CLIPTextEncodeFlux": (_conditioning, "embedding"),
    "VAEDecode": (_image, "image"),
    "VAEEncode": (_latent, "latent"),
    "Canny": (_image, "image"),
    "ControlNetApplyAdvanced": (_conditioning, "embedding"),
    "LatentUpscaleBy": (_latent, "latent"),
    "LatentUpscale": (_latent, "latent"),
    "ImageUpscaleWithModel": (_image, "image"),
    "ImageCompositeMasked": (_image, "image"),
    "ImageScale": (_image, "image"),
    "ImageScaleBy": (_image, "image"),
}
SAMPLERS = ("KSampler", "KSamplerAdvanced", "KSamplerTrajectory")


class NoCheck(KeyError):
    pass


def checks_from_freeze(frozen: dict) -> dict[str, Check]:
    return {node: Check(c["mode"], c.get("metric"), c.get("threshold")) for node, c in frozen["checks"].items()}


def check_node(class_type: str, checks: dict[str, Check], provider_out, verifier_out) -> CheckResult:
    """Compare a provider's node output with the verifier's re-execution of the same node from the
    same committed inputs (C5 A1)."""
    if class_type in SAMPLERS:
        raise NoCheck(f"{class_type}: sampler sub-jobs use the ESJ trajectory check (trajver)")
    if class_type not in NODE_TYPES:
        raise NoCheck(f"no adapter for node type {class_type}")
    if class_type not in checks:
        raise NoCheck(f"no frozen check for {class_type}")
    adapt, _ = NODE_TYPES[class_type]
    return checks[class_type].run(adapt(provider_out), adapt(verifier_out))
