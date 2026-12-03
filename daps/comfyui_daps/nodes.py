"""DAPS custom nodes. The schemas are plain literals (read statically by daps.nodeschema); all
logic is in ``daps.handoff`` and ``daps.memcap``, which do not import ComfyUI, so the nodes can be
unit-tested on the CPU. Only the hand-off directory is taken from ComfyUI (``folder_paths``),
imported lazily.

* ``DapsSend`` (output node): commits the value on a cut edge as a job-bound hand-off, writes it
  to the worker's outbox and, if ``endpoint`` is set, pushes it to the receiving worker. Returns
  the digest; the UI output carries it to ``/history`` for the coordinator.
* ``DapsRecv``: waits for the hand-off in the worker's inbox, checks it (job, edge, digest, and the
  committed digest if given) and returns the value. A failed check raises, so the sub-job fails.
* ``DapsMemCap`` (output node): fails the sub-job unless the worker runs under a memory cap no
  larger than ``cap_gb``.
"""
from __future__ import annotations

import contextvars
import os
from pathlib import Path

KINDS = ["LATENT", "IMAGE", "MASK", "CONDITIONING", "STRING", "INT", "FLOAT", "BOOLEAN"]
ENV_DIR = "DAPS_HANDOFF_DIR"
# Per-thread override (tests run several fake workers in one process); unset in a real worker.
ROOT_OVERRIDE: contextvars.ContextVar = contextvars.ContextVar("daps_handoff_root", default=None)


def handoff_root() -> Path:
    if ROOT_OVERRIDE.get() is not None:
        return Path(ROOT_OVERRIDE.get())
    if os.environ.get(ENV_DIR):
        return Path(os.environ[ENV_DIR])
    import folder_paths  # ComfyUI

    return Path(folder_paths.get_output_directory()) / "daps_handoff"


def on_load() -> None:
    from daps import memcap

    try:
        memcap.apply_from_env()
    except memcap.MemCapMissing:
        pass  # no CUDA: DapsMemCap will fail every sub-job on this worker


class DapsSend:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "value": ("*",),
                "job_id": ("STRING", {"default": "job"}),
                "handoff_id": ("STRING", {"default": ""}),
                "kind": (KINDS,),
                "endpoint": ("STRING", {"default": ""}),
            }
        }

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("digest",)
    FUNCTION = "send"
    OUTPUT_NODE = True
    CATEGORY = "daps"

    def send(self, value, job_id, handoff_id, kind, endpoint):
        from daps import handoff

        h = handoff.encode(job_id, handoff_id, kind, value)
        handoff.Store(handoff_root() / "out").put(job_id, handoff_id, h.data)
        if endpoint:
            handoff.push(endpoint, h)
        return {"ui": {"daps_handoff": [{"handoff_id": handoff_id, "digest": h.digest, "bytes": h.size}]},
                "result": (h.digest,)}


class DapsRecv:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "job_id": ("STRING", {"default": "job"}),
                "handoff_id": ("STRING", {"default": ""}),
                "kind": (KINDS,),
            },
            "optional": {
                "expected_digest": ("STRING", {"default": ""}),
                "timeout_s": ("FLOAT", {"default": 600.0, "min": 0.0, "max": 86400.0}),
            },
        }

    RETURN_TYPES = ("*",)
    RETURN_NAMES = ("value",)
    FUNCTION = "recv"
    CATEGORY = "daps"

    @classmethod
    def IS_CHANGED(cls, **kw):
        return float("nan")  # never serve a cached value: always read and check the hand-off

    def recv(self, job_id, handoff_id, kind, expected_digest="", timeout_s=600.0):
        from daps import handoff

        data = handoff.Store(handoff_root() / "in").get(job_id, handoff_id, timeout_s)
        value, dg = handoff.decode(data, job_id, handoff_id, expected_digest or None)
        return (value,)


class DapsMemCap:
    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"cap_gb": ("FLOAT", {"default": 24.0, "min": 0.5, "max": 1024.0})}}

    RETURN_TYPES = ("STRING",)
    RETURN_NAMES = ("cap",)
    FUNCTION = "check"
    OUTPUT_NODE = True
    CATEGORY = "daps"

    @classmethod
    def IS_CHANGED(cls, **kw):
        return float("nan")

    def check(self, cap_gb):
        from daps import memcap

        msg = memcap.check(cap_gb)
        return {"ui": {"daps_memcap": [msg]}, "result": (msg,)}


NODE_CLASS_MAPPINGS = {"DapsSend": DapsSend, "DapsRecv": DapsRecv, "DapsMemCap": DapsMemCap}
NODE_DISPLAY_NAME_MAPPINGS = {"DapsSend": "DAPS send hand-off", "DapsRecv": "DAPS receive hand-off",
                              "DapsMemCap": "DAPS memory cap check"}
