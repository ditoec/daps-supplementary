#!/usr/bin/env python3
"""wpD4 attack study at the node level (runbook 6.5, research plan §6): AD1–AD9 against single sub-jobs.

Node-level harness (no coordinator): every sub-job is one placement unit of a workflow, run in isolation
from committed input hand-offs, as in :mod:`daps.hv`. Four steps, each its own run folder:

1. ``inputs`` (any worker): for each test-split prompt and each selected placement unit (sampler units
   included, unlike ``daps.hv``), run the unit's upstream part once and keep the input hand-offs with their
   sha256 (``inputs/index.json``). ``--whole`` makes one unsplit sub-job per prompt instead: the whole
   workflow, with its final image (VAEDecode output) as the committed output (honest unsplit control).
2. ``provide`` (provider worker): replay every selected item; with ``--attack`` the provider cheats:
   AD1–AD5 change the sub-workflow before it runs, AD9 is a worker flag (the worker is started with
   ``worker_smoke.py --comfy-flag``; this step only records it), AD6–AD8 change the output hand-off
   after it ran. Outputs go to ``outputs/``; the ground truth goes only to ``labels.jsonl``
   (:func:`daps.attacks.write_label`) and the manifest's ``attack`` field.
3. ``provide --attack none`` on the verifier worker (another Spark) is the verifier's honest
   re-execution from the same committed inputs (the reference outputs).
4. ``verify`` (CPU): compares the provider's outputs with the reference, per sub-job, with the frozen
   check of the unit's output node (``freeze_wpD.json``, loaded by hash). It reads only the provider's
   ``outputs/index.json`` and output files (never ``labels.jsonl`` or the provider manifest) and writes a
   label-free ``verdicts.jsonl``. Labels are copied in afterwards (``join-labels``) for
   ``daps.analysis.attacks_nodes``.

Checks: the frozen per-node check of the unit's last node. Sampler units (KSampler, and KSamplerTrajectory
with its co-located ControlNet apply) are compared exactly on the output latent: the verifier is a Spark like
the provider (same device class), where re-execution is bitwise. For KSamplerTrajectory this replaces the
ESJ trajectory check of the freeze (a stricter check; deviation, stated in the wpD4 README).

    python tools/attack_run.py inputs  --worker URL --handoff H:P --workflow W1 --units 6,7,3,8 --limit 20 --name N --device spark1
    python tools/attack_run.py provide --worker URL --handoff H:P --inputs-run ID --units 8 --attack AD1 --name N --device spark1
    python tools/attack_run.py verify  --inputs-run ID --provider-run P --reference-run R --name N --device spark2
    python tools/attack_run.py join-labels --provider-run P --verify-run V
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import os
import sys
from pathlib import Path

WS = Path(os.environ.get("DAPS_WS", Path(__file__).resolve().parents[2]))
for p in (WS / "daps", WS / "artifact" / "code"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from daps import attacks, handoff, manifest, paths, workloads  # noqa: E402
from daps.checks import freeze as freeze_mod  # noqa: E402
from daps.checks.nodes import NODE_TYPES, checks_from_freeze, check_node  # noqa: E402
from daps.comfyclient import ComfyClient  # noqa: E402
from daps.dag import DAG  # noqa: E402
from daps.partition import placement_units  # noqa: E402
from daps.profile import profiling_workflows  # noqa: E402

FREEZE = WS / "daps" / "experiments" / "configs" / "freeze_wpD.json"
FREEZE_SHA256 = "7014c5d1bff7227453c954c9cc562cbacf77c21a64bb8f24269470507de384b8"
PROMPT_SETS = {"test": WS / "artifact" / "experiments" / "configs" / "prompts_test.txt",
               "confirm": WS / "artifact" / "experiments" / "configs" / "prompts_confirm200.txt"}
PROMPTS = PROMPT_SETS["test"]
SAMPLERS = ("KSampler", "KSamplerAdvanced", "KSamplerTrajectory")
OUTPUT_NODES = ("SaveImage", "PreviewImage")
SEND = "DapsSend"
WP = "wpD4"


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _key(dag: DAG, unit) -> str:
    order = dag.topo_order()
    return "+".join(sorted(unit, key=order.index))


def _prompts(n: int, split: str = "test") -> list[str]:
    return [x.split("\t", 1)[-1] for x in PROMPT_SETS[split].read_text().splitlines() if x.strip()][:n]


def _freeze() -> dict:
    return freeze_mod.load(FREEZE, FREEZE_SHA256)


def _whole_target(wf: dict, job: str) -> tuple[dict, str]:
    """The whole workflow as one sub-job; its committed output is the final decoded image."""
    t = {k: copy.deepcopy(v) for k, v in wf.items() if v["class_type"] not in OUTPUT_NODES}
    dec = [k for k, v in t.items() if v["class_type"] == "VAEDecode"]
    if len(dec) != 1:
        raise ValueError("whole-workflow control needs exactly one VAEDecode")
    t["90999"] = {"inputs": {"value": [dec[0], 0], "job_id": job, "handoff_id": f"out.{dec[0]}.0", "kind": "IMAGE",
                             "endpoint": ""}, "class_type": SEND}
    return t, dec[0]


# ---------------------------------------------------------------- step 1: committed inputs
def make_inputs(c: ComfyClient, endpoint: str, wid: str, prompts: list[str], seed: int, out: Path,
                units: set[str] | None, whole: bool, tag: str = "p") -> dict:
    index = {"workflow_id": wid, "seed": seed, "whole": whole, "items": []}
    for i, prompt in enumerate(prompts):
        wf = workloads.instantiate(wid, prompt, seed + i, f"ad{i}")
        dag = DAG.from_api(wf, wid)
        job = f"{wid}-{tag}{i:03d}"
        if whole:
            target, sink = _whole_target(wf, f"ad-{job}-whole")
            index["items"].append({"prompt_index": i, "job": job, "subjob": "whole", "job_id": f"ad-{job}-whole",
                                   "unit": sorted(dag.compute_nodes()), "sink": sink,
                                   "sink_type": wf[sink]["class_type"], "target": target, "inputs": {}})
            continue
        for unit in placement_units(dag):
            types = {dag.nodes[n].class_type for n in unit}
            key = _key(dag, unit)
            if types <= set(OUTPUT_NODES) or (units and key not in units):
                continue
            jid = f"ad-{job}-u{key.replace('+', '_')}"
            up, target = profiling_workflows(dag, unit, jid, endpoint)
            files = {}
            if up is not None:
                h = c.wait(c.submit(up), timeout_s=3600)
                if not ComfyClient.ok(h):
                    raise RuntimeError(f"input run failed for {jid}: {h.get('status')}")
                for hid in ComfyClient.handoff_digests(h):
                    data = handoff.fetch(endpoint, jid, hid)
                    p = out / "inputs" / jid / f"{_sha(hid.encode())[:16]}.safetensors"
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
                    files[hid] = {"file": str(p.relative_to(out)), "sha256": _sha(data)}
            sink = max(unit, key=lambda n: dag.topo_order().index(n))
            index["items"].append({"prompt_index": i, "job": job, "subjob": f"u{key}", "job_id": jid,
                                   "unit": sorted(unit), "node_types": sorted(types), "sink": sink,
                                   "sink_type": dag.nodes[sink].class_type, "target": target, "inputs": files})
            print(f"inputs {jid}", flush=True)
    (out / "inputs").mkdir(parents=True, exist_ok=True)
    (out / "inputs" / "index.json").write_text(json.dumps(index, indent=1) + "\n")
    return index


# ---------------------------------------------------------------- step 2: provider (honest or attacked)
def _transform(attack: str, target: dict, it: dict, variant: str | None) -> tuple[dict, attacks.AttackRecord]:
    if attack == "AD1":
        return attacks.ad1_tiny_vae(target)
    if attack == "AD2":
        return attacks.ad2_lanczos(target)
    if attack == "AD3":
        frac = None if variant == "skipped" else 0.5
        try:
            return attacks.ad3_hires(target, frac)
        except attacks.NotApplicable:
            # in an isolated sub-job the hires sampler's latent comes from a DapsRecv, not from the
            # LatentUpscaleBy node that ad3_hires looks for: target the unit's own KSampler
            out = copy.deepcopy(target)
            ks = [n for n in it["unit"] if out.get(n, {}).get("class_type") == "KSampler"]
            if not ks:
                raise
            if frac is None:
                for k in ks:
                    attacks._bypass(out, k, {0: "latent_image"})
                removed = attacks._gc(out) + ["KSampler"] * len(ks)
                return out, attacks.AttackRecord("AD3", "skipped", attacks._saving(target, out, removed))
            saved = 0
            for k in ks:
                s = out[k]["inputs"]["steps"]
                out[k]["inputs"]["steps"] = max(1, int(round(s * frac)))
                saved += s - out[k]["inputs"]["steps"]
            return out, attacks.AttackRecord("AD3", "reduced_steps", {"steps_saved": saved, "models_not_loaded": [],
                                                                      "nodes_not_run": []}, {"steps_fraction": frac})
    if attack == "AD4":
        return attacks.ad4_controlnet(target, None if variant in (None, "skipped") else float(variant))
    if attack == "AD5":
        return attacks.ad5_skip_refiner(target)
    raise ValueError(attack)


def provide(c: ComfyClient, endpoint: str, src: Path, out: Path, attack: str, variant: str | None,
            units: set[str] | None, seed: int) -> dict:
    index = json.loads((src / "inputs" / "index.json").read_text())
    items = [it for it in index["items"] if not units or it["subjob"][1:] in units or it["subjob"] in units]
    outs = {"workflow_id": index["workflow_id"], "items": []}
    raw: dict[str, dict[str, bytes]] = {}
    for it in items:
        for hid, f in it["inputs"].items():
            data = (src / f["file"]).read_bytes()
            if _sha(data) != f["sha256"]:
                raise ValueError(f"input {f['file']} does not match its committed sha256")
            handoff.push(endpoint, handoff.Handoff(it["job_id"], hid, "", "", data))
        target, rec = it["target"], None
        if attack in ("AD1", "AD2", "AD3", "AD4", "AD5"):
            target, rec = _transform(attack, target, it, variant)
        elif attack == "AD9":
            _, rec = attacks.ad9_low_precision(variant or "text_encoder_fp8")
        row = {k: it[k] for k in ("job", "subjob", "job_id", "sink", "sink_type")}
        h = c.wait(c.submit(target), timeout_s=3600)
        if not ComfyClient.ok(h):
            row["error"] = str(h.get("status"))[:500]
            outs["items"].append(row)
            print(f"provide {it['job_id']} ERROR", flush=True)
            continue
        raw[it["job_id"]] = {hid: handoff.fetch(endpoint, it["job_id"], hid)
                             for hid in ComfyClient.handoff_digests(h) if hid.startswith("out.")}
        if rec is not None:
            attacks.write_label(out, it["job"], it["subjob"], rec)
        outs["items"].append(row)
        print(f"provide {it['job_id']}", flush=True)
    # hand-off attacks change the committed output after the run
    if attack in ("AD6", "AD7", "AD8"):
        checks = checks_from_freeze(_freeze())
        ok = [it for it in items if it["job_id"] in raw]
        honest = {j: dict(f) for j, f in raw.items()}   # the replay attacker keeps its honest outputs
        for n, it in enumerate(ok):
            files = raw[it["job_id"]]
            for hid, data in list(files.items()):
                value, _ = handoff.decode(data, it["job_id"], hid)
                kind = handoff._read_meta(data)[handoff.META_PREFIX + "kind"]
                if attack == "AD6":
                    other = ok[(n + 1) % len(ok)]
                    old = handoff.Handoff(other["job_id"], hid, kind, "", honest[other["job_id"]][hid])
                    files[hid], rec = attacks.ad6_replay(old, it["job_id"], rebind=True)
                    rec.params["replayed_from"] = other["job"]
                elif attack == "AD7":
                    v2, rec = attacks.ad7_fabricate(kind, value, seed=seed + n)
                    files[hid] = handoff.encode(it["job_id"], hid, kind, v2).data
                else:
                    v2, rec = attacks.ad8_perturb(kind, value, checks[it["sink_type"]], seed=seed + n)
                    files[hid] = handoff.encode(it["job_id"], hid, kind, v2).data
            attacks.write_label(out, it["job"], it["subjob"], rec)
    for row in outs["items"]:
        if row["job_id"] not in raw:
            continue
        files = {}
        for hid, data in raw[row["job_id"]].items():
            p = out / "outputs" / row["job_id"] / f"{hid}.safetensors"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
            files[hid] = {"file": str(p.relative_to(out)), "sha256": _sha(data)}
        row["outputs"] = files
    (out / "outputs").mkdir(parents=True, exist_ok=True)
    (out / "outputs" / "index.json").write_text(json.dumps(outs, indent=1) + "\n")
    return outs



# ---------------------------------------------------------------- step 4: verifier
def _value(path: Path, job_id: str, hid: str):
    v, _ = handoff.decode(path.read_bytes(), job_id, hid)
    return v


def verify(src: Path, prov: Path, ref: Path, out: Path, checks: dict) -> dict:
    """Label-free: reads the committed inputs index (for the node types), the provider's output index and
    files, and the reference re-execution. Never opens labels.jsonl or the provider's manifest."""
    index = json.loads((src / "inputs" / "index.json").read_text())
    by_jid = {it["job_id"]: it for it in index["items"]}
    pi = {r["job_id"]: r for r in json.loads((prov / "outputs" / "index.json").read_text())["items"]}
    ri = {r["job_id"]: r for r in json.loads((ref / "outputs" / "index.json").read_text())["items"]}
    rows = []
    for jid, pr in pi.items():
        it = by_jid[jid]
        row = {"job_id": it["job"], "subjob": it["subjob"], "node": it["sink_type"]}
        rr = ri.get(jid)
        if rr is None or "outputs" not in rr:
            row.update(verdict="inconclusive", reason="no reference re-execution")
        elif "outputs" not in pr or not pr["outputs"]:
            row.update(verdict="fail", reason="provider committed no output")
        else:
            results = []
            for hid, rf in rr["outputs"].items():
                pf = pr["outputs"].get(hid)
                if pf is None:
                    results.append({"hid": hid, "passed": False, "reason": "missing output"})
                    continue
                try:
                    pv = _value(prov / pf["file"], jid, hid)
                except handoff.HandoffRejected as e:
                    results.append({"hid": hid, "passed": False, "reason": f"rejected: {e}"})
                    continue
                rv = _value(ref / rf["file"], jid, hid)
                t = it["sink_type"]
                if not isinstance(rv, dict) and not hasattr(rv, "shape") and not isinstance(rv, list):
                    continue   # KSamplerTrajectory's STRING output (trajectory reference): not a checked tensor
                if t in SAMPLERS:
                    # same-class verifier: exact on the output latent (freeze: KSampler exact)
                    r = checks["KSampler"].run([pv["samples"]], [rv["samples"]])
                else:
                    r = check_node(t, checks, pv, rv)
                results.append({"hid": hid, "passed": r.passed, "mode": r.mode, "metric": r.metric,
                                "score": r.score, "threshold": r.threshold, "reason": r.reason})
            if any(x["passed"] is False for x in results):
                v = "fail"
            elif results and all(x["passed"] is True for x in results):
                v = "pass"
            else:
                v = "inconclusive"
            row.update(verdict=v, checks=results)
        rows.append(row)
        print(f"verify {jid} {row['verdict']}", flush=True)
    rows.sort(key=lambda r: (r["job_id"], r["subjob"]))
    (out / "verdicts.jsonl").write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    return {"n": len(rows), "fail": sum(r["verdict"] == "fail" for r in rows),
            "pass": sum(r["verdict"] == "pass" for r in rows),
            "inconclusive": sum(r["verdict"] == "inconclusive" for r in rows)}


# ---------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("inputs", "provide", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--name", required=True)
        p.add_argument("--device", required=True)
    for name in ("inputs", "provide"):
        sub.choices[name].add_argument("--worker", required=True)
        sub.choices[name].add_argument("--handoff", required=True)
        sub.choices[name].add_argument("--units", default="", help="comma-separated unit keys, e.g. 6,8,21+3")
    p = sub.choices["inputs"]
    p.add_argument("--workflow", required=True, choices=workloads.WORKFLOW_IDS)
    p.add_argument("--limit", type=int, default=20)
    p.add_argument("--seed", type=int, default=0)
    p.add_argument("--whole", action="store_true")
    p.add_argument("--split", default="test", choices=sorted(PROMPT_SETS), help="confirm: the confirmatory split (jobs W1-c000…)")
    p = sub.choices["provide"]
    p.add_argument("--inputs-run", required=True)
    p.add_argument("--attack", default="none", choices=("none",) + attacks.ATTACKS)
    p.add_argument("--variant", default=None)
    p.add_argument("--role", default="provider", choices=("provider", "verifier"))
    p.add_argument("--seed", type=int, default=20261201)
    p = sub.choices["verify"]
    p.add_argument("--inputs-run", required=True)
    p.add_argument("--provider-run", required=True)
    p.add_argument("--reference-run", required=True)
    p = sub.add_parser("join-labels")
    p.add_argument("--provider-run", required=True)
    p.add_argument("--verify-run", required=True)
    a = ap.parse_args(argv)
    fz = _freeze()   # refuses a file that is not the frozen one
    units = {u for u in getattr(a, "units", "").split(",") if u}
    if a.cmd == "join-labels":
        src, dst = paths.RUNS / a.provider_run / "labels.jsonl", paths.RUNS / a.verify_run / "labels.jsonl"
        dst.write_text(src.read_text() if src.exists() else "")
        print(dst)
        return 0
    common = dict(device=a.device, freeze_sha256=FREEZE_SHA256)
    if a.cmd == "inputs":
        prompts = _prompts(a.limit, a.split)
        pf = PROMPT_SETS[a.split]
        f = manifest.daps_fields(policy="none", policy_params={"units": sorted(units), "whole": a.whole},
                                 workflow_id=a.workflow, workflow=workloads.template(a.workflow),
                                 checks_freeze=FREEZE, evidence_level="testbed")
        d, m = manifest.start(WP, a.name, f"attack study: committed inputs ({a.split} split, post-freeze)", f,
                              prompt_set={"file": pf.name, "sha256": manifest.sha256_file(pf), "n": len(prompts),
                                          "split": a.split}, seed=a.seed, **common)
        c = ComfyClient(a.worker)
        idx = make_inputs(c, a.handoff, a.workflow, prompts, a.seed, d, units, a.whole, "c" if a.split == "confirm" else "p")
        manifest.finish(d, m, {"workflow_id": a.workflow, "items": len(idx["items"]), "index": "inputs/index.json",
                               "split": not a.whole, "freeze_sha256": FREEZE_SHA256})
    elif a.cmd == "provide":
        src = paths.RUNS / a.inputs_run
        im = json.loads((src / "manifest.json").read_text())
        attack = None if a.attack == "none" else a.attack
        f = manifest.daps_fields(policy="none", policy_params={"units": sorted(units), "variant": a.variant},
                                 workflow_id=im["workflow_id"], workflow_sha256=im["workflow_sha256"],
                                 checks_freeze=FREEZE, evidence_level="testbed", attack=attack)
        purpose = ("attack study: verifier re-execution" if a.role == "verifier"
                   else f"attack study: provider ({a.attack}{' ' + a.variant if a.variant else ''})")
        d, m = manifest.start(WP, a.name, purpose, f, inputs_run=a.inputs_run, role=a.role,
                              inputs_index_sha256=manifest.sha256_file(src / "inputs" / "index.json"),
                              worker_flags=attacks.AD9_FLAGS.get(a.variant or "", []) if a.attack == "AD9" else [],
                              **common)
        c = ComfyClient(a.worker)
        o = provide(c, a.handoff, src, d, a.attack, a.variant, units, a.seed)
        manifest.finish(d, m, {"workflow_id": im["workflow_id"], "items": len(o["items"]),
                               "errors": sum(1 for i in o["items"] if "error" in i), "role": a.role,
                               "split": not json.loads((src / "inputs" / "index.json").read_text()).get("whole", False),
                               "freeze_sha256": FREEZE_SHA256})
    else:
        src, prov, ref = (paths.RUNS / x for x in (a.inputs_run, a.provider_run, a.reference_run))
        im = json.loads((src / "manifest.json").read_text())
        whole = json.loads((src / "inputs" / "index.json").read_text()).get("whole", False)
        f = manifest.daps_fields(policy="none", policy_params={}, workflow_id=im["workflow_id"],
                                 workflow_sha256=im["workflow_sha256"], checks_freeze=FREEZE, evidence_level="testbed")
        d, m = manifest.start(WP, a.name, "attack study: verification at the frozen checks (label-free)", f,
                              inputs_run=a.inputs_run, provider_run=a.provider_run, reference_run=a.reference_run,
                              **common)
        s = verify(src, prov, ref, d, checks_from_freeze(fz))
        manifest.finish(d, m, {"workflow_id": im["workflow_id"], "split": not whole, "freeze_sha256": FREEZE_SHA256,
                               "verdicts": "verdicts.jsonl", **s})
    print("run:", d)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
