"""Device-level GPU sharing in the worker (runbook item 3.13; research plan §6 "Device-level sharing").

Modes (decision of 2026-11-30):
* **M0** exclusive: one ComfyUI worker process, one job at a time.
* **M1** time-slicing: ``slots`` ∈ {2, 3, 4} ComfyUI worker processes on one GPU, each under its own
  memory cap (``DAPS_MEM_CAP_GB`` + ``--reserve-vram``, as every worker; see ``daps.memcap``).
* **M3** batching: ``slots`` ∈ {2, 4} jobs run as one batched ComfyUI prompt in one process.
* **M2** (CUDA MPS) is not used: its control daemon is host-wide and would govern production services on
  the Sparks (runbook §0 rule 3). :func:`mode` refuses it.

The mode and slot count are part of the sub-job's commitment (:func:`commitment_meta`, a leaf of the
sub-job Merkle root), so a verifier knows how the output was produced. Verifiers always re-execute
in M0; for M3 the commitment also carries the batch index, because the batch's noise is drawn for the
whole batch from one seed.

M3 batching with core ComfyUI nodes: a KSampler call takes one conditioning for the whole latent batch,
so only jobs whose inputs differ in nothing but the seed can share a batch (same workflow, prompts and
parameters). :func:`batch_jobs` groups such jobs and builds one prompt with ``batch_size = slots``; the
first job's seed seeds the whole batch, and element i belongs to the i-th job. Whether that changes the
image against M0 is exactly the L1-S honest-variation question (D1.3).

Nothing here starts a process or touches a GPU: :func:`m1_launch_plan` returns commands for the
operator's runner (``tools/spark_run.py`` inside the research container), and :func:`run_jobs` drives
already running workers through their HTTP API (tested against fake workers).
"""
from __future__ import annotations

import copy
import json
import statistics
import threading
import time
from dataclasses import dataclass

from .comfyclient import ComfyClient
from .memcap import ENV as CAP_ENV
from .memcap import worker_flags
from .netutil import check_bind_address, check_port

ALLOWED = {"M0": (1,), "M1": (2, 3, 4), "M3": (2, 4)}


@dataclass(frozen=True)
class Mode:
    name: str
    slots: int

    @property
    def label(self) -> str:
        return f"{self.name}x{self.slots}"


def mode(name: str, slots: int = 1) -> Mode:
    if name == "M2":
        raise ValueError("M2 (CUDA MPS) is not used: its daemon is host-wide and would govern production services")
    if name not in ALLOWED or slots not in ALLOWED[name]:
        raise ValueError(f"mode {name} with {slots} slots is not in the study ({ALLOWED})")
    return Mode(name, slots)


# ---------------------------------------------------------------- M1 launch plan
def m1_launch_plan(m: Mode, comfy_main: str, bind: str, ports: list[int], cap_each_gb: float, total_gb: float,
                   python: str = "python", port_range: tuple[int, int] | None = None,
                   handoff_root: str = "daps_handoff") -> list[dict]:
    """Commands for M0 or M1: ``slots`` ComfyUI processes on one GPU, each capped at ``cap_each_gb``.
    The sum of the caps must fit the device. Each process listens on its own internal port and has
    its own hand-off directory."""
    if m.name not in ("M0", "M1"):
        raise ValueError("process launch plans are for M0 and M1")
    if len(ports) != m.slots:
        raise ValueError(f"{m.slots} slots need {m.slots} ports")
    if m.slots * cap_each_gb > total_gb + 1e-9:
        raise ValueError(f"{m.slots} × {cap_each_gb} GB exceeds the device's {total_gb} GB")
    check_bind_address(bind)
    out = []
    for i, port in enumerate(ports):
        check_port(port, port_range)
        cmd = [python, comfy_main, "--listen", bind, "--port", str(port), *worker_flags(cap_each_gb, total_gb)]
        env = {CAP_ENV: f"{cap_each_gb:g}", "DAPS_HANDOFF_DIR": f"{handoff_root}/slot{i}",
               "DAPS_SHARING_MODE": m.name, "DAPS_SHARING_SLOTS": str(m.slots), "DAPS_SHARING_SLOT": str(i)}
        out.append({"slot": i, "cmd": cmd, "env": env})
    return out


# ---------------------------------------------------------------- M3 batching
SEED_KEYS = ("seed", "noise_seed")


def _without_seeds(wf: dict) -> dict:
    w = copy.deepcopy(wf)
    for n in w.values():
        for k in SEED_KEYS:
            n["inputs"].pop(k, None)
        if n["class_type"] == "KSamplerTrajectory":
            n["inputs"].pop("job_id", None)
        if n["class_type"] == "SaveImage":
            n["inputs"].pop("filename_prefix", None)
    return w


def batchable(a: dict, b: dict) -> bool:
    """Two job workflows may share an M3 batch if they differ in nothing but seeds and labels."""
    return json.dumps(_without_seeds(a), sort_keys=True) == json.dumps(_without_seeds(b), sort_keys=True)


def batch_jobs(m: Mode, jobs: list[tuple[str, dict]]) -> tuple[dict, list[dict]]:
    """One batched prompt for ``m.slots`` jobs [(job_id, workflow)]. Returns (prompt, per-job meta)."""
    if m.name != "M3":
        raise ValueError("batching is mode M3")
    if len(jobs) != m.slots:
        raise ValueError(f"M3x{m.slots} needs {m.slots} jobs")
    first = jobs[0][1]
    for jid, wf in jobs[1:]:
        if not batchable(first, wf):
            raise ValueError(f"job {jid} differs from {jobs[0][0]} in more than its seed: cannot share a batch")
    wf = copy.deepcopy(first)
    n = 0
    for node in wf.values():
        if node["class_type"] in ("EmptyLatentImage", "EmptySD3LatentImage", "EmptyFlux2LatentImage", "EmptyImage"):
            node["inputs"]["batch_size"] = m.slots
            n += 1
    if n == 0:
        raise ValueError("no empty-latent node to batch")
    meta = [{"job_id": jid, "mode": m.name, "slots": m.slots, "batch_index": i,
             "batch_seed": _first_seed(first)} for i, (jid, _) in enumerate(jobs)]
    return wf, meta


def _first_seed(wf: dict):
    for n in wf.values():
        for k in SEED_KEYS:
            if k in n["inputs"] and not isinstance(n["inputs"][k], list):
                return n["inputs"][k]
    return None


# ---------------------------------------------------------------- commitment
def commitment_meta(m: Mode, slot: int | None = None, batch_index: int | None = None, batch_seed=None) -> dict:
    """The sharing fields that go into the sub-job's Merkle root (daps.handoff.subjob_commitment(meta=...))."""
    d = {"mode": m.name, "slots": m.slots}
    if slot is not None:
        d["slot"] = slot
    if batch_index is not None:
        d["batch_index"], d["batch_seed"] = batch_index, batch_seed
    return d


# ---------------------------------------------------------------- measurement runner
@dataclass
class JobTiming:
    job_id: str
    worker: int
    submitted: float
    finished: float
    ok: bool

    @property
    def latency(self) -> float:
        return self.finished - self.submitted


def run_jobs(urls: list[str], jobs: list[tuple[str, dict]], timeout_s: float = 3600, poll_s: float = 0.05) -> dict:
    """Run jobs on the given worker processes (M0: one URL; M1: one per slot), one job at a time per
    process, all processes concurrently. Returns per-job timings, throughput (jobs/s), p50 and p95
    latency, failure count (OOM shows up as a failed prompt)."""
    queue = list(jobs)
    lock = threading.Lock()
    out: list[JobTiming] = []

    def worker(i, url):
        c = ComfyClient(url)
        while True:
            with lock:
                if not queue:
                    return
                jid, wf = queue.pop(0)
            t0 = time.monotonic()
            try:
                h = c.wait(c.submit(wf), timeout_s=timeout_s, poll_s=poll_s)
                ok = ComfyClient.ok(h)
            except Exception:  # noqa: BLE001
                ok = False
            out.append(JobTiming(jid, i, t0, time.monotonic(), ok))

    t_start = time.monotonic()
    ts = [threading.Thread(target=worker, args=(i, u)) for i, u in enumerate(urls)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    span = time.monotonic() - t_start
    lat = sorted(j.latency for j in out if j.ok)
    q = statistics.quantiles(lat, n=20) if len(lat) >= 2 else [lat[0]] * 19 if lat else [None] * 19
    return {"jobs": out, "n_ok": len(lat), "n_failed": sum(1 for j in out if not j.ok),
            "throughput_per_s": len(lat) / span if span > 0 else None,
            "latency_p50_s": statistics.median(lat) if lat else None, "latency_p95_s": q[18]}


def throughput_gain(mode_result: dict, m0_result: dict) -> float | None:
    """g_m = throughput in mode m / throughput in M0 (same jobs, same device)."""
    a, b = mode_result.get("throughput_per_s"), m0_result.get("throughput_per_s")
    return a / b if a and b else None
