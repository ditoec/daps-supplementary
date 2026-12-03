#!/usr/bin/env python3
"""Testbed driver (runbook 6.4, 8.1): run a grid of cells on real DAPS workers through the coordinator,
one run folder per cell (evidence level ``testbed``), in the same format the simulator writes, so
``daps.analysis.simval`` and the main analyses can pair them.

    python tools/testbed_run.py --grid grid.json --workers workers.json --profiles profiles.json \
        --verification verification.json --links experiments/configs/links_measured.json \
        --prompts prompts_cal.txt --reps 4 --seed 11 --wp wpD2 [--freeze freeze_wpD.json] \
        [--only CELL ...] [--dry-run]

``grid.json``: ``{"cells": [{"name": "w1-d-home", "workflow": "W1", "policy": "D", "link_profile":
"home100m40ms" | "fabric", "reps": 4 (optional), "mem_cap_gb": 32 (optional)}, ...]}``.

``workers.json`` (kept OUT of the repository: it holds internal addresses): ``{"workers": [{"id": "spark3",
"owner": "o3", "device": "spark", "mem_cap_gb": 32, "url": "http://<ip>:47130", "handoff": "<ip>:47103",
"shaped": {"home100m40ms": "<ip>:47110"}}, ...], "verifier": {"id": "vfy", "owner": "ov", "device": "spark"}}``.
Rented pods as workers (gap E5): ``"url": "http://<pod-ip>:<port>/t/<token>"``, ``"handoff":
"<pod-ip>:<port>/t/<token>"``; the Sparks then carry ``"public": false, "net": "sparks"`` so that the pods'
hand-offs to them are relayed by the coordinator (pods cannot reach the Sparks).
Workers are started by ``tools/worker_smoke.py serve`` (host network, ``--shape`` for the shaped ports).

Per cell: every worker is emptied (``/free``: models unloaded, caches cleared) so a cell starts cold, as a
simulator run does; then ``--reps`` requests from the seeded trace (:mod:`daps.loadgen`, same seed as the
simulator config; prompts from ``--prompts``) run one after another (closed loop: no queueing, matching a
simulator run at a low arrival rate). Latency = coordinator ``job_received`` to ``job_done``. Inbound
hand-offs go through the worker's shaper port when the cell's link profile is not ``fabric``.
``summary.json`` has ``requests[{id, workflow, latency, K, status, est_makespan_s}]``.

Open loop (H2b, runbook 8.4): a cell with ``"arrival_rate": r`` (requests per second) submits every request of the
seeded Poisson trace at its own arrival time, in its own thread, whether or not earlier ones have finished, so
requests queue on the workers. Latency is then arrival to ``job_done`` (queueing included). The coordinator is a
:class:`LiveCoordinator`: before each placement it holds the providers' expected busy times and resident models from
the jobs already placed, so P1's "least loaded" and D's residency and finish-time terms see the queue (the
simulator does the same, ``daps.sim.engine``). ``"warmup": n`` marks the first n requests; they run but are left out
of the summary statistics. ``"latency_bound_s": b`` adds the share of measured requests done within b seconds.

Splits: the test (and confirmatory) prompt files are refused unless ``--freeze`` names the G-D2 freeze file,
whose sha256 is then recorded in every manifest (``checks_freeze_sha256``, ``freeze_sha256``).
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "artifact" / "code")]

from daps import loadgen, manifest, policies, workloads  # noqa: E402
from daps.partition import lru_load  # noqa: E402
from daps.comfyclient import ComfyClient  # noqa: E402
from daps.coordinator import Coordinator, Refused, Worker  # noqa: E402
from daps.model import Links, Profiles, Provider, State, VerificationConfig  # noqa: E402
from orchestrator.events import EventLog  # noqa: E402


def read_prompts(path: Path) -> list[str]:
    out = []
    for line in path.read_text().splitlines():
        if line.strip():
            out.append(line.split("\t", 1)[1] if "\t" in line else line)
    return out


def guard_split(prompts: Path, freeze: Path | None) -> None:
    n = prompts.name.lower()
    if ("test" in n or "confirm" in n) and freeze is None:
        raise SystemExit("the test/confirmatory split needs --freeze (G-D2 freeze file) before it is used")


RECLAIM_NODES = {"W4": {"mid-sampler": "3", "mid-VAE": "8", "mid-upscale": "26"}}   # freeze wpD3 reclaim points


def _ancestors(wf: dict, nid: str) -> set[str]:
    seen, todo = set(), [nid]
    while todo:
        for v in wf[todo.pop()]["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and str(v[0]) in wf and str(v[0]) not in seen:
                seen.add(str(v[0]))
                todo.append(str(v[0]))
    return seen


def _exec_s(prof: dict, workflow: str, nid: str, device: str = "spark") -> float:
    """Profiled warm time of the unit keyed by ``nid`` (0 for a node folded into another node's unit)."""
    e = prof["nodes"].get(f"{workflow}/{nid}", {}).get(device)
    return float(e.get("exec_s", 0.0)) if e else 0.0


class ReclaimAt:
    """Owner reclaim at a fixed point of a request (runbook 6.2 reclaim block): when the sub-job holding the
    target node is first dispatched, a timer fires after (profiled time of the target's ancestors inside that
    sub-job + half the target's own time) and calls ``Coordinator.reclaim`` on its provider; the provider is
    released again when the request ends. The coordinator then interrupts and frees the worker and re-places
    the sub-job (its events: ``reclaimed``, ``subjob_dispatched`` with ``replacement_delay_s``)."""

    def __init__(self, co, point: str, workflow: str, prof: dict):
        import threading

        self.co, self.point, self.wf_id, self.prof = co, point, workflow, prof
        self.target = RECLAIM_NODES[workflow][point]
        self.lock, self.timer, self.fired, self.job, self.wf, self.info = threading.Lock(), None, None, None, None, {}
        orig = co._emit

        def emit(event, **f):
            out = orig(event, **f)
            if event == "subjob_dispatched" and f.get("job_id") == self.job and self.timer is None:
                self._arm(f["subjob"], f["provider"])
            return out
        co._emit = emit

    def begin(self, job_id: str, wf: dict):
        self.job, self.wf, self.timer, self.fired, self.info = job_id, wf, None, None, {}

    def _arm(self, sid: str, provider: str):
        import threading

        rec = self.co.jobs.get(self.job)
        sj = next((x for x in rec.plan.subjobs if x.id == sid), None) if rec and rec.plan else None
        if sj is None or self.target not in sj.nodes:
            return
        anc = _ancestors(self.wf, self.target) & set(sj.nodes)
        off = sum(_exec_s(self.prof, self.wf_id, n) for n in anc) + 0.5 * _exec_s(self.prof, self.wf_id, self.target)
        self.info = {"subjob": sid, "provider": provider, "offset_s": off, "subjob_nodes": list(sj.nodes)}

        def fire():
            self.fired = provider
            self.info["time_to_yield_s"] = self.co.reclaim(provider, source=f"point:{self.point}")
        self.timer = threading.Timer(off, fire)
        self.timer.start()

    def end(self) -> dict:
        if self.timer is not None:
            self.timer.cancel()
        if self.fired:
            self.co.release_owner(self.fired)
        self.info["fired"] = bool(self.fired)
        return dict(self.info)


class LiveCoordinator(Coordinator):
    """Coordinator for open-loop cells: placements see the work already placed (busy times, resident models).

    The frozen policies are unchanged; only the state they are given is kept current. A provider's busy time is
    the latest estimated finish of its placed sub-jobs, reset to now when its last running sub-job completes; its
    resident models follow the same LRU rule as the policies' estimator and the simulator (``lru_load``)."""

    def __init__(self, *args, **kw):
        import threading
        super().__init__(*args, **kw)
        self._lk = threading.Lock()

    def submit(self, job_id, workflow, workflow_id=None):
        with self._lk:
            self.state.now = time.monotonic()
            rec = super().submit(job_id, workflow, workflow_id)
            prof = self.state.profiles
            for sj in sorted(rec.plan.subjobs, key=lambda x: x.start):
                pv = self.W[sj.provider].provider
                self.state.busy_until[sj.provider] = max(self.state.free_at(sj.provider), sj.finish)
                res = self.state.resident_of(sj.provider)
                for n in [x for x in rec.dag.topo_order() if x in sj.nodes]:
                    need = {f: prof.model_gb(f) for _, f in rec.dag.model_files_of(n)}
                    lru_load(res, need, prof.act_gb(rec.dag, n, pv.device), pv.mem_cap_gb)
            return rec

    def _poll(self, rec, sid):
        super()._poll(rec, sid)
        r = rec.subs[sid]
        if r.state == "done":
            with self._lk:
                still = any(x.provider == r.provider and x.state in ("waiting", "running")
                            for j in self.jobs.values() for x in j.subs.values())
                if not still:
                    self.state.busy_until[r.provider] = time.monotonic()


def _open_loop(co, cell: dict, trace: list[dict]) -> list[dict]:
    """Submit each request at its arrival time (seconds after the cell starts), one thread per request."""
    import threading
    rows: list[dict | None] = [None] * len(trace)
    t0 = time.monotonic()

    def one(i: int, r: dict):
        wf = workloads.instantiate(cell["workflow"], r["prompts"], r["seed"] % (2**31), r["job_id"])
        arr = t0 + r["t"]
        try:
            rec = co.run_job(r["job_id"], wf, cell["workflow"])
            done = time.monotonic()
            rows[i] = {"id": r["job_id"], "workflow": cell["workflow"], "status": rec.status, "arrival_s": r["t"],
                       "latency": done - arr if rec.status == "done" else None, "K": rec.plan.K,
                       "est_makespan_s": rec.plan.makespan, "assign": {sj.id: sj.provider for sj in rec.plan.subjobs}}
        except Refused as e:
            rows[i] = {"id": r["job_id"], "workflow": cell["workflow"], "status": "refused", "arrival_s": r["t"],
                       "latency": None, "error": str(e)[:300]}
        except Exception as e:  # noqa: BLE001  (one failed request must not stop the cell)
            rows[i] = {"id": r["job_id"], "workflow": cell["workflow"], "status": "error", "arrival_s": r["t"],
                       "latency": None, "error": f"{type(e).__name__}: {e}"[:300]}
        print(cell["name"], rows[i]["id"], rows[i]["status"], rows[i].get("latency"), rows[i].get("K"), flush=True)

    th = []
    for i, r in enumerate(trace):
        wait = t0 + r["t"] - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        t = threading.Thread(target=one, args=(i, r), daemon=True)
        t.start()
        th.append(t)
    for t in th:
        t.join()
    return [x for x in rows if x is not None]


def run_cell(cell: dict, a, wcfg: dict, prof_path: Path, vc_path: Path, prompts: list[str]) -> Path:
    lp = cell["link_profile"]
    cap = float(cell.get("mem_cap_gb", a.cap))
    provs, workers = [], []
    for w in wcfg["workers"]:
        p = Provider(w["id"], w["owner"], w["device"], cap, link=None if lp == "fabric" else lp)
        provs.append(p)
        hand = w["handoff"] if lp == "fabric" else w["shaped"][lp]
        # opt-in (gap E5, rented pods next to the Sparks): "public": false + "net" make the coordinator relay
        # hand-offs a sender cannot push itself; absent keys keep the original direct pushes
        workers.append(Worker(p, w["url"], hand, **{k: w[k] for k in ("public", "net") if k in w}))
    v = wcfg.get("verifier")   # optional verify-only provider (planning only: the coordinator never contacts it)
    vps = [Provider(v["id"], v["owner"], v["device"], cap, link=None if lp == "fabric" else lp, can_provide=False)] \
        if v else []
    for vp in vps:
        workers.append(Worker(vp, "http://127.0.0.1:9", "127.0.0.1:9"))
    links = Links.from_measured(a.links, access={p.id: p.link for p in provs}) if lp == "fabric" \
        else Links(access={p.id: lp for p in provs + vps})
    state = State(Profiles.load(prof_path), links, VerificationConfig.load(vc_path))
    reps = int(cell.get("reps", a.reps))
    open_loop = "arrival_rate" in cell
    rate = float(cell["arrival_rate"]) if open_loop else a.arrival_rate
    horizon = max(a.horizon_s, 20 * reps / rate) if open_loop else a.horizon_s
    trace = loadgen.generate(int(cell.get("trace_seed", a.seed)), rate, horizon, {cell["workflow"]: 1}, prompts)[:reps]
    if open_loop and len(trace) < reps:
        raise SystemExit(f"{cell['name']}: the trace has {len(trace)} arrivals, fewer than {reps}")
    fields = manifest.daps_fields(
        policy=cell["policy"], policy_params={}, workflow_id=cell["workflow"],
        workflow=workloads.template(cell["workflow"]), profiles=prof_path,
        links=a.links if lp == "fabric" else None,
        link_profile={p.id: (lp if lp != "fabric" else "fabric") for p in provs},
        mem_cap_gb={p.id: cap for p in provs}, arrival_rate=rate if open_loop else 0.0, verification_config=vc_path,
        checks_freeze=a.freeze, evidence_level="testbed")
    d, m = manifest.start(a.wp, cell["name"], f"testbed cell {cell['name']}: {cell['workflow']}, policy "
                          f"{cell['policy']}, links {lp}, {reps} requests "
                          f"({'open loop, ' + format(rate, 'g') + ' req/s' if open_loop else 'closed loop'})", fields,
                          prompt_set={"file": a.prompts.name, "sha256": manifest.sha256_file(a.prompts)},
                          seed=a.seed, freeze_sha256=manifest.sha256_file(a.freeze) if a.freeze else None,
                          cell=cell, grid={"file": a.grid.name, "sha256": manifest.sha256_file(a.grid),
                                           "shuffle_seed": a.shuffle_seed})
    loadgen.write(trace, d / "request_trace.json")
    m["request_trace_sha256"] = manifest.sha256_file(d / "request_trace.json")
    for w in workers[:len(provs)]:
        try:
            ComfyClient(w.url).free()
        except Exception as e:  # noqa: BLE001
            print("free failed", w.provider.id, e, flush=True)
    time.sleep(2)
    log = EventLog(d / "events.jsonl")
    co = (LiveCoordinator if open_loop else Coordinator)(workers, policies.get(cell["policy"]), state, log=log,
                                                        poll_s=0.05, job_timeout_s=a.job_timeout_s)
    rc = ReclaimAt(co, cell["reclaim_point"], cell["workflow"], json.loads(prof_path.read_text())) \
        if cell.get("reclaim_point") else None
    rows = _open_loop(co, cell, trace) if open_loop else []
    for r in ([] if open_loop else trace):
        wf = workloads.instantiate(cell["workflow"], r["prompts"], r["seed"] % (2**31), r["job_id"])
        t0 = time.monotonic()
        if rc:
            rc.begin(r["job_id"], wf)
        try:
            rec = co.run_job(r["job_id"], wf, cell["workflow"])
            rows.append({"id": r["job_id"], "workflow": cell["workflow"], "status": rec.status,
                         "latency": time.monotonic() - t0 if rec.status == "done" else None,
                         "K": rec.plan.K, "est_makespan_s": rec.plan.makespan,
                         "assign": {sj.id: sj.provider for sj in rec.plan.subjobs}})
        except Refused as e:
            rows.append({"id": r["job_id"], "workflow": cell["workflow"], "status": "refused", "latency": None,
                         "error": str(e)[:300]})
        if rc:
            rows[-1]["reclaim"] = rc.end()
        print(cell["name"], rows[-1]["id"], rows[-1]["status"], rows[-1].get("latency"), rows[-1].get("K"), flush=True)
    wu = int(cell.get("warmup", 0))
    for i, x in enumerate(rows):
        x["warmup"] = i < wu
    meas = [x for x in rows if not x["warmup"]]
    lat = [x["latency"] for x in meas if x["latency"] is not None]
    bound = cell.get("latency_bound_s")
    summary = {"run_id": m["run_id"], "policy": cell["policy"], "workflow": cell["workflow"], "link_profile": lp,
               "evidence_level": "testbed", "requests": rows, "n": len(meas), "n_done": len(lat), "warmup": wu,
               "latency_median_s": statistics.median(lat) if lat else None, "closed_loop": not open_loop,
               "arrival_rate": rate if open_loop else None, "latency_bound_s": bound,
               "served_within_bound": (sum(1 for x in lat if x <= bound) if bound is not None else None),
               "reclaim_point": cell.get("reclaim_point"), "mem_cap_gb": cap}
    manifest.finish(d, m, summary)
    return d


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--grid", required=True, type=Path)
    ap.add_argument("--workers", required=True, type=Path)
    ap.add_argument("--profiles", required=True, type=Path)
    ap.add_argument("--verification", required=True, type=Path)
    ap.add_argument("--links", type=Path, default=HERE / "experiments" / "configs" / "links_measured.json")
    ap.add_argument("--prompts", required=True, type=Path)
    ap.add_argument("--reps", type=int, default=4)
    ap.add_argument("--cap", type=float, default=32.0)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--arrival-rate", type=float, default=0.002, help="only to draw the trace (as the simulator config)")
    ap.add_argument("--horizon-s", type=float, default=20000.0)
    ap.add_argument("--job-timeout-s", type=float, default=1800.0)
    ap.add_argument("--wp", default="wpD2")
    ap.add_argument("--freeze", type=Path, default=None, help="G-D2 freeze file (required for the test split)")
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--shuffle-seed", type=int, default=None,
                    help="run the cells in a random order drawn with this seed (freeze: randomized within blocks)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    guard_split(a.prompts, a.freeze)
    grid = json.loads(a.grid.read_text())["cells"]
    if a.only:
        grid = [c for c in grid if c["name"] in a.only]
    if a.shuffle_seed is not None:
        import random
        random.Random(a.shuffle_seed).shuffle(grid)
        print("order:", [c["name"] for c in grid], flush=True)
    wcfg = json.loads(a.workers.read_text())
    prompts = read_prompts(a.prompts)
    if a.dry_run:
        for c in grid:
            print("cell", c)
        return 0
    done = []
    for c in grid:
        d = run_cell(c, a, wcfg, a.profiles, a.verification, prompts)
        done.append(d.name)
        print("run:", d, flush=True)
    print(json.dumps({"runs": done}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
