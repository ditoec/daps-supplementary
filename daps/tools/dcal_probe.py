#!/usr/bin/env python3
"""Measure and fit the parameters of D-cal (gap H2-ext, post-freeze). Nothing here is typed in or assumed.

    # on the pool, before the grid (a live worker and a peer's hand-off server):
    python tools/dcal_probe.py measure --worker http://<ip>:47130 --own-handoff <ip>:47103 \
        --peer <peer-ip>:47103 --label a --out measure-a.json [--n 20]
    # offline: parameters of D-cal from the measurements and the link probe of the same pair
    python tools/dcal_probe.py fit --measure measure-a.json [measure-b.json ...] --links links_h2.json \
        --a podA --b podB --out dcal_params.json

``measure`` runs two micro-benchmarks through the same code paths the coordinator uses:

* **sub-job overhead** (``sj``): the trivial placement unit of W2 (EmptyLatentImage and its hand-off send) is
  submitted ``--n`` times to the worker (a new job id each time, so the send always runs). Per repetition the
  client-clock wall time (submit until the history is complete, polled every ``--poll-s`` = the coordinator's
  0.05 s) minus the time ComfyUI reports for the execution. That difference is what a sub-job costs beyond its
  profiled execution time (prompt submission, queueing, history polling, output bookkeeping).
* **hand-off push** (``push``): encode a LATENT of ``--sizes-mb`` bytes and PUT it to the peer's hand-off server
  (``daps.handoff.push``: the call a worker makes to hand a tensor to its successor), ``--n`` times per size.

``fit`` turns them into ``dcal_params.json``:

* ``o_sj_s`` = median over repetitions of wall - exec (>= 0);
* ``o_ho_s`` = median over sizes of ``max(0, median push time - (RTT / 2 + bytes / goodput))``, the part of a
  hand-off that D's transfer term (half an RTT and the measured goodput of the pair) does not explain;
* ``n_rtt`` stays at D's 0.5: with one RTT regime on the pool the number of round trips is not identifiable, and
  at the RTT of a private network the term is negligible anyway (stated in the file).
The file records every raw median it used, the links file's sha256 and the measurement files' names.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "artifact" / "code")]

MB = 1_000_000


def _trivial_unit(dag):
    """The placement unit of the cheapest class (EmptyLatentImage): no model, no GPU work."""
    from daps.partition import placement_units
    for u in placement_units(dag):
        if all(dag.nodes[n].class_type in ("EmptyLatentImage", "EmptySD3LatentImage") for n in u):
            return u
    raise SystemExit("no trivial unit in the workflow")


def measure_sj(worker: str, own_handoff: str, n: int, poll_s: float, workflow: str = "W2") -> dict:
    from daps import workloads
    from daps.comfyclient import ComfyClient
    from daps.profile import _seconds, profiling_workflows
    client = ComfyClient(worker)
    dag = workloads.load(workflow)
    unit = frozenset(_trivial_unit(dag))
    walls, execs = [], []
    for i in range(n + 2):                       # two warm-up repetitions are dropped
        _, target = profiling_workflows(dag, unit, f"dcal{int(time.time())}x{i}", own_handoff)
        t0 = time.monotonic()
        h = client.wait(client.submit(target), timeout_s=120, poll_s=poll_s)
        t1 = time.monotonic()
        if not ComfyClient.ok(h):
            raise SystemExit(f"trivial sub-job failed: {h.get('status')}")
        if i >= 2:
            walls.append(t1 - t0)
            execs.append(_seconds(h, t1 - t0))
    return {"unit": sorted(unit), "workflow": workflow, "n": len(walls), "wall_s": walls, "exec_s": execs,
            "poll_s": poll_s}


def measure_push(peer: str, sizes_mb: list[float], n: int) -> dict:
    import torch

    from daps import handoff
    out = {}
    for mb in sizes_mb:
        elems = max(4, int(mb * MB / 4))
        w = max(1, int(round((elems / 4) ** 0.5)))
        t = torch.randn(1, 4, w, max(1, elems // (4 * w)))
        times, nbytes = [], 0
        for i in range(n + 1):                    # first push is a warm-up (connection, allocator)
            h = handoff.encode(f"dcal{int(time.time())}", f"probe.{mb}.{i}", "LATENT", {"samples": t})
            nbytes = h.size
            t0 = time.monotonic()
            handoff.push(peer, h)
            t1 = time.monotonic()
            if i:
                times.append(t1 - t0)
        out[str(mb)] = {"bytes": nbytes, "times_s": times}
    return out


def cmd_measure(a) -> int:
    res = {"label": a.label, "utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "sj": measure_sj(a.worker, a.own_handoff, a.n, a.poll_s),
           "push": measure_push(a.peer, [float(x) for x in a.sizes_mb.split(",")], a.n)}
    a.out.write_text(json.dumps(res, indent=1))
    print(a.out)
    return 0


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def fit(measures: list[dict], links: dict, a: str, b: str, size_key: str = "50MB") -> dict:
    """Pure function of the measurements and the link probe (unit-tested)."""
    sj = [w - e for m in measures for w, e in zip(m["sj"]["wall_s"], m["sj"]["exec_s"])]
    o_sj = max(0.0, statistics.median(sj))
    pair = links["pairs"].get(f"{a}|{b}") or links["pairs"].get(f"{b}|{a}")
    if pair is None:
        raise SystemExit(f"no link measurement for {a}|{b}")
    g = pair["goodput"][size_key]
    mbps = (g["up_mbps"]["median"] + g["down_mbps"]["median"]) / 2
    rtt_ms = pair["rtt_ms"]["median"]
    per_size, resid = {}, []
    for m in measures:
        for mb, d in m["push"].items():
            med = statistics.median(d["times_s"])
            pred = rtt_ms / 2000.0 + d["bytes"] * 8 / (mbps * 1e6)
            per_size.setdefault(mb, []).append({"median_s": med, "pred_d_s": pred, "bytes": d["bytes"]})
            resid.append(med - pred)
    o_ho = max(0.0, statistics.median(resid))
    return {"schema": "daps.dcal_params/v1",
            "params": {"o_sj_s": o_sj, "o_ho_s": o_ho, "n_rtt": 0.5},
            "note": "Measured on the H2-extension pool before the grid. o_sj_s: median (wall - exec) of the trivial "
                    "sub-job; o_ho_s: median over sizes of (push time - D's transfer term at the measured pair "
                    "RTT and goodput); n_rtt kept at D's 0.5 (one RTT regime: not identifiable).",
            "inputs": {"sj_reps": len(sj), "sj_wall_minus_exec_median_s": statistics.median(sj),
                       "sj_poll_s": [m["sj"]["poll_s"] for m in measures],
                       "link_pair": f"{a}|{b}", "link_rtt_ms": rtt_ms, "link_goodput_mbps": mbps,
                       "push_per_size": per_size, "push_residual_median_s": statistics.median(resid),
                       "push_residual_min_s": min(resid), "push_residual_max_s": max(resid),
                       "measure_labels": [m.get("label") for m in measures]}}


def cmd_fit(a) -> int:
    measures = [json.loads(p.read_text()) for p in a.measure]
    out = fit(measures, json.loads(a.links.read_text()), a.a, a.b)
    out["inputs"]["links_sha256"] = _sha(a.links)
    out["inputs"]["measure_files"] = [p.name for p in a.measure]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["params"]))
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("measure")
    p.add_argument("--worker", required=True, help="the worker's allowlist proxy URL (http://ip:47130)")
    p.add_argument("--own-handoff", required=True, help="the same worker's hand-off server (ip:47103)")
    p.add_argument("--peer", required=True, help="a peer worker's hand-off server (ip:47103)")
    p.add_argument("--label", required=True)
    p.add_argument("--n", type=int, default=20)
    p.add_argument("--poll-s", type=float, default=0.05)
    p.add_argument("--sizes-mb", default="0.26,1.5,12.6")
    p.add_argument("--out", type=Path, required=True)
    p = sub.add_parser("fit")
    p.add_argument("--measure", type=Path, nargs="+", required=True)
    p.add_argument("--links", type=Path, required=True)
    p.add_argument("--a", required=True)
    p.add_argument("--b", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    return cmd_measure(a) if a.cmd == "measure" else cmd_fit(a)


if __name__ == "__main__":
    raise SystemExit(main())
