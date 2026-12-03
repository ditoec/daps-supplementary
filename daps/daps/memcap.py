"""Per-worker memory caps (runbook item 3.2, ``DapsMemCap``).

A DAPS worker emulates a card of ``cap_gb`` on a larger GPU (or on the Sparks' unified memory) in
two ways, both always on (runbook: "never run a worker without it"):

* ``torch.cuda.set_per_process_memory_fraction(cap / total)`` inside the ComfyUI process, applied
  by ``comfyui_daps`` when ComfyUI loads it, from ``DAPS_MEM_CAP_GB``;
* ComfyUI's own ``--reserve-vram (total - cap)``, so its model management plans for the cap
  (offloading and eviction behave as on the smaller card) instead of hitting the allocator limit.

The ``DapsMemCap`` node, which the coordinator puts into every sub-workflow, fails the sub-job if
the process has no cap or a larger one than the sub-job was placed under.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

GIB = 1024 ** 3
ENV = "DAPS_MEM_CAP_GB"


class MemCapMissing(RuntimeError):
    pass


@dataclass
class _State:
    cap_gb: float | None = None
    total_gb: float | None = None
    fraction: float | None = None


STATE = _State()


def worker_flags(cap_gb: float, total_gb: float) -> list[str]:
    """ComfyUI command-line flags for a worker capped at ``cap_gb`` on a device of ``total_gb``."""
    if not 0 < cap_gb <= total_gb:
        raise ValueError(f"cap {cap_gb} GB must be in (0, {total_gb}] GB")
    return ["--reserve-vram", f"{total_gb - cap_gb:.3f}"]


def apply(cap_gb: float, torch_mod=None, device: int = 0) -> float:
    """Cap this process's CUDA allocations at ``cap_gb``. Returns the fraction set."""
    if torch_mod is None:
        import torch as torch_mod
    if not torch_mod.cuda.is_available():
        raise MemCapMissing("no CUDA device: a memory cap cannot be applied")
    total = torch_mod.cuda.get_device_properties(device).total_memory / GIB
    if not 0 < cap_gb <= total:
        raise ValueError(f"cap {cap_gb} GB must be in (0, {total:.1f}] GB")
    frac = cap_gb / total
    torch_mod.cuda.set_per_process_memory_fraction(frac, device)
    STATE.cap_gb, STATE.total_gb, STATE.fraction = float(cap_gb), total, frac
    return frac


def apply_from_env(torch_mod=None) -> float | None:
    v = os.environ.get(ENV)
    if not v:
        return None
    return apply(float(v), torch_mod)


def check(cap_gb: float) -> str:
    """Raise unless this process runs under a cap no larger than ``cap_gb``."""
    if STATE.cap_gb is None:
        raise MemCapMissing(f"worker runs without a memory cap; start it with {ENV} set")
    if STATE.cap_gb > cap_gb + 1e-9:
        raise MemCapMissing(f"worker cap {STATE.cap_gb} GB exceeds the sub-job's {cap_gb} GB")
    return f"cap {STATE.cap_gb:g} GB of {STATE.total_gb:.1f} GB (fraction {STATE.fraction:.4f})"


def reset() -> None:
    """Tests only."""
    STATE.cap_gb = STATE.total_gb = STATE.fraction = None
