"""Per-node profiles (runbook item 3.3): execution time, peak memory, cold and warm load time, output
size and power, per (node × device × memory cap), through a worker's ComfyUI API.

Method, per placement unit u of a workflow (a node, or a node with its co-located ControlNet apply):

1. **Inputs once.** The workflow is reduced to u and its ancestors and cut in two: the ancestors run
   once and send u's inputs as committed hand-offs to the worker's own hand-off server (DapsSend).
2. **Profiled sub-workflow.** u alone, with DapsRecv for its inputs, the replicable loaders it needs,
   and a DapsSend on each transferable output (whose ``bytes`` is the output size).
3. **Repetitions.** ``cold`` repetitions each after ``/free`` (models unloaded), then ``warm``
   repetitions without it. Time per repetition comes from ComfyUI's execution messages in
   ``/history`` when present (execution_start → execution_success), otherwise from the client clock.
   Load time = median(cold) − median(warm) (the models the unit needs, on that device and cap).
4. **Power and memory.** ``nvidia-smi`` sampled every ``power_sampling_ms`` (default 100 ms) during
   each repetition: energy is the trapezoid integral of power over the repetition (joules), peak
   memory the largest ``memory.used`` sample. On unified-memory devices (DGX Spark) nvidia-smi may
   report memory as N/A; then peak memory is null and the memory-cap check (§6.1) measures it.

Output: a profiles JSON in the format :class:`daps.model.Profiles` reads, every value with the run
ID, median and IQR over repetitions. A unit of several nodes is recorded on its last node with the
others at zero and ``unit`` naming the group. Nothing here runs without a GPU worker; the unit tests
drive it against a fake ComfyUI and a fake nvidia-smi.
"""
from __future__ import annotations

import copy
import statistics
import subprocess
import threading
import time
from dataclasses import dataclass, field

from . import handoff
from .comfyclient import ComfyClient
from .dag import DAG
from .economics import energy_j
from .partition import placement_units
from .rewrite import SEND, split

NVSMI = ["nvidia-smi", "--query-gpu=timestamp,power.draw,memory.used", "--format=csv,noheader,nounits", "-lms"]
MIB = 1024 ** 2
GIB = 1024 ** 3


# ---------------------------------------------------------------- nvidia-smi sampler
CGROUP_MEM = "/sys/fs/cgroup/memory.current"


def _cgroup_mib(path: str = CGROUP_MEM) -> float | None:
    """This container's resident memory (cgroup v2), in MiB; None where the file is missing."""
    try:
        with open(path) as f:
            return int(f.read().strip()) / MIB
    except (OSError, ValueError):
        return None


class PowerSampler:
    """Runs ``nvidia-smi -lms <ms>`` (or a given command) and keeps (monotonic t, watts, MiB) samples.

    Memory: nvidia-smi ``memory.used`` where the GPU reports it. On unified memory (DGX Spark GB10) it is
    ``[N/A]``; then the sample takes the container's cgroup ``memory.current`` instead (the worker and this
    profiler share the container, so it is the worker's residency plus a small profiler overhead, models and
    CUDA allocations included). ``mem_source`` says which one was used."""

    def __init__(self, period_ms: int = 100, command: list[str] | None = None, gpu: int | None = None,
                 cgroup_mem: str | None = CGROUP_MEM):
        self.cmd = command or [*NVSMI, str(period_ms)] + ([f"--id={gpu}"] if gpu is not None else [])
        self.cgroup_mem = cgroup_mem
        self.mem_source: str | None = None
        self.samples: list[tuple[float, float | None, float | None]] = []
        self.proc = None
        self._t = None

    def __enter__(self):
        self.proc = subprocess.Popen(self.cmd, stdout=subprocess.PIPE, text=True, bufsize=1)
        self._t = threading.Thread(target=self._read, daemon=True)
        self._t.start()
        return self

    def _read(self):
        for line in self.proc.stdout:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 3:
                continue
            mem = _num(parts[2])
            if mem is not None:
                self.mem_source = self.mem_source or "nvidia-smi memory.used"
            elif self.cgroup_mem:
                mem = _cgroup_mib(self.cgroup_mem)
                if mem is not None:
                    self.mem_source = self.mem_source or "cgroup memory.current"
            self.samples.append((time.monotonic(), _num(parts[1]), mem))

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if self._t:
            self._t.join(timeout=5)

    def window(self, t0: float, t1: float) -> dict:
        pw = [(t, w) for t, w, _ in self.samples if w is not None]
        mem = [m for t, _, m in self.samples if t0 <= t <= t1 and m is not None]
        return {"energy_j": energy_j(pw, t0, t1) if len(pw) >= 2 else None,
                "peak_mem_gb": (max(mem) * MIB / GIB) if mem else None,
                "n_samples": sum(1 for t, _, _ in self.samples if t0 <= t <= t1)}


def _num(s: str):
    try:
        return float(s)
    except ValueError:
        return None  # "[N/A]" on unified memory


# ---------------------------------------------------------------- isolation of a unit
def _reduced(dag: DAG, unit: frozenset) -> DAG:
    keep = set(unit)
    for n in unit:
        keep |= {a for a in dag.topo_order() if n in dag.descendants(a)}
    wf = dag.to_api()
    for n in list(wf):
        if n not in keep:
            del wf[n]
    return DAG.from_api(wf, dag.workflow_id)


def profiling_workflows(dag: DAG, unit: frozenset, job_id: str, endpoint: str) -> tuple[dict | None, dict]:
    """(workflow producing the unit's inputs, or None for a source unit; the unit's own workflow)."""
    red = _reduced(dag, unit)
    assign = {n: ("t" if n in unit else "up") for n in red.compute_nodes()}
    if all(v == "t" for v in assign.values()):
        target = copy.deepcopy(red.to_api())
        up = None
    else:
        # the unit has no output of its own in the reduced graph: give it one so split() accepts it
        tmp = red.to_api()
        sink = max(unit, key=lambda n: red.topo_order().index(n))
        if not red.nodes[sink].is_output:
            tmp["__sink__"] = {"inputs": {"value": [sink, 0], "job_id": job_id, "handoff_id": "probe",
                                          "kind": "STRING", "endpoint": ""}, "class_type": SEND}
        red2 = DAG.from_api(tmp, dag.workflow_id)
        assign = {n: ("t" if n in unit or n == "__sink__" else "up") for n in red2.compute_nodes()}
        subs = split(red2, assign, job_id, endpoints={"t": endpoint})
        up = subs["up"].workflow
        target = subs["t"].workflow
        target.pop("__sink__", None)
    # a DapsSend on each transferable output of the unit, to measure output size
    nid = max(unit, key=lambda n: dag.topo_order().index(n))
    kinds = list(dag.nodes[nid].outputs)
    k = 0
    for slot, kind in enumerate(kinds):
        if kind in handoff.KINDS:
            target[f"9{k}999"] = {"inputs": {"value": [nid, slot], "job_id": job_id,
                                             "handoff_id": f"out.{nid}.{slot}", "kind": kind, "endpoint": ""},
                                  "class_type": SEND}
            k += 1
    return up, target


# ---------------------------------------------------------------- run
@dataclass
class Rep:
    phase: str
    seconds: float
    energy_j: float | None
    peak_mem_gb: float | None
    out_bytes: int | None


@dataclass
class UnitProfile:
    unit: list
    node: str
    reps: list = field(default_factory=list)

    def summary(self) -> dict:
        def stats(xs):
            xs = [x for x in xs if x is not None]
            if not xs:
                return None, None
            q = statistics.quantiles(xs, n=4) if len(xs) >= 2 else [xs[0]] * 3
            return statistics.median(xs), q[2] - q[0]

        warm = [r for r in self.reps if r.phase == "warm"]
        cold = [r for r in self.reps if r.phase == "cold"]
        w, wi = stats([r.seconds for r in warm])
        c, ci = stats([r.seconds for r in cold])
        e, ei = stats([r.energy_j for r in warm])
        m = max((r.peak_mem_gb for r in self.reps if r.peak_mem_gb is not None), default=None)
        ob = next((r.out_bytes for r in self.reps if r.out_bytes is not None), None)
        return {"exec_s": w, "exec_s_iqr": wi, "cold_s": c, "cold_s_iqr": ci,
                "load_s": (c - w) if (c is not None and w is not None) else None,
                "energy_j": e, "energy_j_iqr": ei, "peak_mem_gb": m, "out_bytes": ob,
                "n_warm": len(warm), "n_cold": len(cold), "unit": self.unit}


def _seconds(h: dict, wall: float) -> float:
    msgs = {m[0]: m[1] for m in h.get("status", {}).get("messages", []) if isinstance(m, list) and len(m) == 2}
    try:
        return (msgs["execution_success"]["timestamp"] - msgs["execution_start"]["timestamp"]) / 1000.0
    except (KeyError, TypeError):
        return wall


def profile_unit(client: ComfyClient, dag: DAG, unit: frozenset, job_id: str, endpoint: str,
                 cold: int = 3, warm: int = 10, sampler: PowerSampler | None = None, timeout_s: float = 3600) -> UnitProfile:
    up, target = profiling_workflows(dag, unit, job_id, endpoint)
    if up is not None:
        h = client.wait(client.submit(up), timeout_s=timeout_s)
        if not ComfyClient.ok(h):
            raise RuntimeError(f"input run failed: {h.get('status')}")
    nid = max(unit, key=lambda n: dag.topo_order().index(n))
    prof = UnitProfile(sorted(unit), nid)
    for phase, n in (("cold", cold), ("warm", warm)):
        for _ in range(n):
            if phase == "cold":
                client.free()
            t0 = time.monotonic()
            h = client.wait(client.submit(target), timeout_s=timeout_s)
            t1 = time.monotonic()
            if not ComfyClient.ok(h):
                raise RuntimeError(f"profiling run failed: {h.get('status')}")
            win = sampler.window(t0, t1) if sampler else {"energy_j": None, "peak_mem_gb": None}
            outs = [d["bytes"] for o in h.get("outputs", {}).values() for d in o.get("daps_handoff", [])
                    if d["handoff_id"].startswith("out.")]
            prof.reps.append(Rep(phase, _seconds(h, t1 - t0), win["energy_j"], win["peak_mem_gb"],
                                 sum(outs) if outs else None))
    return prof


def profile_workflow(client: ComfyClient, dag: DAG, device: str, mem_cap_gb: float, run_id: str, endpoint: str,
                     cold: int = 3, warm: int = 10, sampler: PowerSampler | None = None) -> dict:
    """Profiles of every placement unit of one workflow on one device and cap, in the Profiles format."""
    nodes, outputs = {}, {}
    for i, unit in enumerate(placement_units(dag)):
        p = profile_unit(client, dag, unit, f"{run_id}-u{i}", endpoint, cold, warm, sampler)
        s = p.summary()
        for n in unit:
            entry = dict(s) if n == p.node else {"exec_s": 0.0, "unit": s["unit"], "profiled_with": p.node}
            entry.update(mem_cap_gb=mem_cap_gb, run_id=run_id)
            # act_gb (working memory beyond the models) is not set here: it comes from peak memory
            # minus the resident models, which the memory-cap check (§6.1) establishes per device
            nodes.setdefault(f"{dag.workflow_id}/{n}", {})[device] = entry
        if s["out_bytes"] is not None:
            outputs[f"{dag.workflow_id}/{p.node}.0"] = s["out_bytes"]
    return {"schema": "daps.profiles/v1", "evidence_level": "testbed", "run_id": run_id, "device": device,
            "mem_cap_gb": mem_cap_gb, "nodes": nodes, "outputs": outputs, "models": {}}


# ---------------------------------------------------------------- CLI (one run folder per workflow × device × cap)
def main(argv=None) -> int:
    """python -m daps.profile --worker URL --handoff HOST:PORT --workflow W1 --device spark --cap 24 \\
           --name prof-w1-spark4-cap24 [--cold 3 --warm 10 --power-ms 100]

    Worker addresses come from the command line (local-nodes.md), never from a file here. Writes
    runs/<run_id>/{manifest.json, profiles.json, power.csv, summary.json}."""
    import argparse
    import csv
    import json

    from . import manifest, workloads

    ap = argparse.ArgumentParser(description=main.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--worker", required=True)
    ap.add_argument("--handoff", required=True)
    ap.add_argument("--workflow", required=True, choices=workloads.WORKFLOW_IDS)
    ap.add_argument("--device", required=True)
    ap.add_argument("--cap", type=float, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--wp", default="wpD2")
    ap.add_argument("--cold", type=int, default=3)
    ap.add_argument("--warm", type=int, default=10)
    ap.add_argument("--power-ms", type=int, default=100)
    ap.add_argument("--prompt", default="a lighthouse on a cliff at sunset", help="a calibration/dev prompt, never test")
    a = ap.parse_args(argv)
    wf = workloads.instantiate(a.workflow, a.prompt, 0, "profile")
    dag = DAG.from_api(wf, a.workflow)
    fields = manifest.daps_fields(policy="none", policy_params={}, workflow_id=a.workflow, workflow=wf,
                                  mem_cap_gb={a.device: a.cap}, power_sampling_ms=a.power_ms, evidence_level="testbed")
    d, m = manifest.start(a.wp, a.name, f"per-node profile of {a.workflow} on {a.device} at {a.cap} GB (runbook 3.3)",
                          fields, cold=a.cold, warm=a.warm)
    with PowerSampler(a.power_ms) as s:
        prof = profile_workflow(ComfyClient(a.worker), dag, a.device, a.cap, m["run_id"], a.handoff,
                                a.cold, a.warm, s)
    prof["mem_source"] = s.mem_source
    (d / "profiles.json").write_text(json.dumps(prof, indent=1) + "\n")
    t0 = s.samples[0][0] if s.samples else 0.0
    with open(d / "power.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t_s", "power_w", "memory_mib"])
        for t, pw, mem in s.samples:
            w.writerow([f"{t - t0:.3f}", pw, mem])
    m["power_log_sha256"] = manifest.sha256_file(d / "power.csv")
    manifest.finish(d, m, {"units": len(prof["nodes"]), "profiles": "profiles.json"})
    print("run:", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
