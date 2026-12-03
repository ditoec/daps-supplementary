"""Honest variation of non-sampler nodes (runbook §6.3, RQ-D3): fixed committed inputs, one run per device.

Two steps, both through the workers' ComfyUI and hand-off APIs (addresses from the command line):

1. ``inputs`` (on the reference worker, Spark-4): for every prompt of the given split (calibration or
   dev only; never test before G-D2) and every non-sampler placement unit of the workflow, run the
   unit's upstream part once and keep the hand-offs that feed the unit. They are saved in the run
   folder under ``inputs/`` with their digests; their sha256 list is the run's input commitment.
2. ``run`` (on each device worker): push the saved inputs to the worker, run each unit in isolation
   (the profiled sub-workflow of :mod:`daps.profile`, with DapsSend on its outputs), fetch the outputs
   from the worker's outbox and save them under ``outputs/``.

``daps.analysis.hv_nodes`` then compares the outputs of two runs (device pair, scope unit-to-unit or
cross-generation or sharing mode) per node type. The sampler is not part of this study: ESJ covers it.

``--samplers plain`` (gap E4, exploratory, after the freeze): study only the plain ``KSampler`` units (W2
refiner stage, W4 high-resolution pass, W5 FLUX sampler), which have no trajectory and so no ESJ check. Their
outputs are latents, compared by max-abs and relative L2. The frozen checks are not changed by this data.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import handoff, workloads
from .comfyclient import ComfyClient
from .dag import DAG
from .partition import placement_units
from .profile import profiling_workflows

SAMPLERS = ("KSampler", "KSamplerAdvanced", "KSamplerTrajectory")
OUTPUT_NODES = ("SaveImage", "PreviewImage")


PLAIN_SAMPLERS = ("KSampler",)


def units_to_study(dag: DAG, classes: set[str] | None = None, samplers: bool = False) -> list[frozenset]:
    """Non-sampler units (default), or with ``samplers`` only the units that are a plain sampler alone."""
    out = []
    for u in placement_units(dag):
        types = {dag.nodes[n].class_type for n in u}
        if samplers:
            if not types or not types <= set(PLAIN_SAMPLERS):
                continue
        elif types & set(SAMPLERS) or types <= set(OUTPUT_NODES):
            continue
        if classes and not types & classes:
            continue
        out.append(u)
    return out


def _unit_key(dag: DAG, unit) -> str:
    return "+".join(sorted(unit, key=lambda n: dag.topo_order().index(n)))


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def make_inputs(client: ComfyClient, endpoint: str, wid: str, prompts: list[str], seed: int, out_dir: Path,
                classes: set[str] | None = None, timeout_s: float = 3600, samplers: bool = False) -> dict:
    """Step 1. Returns the input index (also written to out_dir/inputs/index.json)."""
    index = {"workflow_id": wid, "seed": seed, "samplers": "plain" if samplers else "none", "items": []}
    for i, prompt in enumerate(prompts):
        wf = workloads.instantiate(wid, prompt, seed + i, f"hv{i}")
        dag = DAG.from_api(wf, wid)
        for unit in units_to_study(dag, classes, samplers=samplers):
            job = f"hv-{wid}-{i}-u{_unit_key(dag, unit).replace('+', '_')}"
            up, target = profiling_workflows(dag, unit, job, endpoint)
            files = {}
            if up is not None:
                h = client.wait(client.submit(up), timeout_s=timeout_s)
                if not ComfyClient.ok(h):
                    raise RuntimeError(f"input run failed for {job}: {h.get('status')}")
                for hid in ComfyClient.handoff_digests(h):
                    data = handoff.fetch(endpoint, job, hid)
                    p = out_dir / "inputs" / job / f"{_sha(hid.encode())[:16]}.safetensors"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
                    files[hid] = {"file": str(p.relative_to(out_dir)), "sha256": _sha(data)}
            index["items"].append({"prompt_index": i, "job_id": job, "unit": sorted(unit),
                                   "node_types": sorted({dag.nodes[n].class_type for n in unit}),
                                   "target": target, "inputs": files})
    (out_dir / "inputs").mkdir(parents=True, exist_ok=True)
    (out_dir / "inputs" / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    return index


def run_device(client: ComfyClient, endpoint: str, inputs_dir: Path, out_dir: Path, timeout_s: float = 3600) -> dict:
    """Step 2. Replays every item of the input index on one worker; returns the output index."""
    index = json.loads((inputs_dir / "inputs" / "index.json").read_text())
    outs = {"workflow_id": index["workflow_id"], "items": []}
    for it in index["items"]:
        for hid, f in it["inputs"].items():
            data = (inputs_dir / f["file"]).read_bytes()
            if _sha(data) != f["sha256"]:
                raise ValueError(f"input {f['file']} does not match its committed sha256")
            handoff.push(endpoint, handoff.Handoff(it["job_id"], hid, "", "", data))
        h = client.wait(client.submit(it["target"]), timeout_s=timeout_s)
        if not ComfyClient.ok(h):
            outs["items"].append({**{k: it[k] for k in ("job_id", "unit", "node_types")}, "error": str(h.get("status"))})
            continue
        files = {}
        for hid in ComfyClient.handoff_digests(h):
            if not hid.startswith("out."):
                continue
            data = handoff.fetch(endpoint, it["job_id"], hid)
            p = out_dir / "outputs" / it["job_id"] / f"{hid}.safetensors"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            files[hid] = {"file": str(p.relative_to(out_dir)), "sha256": _sha(data)}
        outs["items"].append({**{k: it[k] for k in ("job_id", "unit", "node_types")}, "outputs": files})
    (out_dir / "outputs").mkdir(parents=True, exist_ok=True)
    (out_dir / "outputs" / "index.json").write_text(json.dumps(outs, indent=1) + "\n")
    return outs


def main(argv=None) -> int:
    """python -m daps.hv inputs --worker URL --handoff HOST:PORT --workflow W1 --prompts prompts_cal.txt \\
           --limit 50 --name hv-inputs-w1-spark4
       python -m daps.hv run --worker URL --handoff HOST:PORT --inputs-run <run_id> --device rtx4090 \\
           --name hv-w1-rtx4090

    Prompt files are the ESJ calibration or dev splits; a file whose name contains "test" is refused
    before G-D2 (runbook §0 rule 7). Each call writes one run folder with a DAPS manifest."""
    import argparse

    from . import manifest, paths

    ap = argparse.ArgumentParser(description=main.__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("inputs", "run"):
        p = sub.add_parser(name)
        p.add_argument("--worker", required=True)
        p.add_argument("--handoff", required=True)
        p.add_argument("--name", required=True)
        p.add_argument("--wp", default="wpD2")
        p.add_argument("--device", required=True)
    p = sub.choices["inputs"]
    p.add_argument("--workflow", required=True, choices=workloads.WORKFLOW_IDS)
    p.add_argument("--prompts", required=True, type=Path)
    p.add_argument("--limit", type=int, default=50)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--samplers", choices=["none", "plain"], default="none",
                   help="plain: only the plain KSampler units (gap E4, exploratory; dev or calibration prompts)")
    sub.choices["run"].add_argument("--inputs-run", required=True)
    a = ap.parse_args(argv)
    c = ComfyClient(a.worker)
    if a.cmd == "inputs":
        if "test" in a.prompts.name.lower() or "confirm" in a.prompts.name.lower():
            raise SystemExit("the test and confirmatory splits are not used before G-D2")
        # ESJ prompt files are "<PartiPrompts index>\t<text>"; the text alone is the prompt
        prompts = [x.split("\t", 1)[-1] for x in a.prompts.read_text().splitlines() if x.strip()][: a.limit]
        fields = manifest.daps_fields(policy="none", policy_params={}, workflow_id=a.workflow,
                                      workflow=workloads.template(a.workflow), evidence_level="testbed")
        purpose = "honest-variation inputs (runbook 6.3)" if a.samplers == "none" else \
            "honest-variation inputs of the plain KSampler units (gap E4, exploratory, after the freeze)"
        d, m = manifest.start(a.wp, a.name, purpose, fields, device=a.device,
                              prompt_set={"file": a.prompts.name, "sha256": manifest.sha256_file(a.prompts),
                                          "n": len(prompts)}, hv_samplers=a.samplers)
        idx = make_inputs(c, a.handoff, a.workflow, prompts, a.seed, d, samplers=a.samplers == "plain")
        manifest.finish(d, m, {"items": len(idx["items"]), "index": "inputs/index.json"})
    else:
        src = paths.RUNS / a.inputs_run
        im = json.loads((src / "manifest.json").read_text())
        fields = manifest.daps_fields(policy="none", policy_params={}, workflow_id=im["workflow_id"],
                                      workflow_sha256=im["workflow_sha256"], evidence_level="testbed")
        d, m = manifest.start(a.wp, a.name, f"honest-variation outputs on {a.device} (runbook 6.3)", fields,
                              device=a.device, inputs_run=a.inputs_run,
                              inputs_index_sha256=manifest.sha256_file(src / "inputs" / "index.json"))
        out = run_device(c, a.handoff, src, d)
        manifest.finish(d, m, {"items": len(out["items"]), "errors": sum(1 for i in out["items"] if "error" in i)})
    print("run:", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
