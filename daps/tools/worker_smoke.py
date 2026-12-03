#!/usr/bin/env python3
"""Start DAPS ComfyUI workers inside ONE research container, on loopback only, and run a check.

Runs inside the ESJ image (``esj-research:main``) under ``tools/spark_run.py``, with the DAPS
workspace at ``/opt/esj/code/daps-ws`` and ``PYTHONPATH`` pointing at ``daps`` and
``artifact/code``. Every port is bound to 127.0.0.1 inside the container's own network namespace
(no published ports), so nothing is reachable from the host or the cluster; this needs no port
range from the Spark admin. Ports 47101-47103 are used inside the container only.

Modes:
  it   two workers (A, B) + B's hand-off server, then ``pytest tests/integration -m integration``
       (runbook 3.1/3.2 GPU acceptance, SD1.5 at 512²);
  exec one worker + its hand-off server, then run the command after ``--`` with ``{WORKER}`` and
       ``{HANDOFF}`` replaced by their loopback addresses (for example ``python -m daps.hv ...``);
  share  L1-S honest variation under GPU sharing (runbook 6.3 last item, paper D1.3): W1 jobs on the
       first ``--n`` prompts of ``--prompts`` (seed 0) in mode ``--share-mode`` M0 / M1 (``--slots``
       worker processes on this GPU, jobs run concurrently) / M3 (one worker, batches of ``--slots``
       jobs that differ only in seed; element 0 has job i's own seed and noise). Per job it records the
       image sha256 and a tensor-only hash of the trajectory (element 0 for M3), for comparison with M0;
  serve  one worker for a multi-Spark testbed (host network, ``DAPS_DOCKER_NETWORK=host``): ComfyUI on
       loopback, its allowlist proxy (``daps.workerproxy``) on ``--bind``:47130 and its hand-off server on
       ``--bind``:47103 (an internal fabric address, given on the command line only); with ``--shape PROFILE``
       a ``tools/shaper.py`` forwarder on ``--bind``:47110 shapes inbound hand-offs. Runs until the file
       ``<run>/STOP`` appears or ``--hours`` pass; writes ``<run>/READY`` when it answers;
  cmd  no worker: run the command after ``--`` (the testbed coordinator, ``tools/testbed_run.py``);
  w1   one worker, one W1 image (SDXL base, 1024², 30 steps Euler) on a calibration prompt
       (wpD0 acceptance "one W1 image through a worker on every Spark").

In mode ``it`` workers also run with ``--cache-none`` (a cached prompt would compare an image
with itself). Workers run with ``--disable-metadata`` so that PNG bytes depend on pixels only (the bit-identity
tests compare file hashes; the workflows of a whole and a cut run differ).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

WS = Path(os.environ.get("DAPS_WS", "/opt/esj/code/daps-ws"))
COMFY = Path(os.environ.get("TRAJVER_COMFYUI", "/opt/esj/ComfyUI"))
BIND = "127.0.0.1"
EXTRA_FLAGS: list[str] = []   # --comfy-flag: extra ComfyUI flags for every worker (e.g. AD9 low-precision switches)
GIB = 1024 ** 3


def install_inputs() -> None:
    """Fixed workflow inputs (W4's control image) into ComfyUI's input/, checked against their sha256."""
    cdir = WS / "daps" / "experiments" / "configs" / "control"
    meta = json.loads((cdir / "control_input.json").read_text())
    src = cdir / meta["file"]
    if hashlib.sha256(src.read_bytes()).hexdigest() != meta["sha256"]:
        raise SystemExit(f"{src} does not match its committed sha256")
    (COMFY / "input").mkdir(exist_ok=True)
    (COMFY / "input" / meta["file"]).write_bytes(src.read_bytes())


def install_nodes() -> None:
    cn = COMFY / "custom_nodes"
    for name, src in (("comfyui_daps", WS / "daps" / "comfyui_daps"),
                      ("comfyui_trajectory", WS / "artifact" / "code" / "comfyui_trajectory")):
        link = cn / name
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(src)


def model_paths(run_dir: Path) -> Path:
    y = run_dir / "extra_model_paths.yaml"
    y.write_text("research:\n  base_path: /models\n  checkpoints: checkpoints\n  loras: loras\n"
                 "  vae: vae\n  controlnet: controlnet\n  upscale_models: upscale_models\n"
                 "  vae_approx: vae_approx\n  text_encoders: text_encoders\n  diffusion_models: diffusion_models\n")
    return y


def device_total_gb() -> float:
    import torch
    return torch.cuda.get_device_properties(0).total_memory / GIB


def start_worker(run_dir: Path, name: str, port: int, cap_gb: float, total_gb: float,
                 cache_none: bool = False) -> tuple[subprocess.Popen, Path]:
    from daps import memcap, netutil
    netutil.check_bind_address(BIND)
    hdir = run_dir / "raw" / f"handoff_{name}"
    out = run_dir / "raw" / f"output_{name}"
    hdir.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, DAPS_MEM_CAP_GB=f"{cap_gb:g}", DAPS_HANDOFF_DIR=str(hdir))
    cmd = [sys.executable, str(COMFY / "main.py"), "--listen", BIND, "--port", str(port),
           "--output-directory", str(out), "--extra-model-paths-config", str(model_paths(run_dir)),
           "--disable-auto-launch", "--disable-metadata", *(["--cache-none"] if cache_none else []),
           *memcap.worker_flags(cap_gb, total_gb), *EXTRA_FLAGS]
    log = open(run_dir / "logs" / f"worker_{name}.log", "w")
    p = subprocess.Popen(cmd, env=env, cwd=str(COMFY), stdout=log, stderr=subprocess.STDOUT)
    (run_dir / "logs" / f"worker_{name}.cmd.json").write_text(json.dumps({"cmd": cmd, "cap_gb": cap_gb}, indent=1))
    return p, hdir


def wait_ready(url: str, proc: subprocess.Popen, timeout_s: float = 600) -> dict:
    from daps.comfyclient import ComfyClient
    end = time.monotonic() + timeout_s
    while time.monotonic() < end:
        if proc.poll() is not None:
            raise SystemExit(f"worker at {url} exited with {proc.returncode}; see logs")
        try:
            return ComfyClient(url).system_stats()
        except Exception:  # noqa: BLE001
            time.sleep(2)
    raise SystemExit(f"worker at {url} not ready in {timeout_s} s")


def calib_prompt() -> tuple[str, str]:
    line = (WS / "artifact" / "experiments" / "configs" / "prompts_cal.txt").read_text().splitlines()[0]
    idx, text = line.split("\t", 1)
    return f"p{int(idx):05d}", text


def mode_it(run_dir: Path, total_gb: float) -> int:
    from daps import handoff
    # --cache-none: every prompt recomputes every node, so the identity checks compare fresh images
    pa, _ = start_worker(run_dir, "A", 47101, 16.0, total_gb, cache_none=True)
    pb, hb = start_worker(run_dir, "B", 47102, 16.0, total_gb, cache_none=True)
    procs = [pa, pb]
    try:
        stats = {k: wait_ready(f"http://{BIND}:{p}", pr) for k, p, pr in (("A", 47101, pa), ("B", 47102, pb))}
        (run_dir / "system_stats.json").write_text(json.dumps(stats, indent=1))
        srv = handoff.Server(handoff.Store(hb / "in"), BIND, 47103, outbox=handoff.Store(hb / "out"))
        srv.start()
        env = dict(os.environ, DAPS_COMFY_A=f"http://{BIND}:47101", DAPS_COMFY_B=f"http://{BIND}:47102",
                   DAPS_HANDOFF_B=f"{BIND}:47103")
        r = subprocess.run([sys.executable, "-m", "pytest", "-v", "-p", "no:cacheprovider", "-m", "integration",
                            "tests/integration", f"--junitxml={run_dir / 'junit.xml'}"],
                           cwd=str(WS / "daps"), env=env)
        srv.stop()
        return r.returncode
    finally:
        for p in procs:
            p.terminate()
        for p in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()


def mode_w1(run_dir: Path, total_gb: float, cap_gb: float) -> int:
    from daps import manifest, workloads
    from daps.comfyclient import ComfyClient
    pid, text = calib_prompt()
    job = f"{run_dir.name}-{pid}_s0"
    wf = workloads.instantiate("W1", text, 0, job)
    fields = manifest.daps_fields(policy="none", policy_params={}, workflow_id="W1", workflow=wf,
                                  mem_cap_gb={"worker": cap_gb}, evidence_level="testbed")
    d, m = manifest.start("wpD0", "w1smoke", "wpD0 acceptance: one W1 image through a DAPS worker",
                          fields, rid=run_dir.name, runs=run_dir.parent,
                          prompt_id=pid, prompt_split="cal", seed=0, device_total_gb=round(total_gb, 2))
    p, _ = start_worker(run_dir, "W", 47101, cap_gb, total_gb)
    try:
        url = f"http://{BIND}:47101"
        stats = wait_ready(url, p)
        c = ComfyClient(url)
        t0 = time.time()
        h = c.wait(c.submit(wf), timeout_s=3600)
        wall = time.time() - t0
        ok = ComfyClient.ok(h)
        summary = {"ok": ok, "status": h.get("status"), "wall_s_not_a_timing_result": round(wall, 1),
                   "system_stats": stats}
        if ok:
            (img,) = ComfyClient.output_images(h)
            data = c.view(img["filename"], img.get("subfolder", ""), img.get("type", "output"))
            (d / "raw" / "w1.png").write_bytes(data)
            summary.update(image_sha256=hashlib.sha256(data).hexdigest(), image_bytes=len(data),
                           trajectory_roots=ComfyClient.trajectory_roots(h, wf))
        manifest.finish(d, m, summary)
        return 0 if ok else 1
    finally:
        p.terminate()
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()


def mode_exec(run_dir: Path, total_gb: float, cap_gb: float, cmd: list[str]) -> int:
    from daps import handoff
    p, hdir = start_worker(run_dir, "W", 47101, cap_gb, total_gb)
    try:
        url = f"http://{BIND}:47101"
        (run_dir / "system_stats.json").write_text(json.dumps(wait_ready(url, p), indent=1))
        srv = handoff.Server(handoff.Store(hdir / "in"), BIND, 47103, outbox=handoff.Store(hdir / "out"))
        srv.start()
        cmd = [c.replace("{WORKER}", url).replace("{HANDOFF}", f"{BIND}:47103") for c in cmd]
        (run_dir / "logs" / "exec.cmd.json").write_text(json.dumps(cmd))
        r = subprocess.run(cmd, cwd=str(WS / "daps"))
        srv.stop()
        return r.returncode
    finally:
        p.terminate()
        try:
            p.wait(timeout=30)
        except subprocess.TimeoutExpired:
            p.kill()


def mode_serve(run_dir: Path, total_gb: float, cap_gb: float, bind: str, hours: float, shapes: list[str],
               token: str | None = None, comfy_port: int = 47101) -> int:
    """``token`` (``--token-file``, gap E5): a worker on a rented pod, reachable from outside the cluster; its
    proxy and hand-off server then answer only requests under ``/t/<token>``. Never used on the Sparks."""
    from daps import handoff, netutil
    from daps.workerproxy import WorkerProxy
    netutil.check_bind_address(bind)
    p, hdir = start_worker(run_dir, "W", comfy_port, cap_gb, total_gb)
    procs = [p]
    try:
        stats = wait_ready(f"http://{BIND}:{comfy_port}", p)
        (run_dir / "system_stats.json").write_text(json.dumps(stats, indent=1))
        srv = handoff.Server(handoff.Store(hdir / "in"), bind, 47103, outbox=handoff.Store(hdir / "out"), token=token)
        srv.start()
        proxy = WorkerProxy(f"http://{BIND}:{comfy_port}", bind, 47130, netutil.DEFAULT_PORT_RANGE, token=token)
        proxy.start()
        for i, prof in enumerate(shapes):   # one shaper per profile, ports 47110, 47111, ...
            log = open(run_dir / "logs" / f"shaper_{prof}.log", "w")
            procs.append(subprocess.Popen([sys.executable, str(WS / "daps" / "tools" / "shaper.py"), "--profile", prof,
                                           "--bind", bind, "--port", str(47110 + i), "--target", f"{bind}:47103"],
                                          stdout=log, stderr=subprocess.STDOUT))
        (run_dir / "READY").write_text(json.dumps({"cap_gb": cap_gb, "shapes": shapes, "token": bool(token),
                                                   "ports": {"proxy": 47130, "handoff": 47103,
                                                             **{s: 47110 + i for i, s in enumerate(shapes)}}}))
        end = time.monotonic() + hours * 3600
        while time.monotonic() < end and not (run_dir / "STOP").exists() and p.poll() is None:
            time.sleep(2)
        proxy.stop()
        srv.stop()
        return 0 if p.poll() is None else 1
    finally:
        for q in procs:
            q.terminate()
        for q in procs:
            try:
                q.wait(timeout=30)
            except subprocess.TimeoutExpired:
                q.kill()


def _traj_hash(path: Path, batch: int) -> tuple[str, int]:
    """sha256 over (name, raw bytes) of every tensor; leading batch dim ``batch`` cut to element 0."""
    from safetensors import safe_open
    h = hashlib.sha256()
    n = 0
    with safe_open(str(path), "pt") as f:
        for name in sorted(f.keys()):
            t = f.get_tensor(name)
            if batch > 1 and t.dim() > 0 and t.shape[0] == batch:
                t = t[0:1]
            import torch
            h.update(name.encode())
            h.update(t.contiguous().view(-1).view(torch.uint8).numpy().tobytes())
            n += 1
    return h.hexdigest(), n


def mode_share(run_dir: Path, total_gb: float, cap_gb: float, share_mode: str, slots: int, n: int,
               prompts_file: Path, freeze: Path | None = None, wp: str = "wpD2") -> int:
    import threading
    from daps import manifest, sharing, workloads
    from daps.comfyclient import ComfyClient
    m = sharing.mode(share_mode, slots)
    if ("test" in prompts_file.name.lower() or "confirm" in prompts_file.name.lower()) and freeze is None:
        raise SystemExit("the test and confirmatory splits need --freeze (the G-D2 freeze file)")
    rows = [x.split("\t", 1) for x in prompts_file.read_text().splitlines() if x.strip()][:n]
    jobs = [(f"p{int(i):05d}_s0", workloads.instantiate("W1", t, 0, f"p{int(i):05d}_s0")) for i, t in rows]
    nproc = slots if m.name == "M1" else 1
    fields = manifest.daps_fields(policy="none", policy_params={"sharing_mode": m.name, "slots": m.slots},
                                  workflow_id="W1", workflow=workloads.template("W1"),
                                  mem_cap_gb={f"slot{i}": cap_gb for i in range(nproc)}, evidence_level="testbed",
                                  checks_freeze=freeze)
    d, man = manifest.start(wp, f"l1s-{m.label.lower()}", "L1-S honest variation of W1 under GPU sharing",
                            fields, rid=run_dir.name, runs=run_dir.parent, sharing=sharing.commitment_meta(m),
                            prompt_set={"file": prompts_file.name, "sha256": manifest.sha256_file(prompts_file),
                                        "n": len(jobs)}, seed=0,
                            freeze_sha256=manifest.sha256_file(freeze) if freeze else None)
    procs = [start_worker(run_dir, f"S{i}", 47101 + i, cap_gb, total_gb) for i in range(nproc)]
    results, lock = [], threading.Lock()
    try:
        urls = [f"http://{BIND}:{47101 + i}" for i in range(nproc)]
        for u, (p, _) in zip(urls, procs):
            wait_ready(u, p)
        if m.name == "M3":
            units = []
            for jid, wf in jobs:
                group = [(f"{jid}-b{b}", workloads.instantiate("W1", wf["6"]["inputs"]["text"], b, jid))
                         for b in range(slots)]
                bwf, meta = sharing.batch_jobs(m, group)
                units.append((jid, bwf))
        else:
            units = list(jobs)
        queue = list(units)

        def work(i):
            c = ComfyClient(urls[i])
            while True:
                with lock:
                    if not queue:
                        return
                    jid, wf = queue.pop(0)
                t0 = time.time()
                try:
                    h = c.wait(c.submit(wf), timeout_s=3600)
                    ok = ComfyClient.ok(h)
                except Exception as e:  # noqa: BLE001
                    h, ok = {"status": str(e)}, False
                row = {"job_id": jid, "slot": i, "ok": ok, "t0": t0, "t1": time.time()}
                if ok:
                    imgs = ComfyClient.output_images(h)
                    data = c.view(imgs[0]["filename"], imgs[0].get("subfolder", ""), imgs[0].get("type", "output"))
                    row.update(n_images=len(imgs), image0_sha256=hashlib.sha256(data).hexdigest())
                    (d / "raw" / "images").mkdir(parents=True, exist_ok=True)
                    (d / "raw" / "images" / f"{jid}.png").write_bytes(data)
                    tdir = run_dir / "raw" / f"output_S{i}" / "trajectories" / f"{jid}-n3"
                    tf = tdir / "trajectory.safetensors"
                    if tf.exists():
                        row["traj0_sha256"], row["traj_tensors"] = _traj_hash(tf, slots if m.name == "M3" else 1)
                else:
                    row["error"] = str(h.get("status"))[:500]
                with lock:
                    results.append(row)

        ts = [threading.Thread(target=work, args=(i,)) for i in range(nproc)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        results.sort(key=lambda r: r["job_id"])
        (d / "jobs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in results))
        okr = [r for r in results if r["ok"]]
        per = slots if m.name == "M3" else 1          # images per job (M3: one batch of `slots` images)
        span = (max(r["t1"] for r in results) - min(r["t0"] for r in results)) if results else None
        lat = sorted(r["t1"] - r["t0"] for r in okr)
        q = (lambda f: lat[min(len(lat) - 1, int(round(f * (len(lat) - 1))))] if lat else None)  # noqa: E731
        manifest.finish(d, man, {"mode": m.name, "label": m.label, "slots": slots if m.name != "M0" else 1, "n_jobs": len(results),
                                 "n_ok": len(okr), "n_failed": len(results) - len(okr), "images_per_job": per,
                                 "wall_s": span, "throughput_per_s": (len(okr) * per / span) if span else None,
                                 "latency_p50_s": q(0.5), "latency_p95_s": q(0.95), "jobs": "jobs.jsonl",
                                 "note": "throughput = images finished / wall span of all jobs; latency per job "
                                         "(submit to finish); a timing result only if run in a quiet window"})
        return 0 if all(r["ok"] for r in results) else 1
    finally:
        for p, _ in procs:
            p.terminate()
        for p, _ in procs:
            try:
                p.wait(timeout=30)
            except subprocess.TimeoutExpired:
                p.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--share-mode", default="M0")
    ap.add_argument("--freeze", type=Path, default=None, help="share: G-D2 freeze file (required for the test split)")
    ap.add_argument("--wp", default="wpD2", help="share: work package of the run")
    ap.add_argument("--slots", type=int, default=1)
    ap.add_argument("--n", type=int, default=50)
    ap.add_argument("--prompts", type=Path, default=WS / "artifact" / "experiments" / "configs" / "prompts_cal.txt")
    ap.add_argument("--bind", default=None, help="serve: internal address for the proxy and hand-off server")
    ap.add_argument("--hours", type=float, default=6.0, help="serve: stop after this long at the latest")
    ap.add_argument("--comfy-port", type=int, default=47101,
                    help="serve: ComfyUI's loopback port (one per worker when several workers share a host, H2b)")
    ap.add_argument("--shape", action="append", default=[], help="serve: shaper profile(s) for inbound hand-offs")
    ap.add_argument("--token-file", type=Path, default=None,
                    help="serve on a rented pod (gap E5): file holding the run's worker token (mode 600, never committed)")
    ap.add_argument("--comfy-flag", action="append", default=[], help="extra ComfyUI flag for the worker(s), repeatable")
    ap.add_argument("mode", choices=("it", "w1", "exec", "share", "serve", "cmd"))
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--cap-gb", type=float, default=24.0)
    ap.add_argument("cmd", nargs=argparse.REMAINDER)
    a = ap.parse_args()
    EXTRA_FLAGS[:] = a.comfy_flag
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    run_dir = Path(os.environ.get("DAPS_RUNS", "/runs")) / a.run_id
    (run_dir / "logs").mkdir(parents=True, exist_ok=True)
    (run_dir / "raw").mkdir(exist_ok=True)
    if a.mode == "cmd":
        r = subprocess.run(cmd, cwd=str(WS / "daps"))
        return r.returncode
    install_nodes()
    install_inputs()
    total = device_total_gb()
    if a.mode == "serve":
        token = a.token_file.read_text().strip() if a.token_file else None
        if a.token_file and (a.token_file.stat().st_mode & 0o077 or len(token) < 32):
            raise SystemExit("--token-file must be mode 600 and hold a token of at least 32 characters")
        return mode_serve(run_dir, total, a.cap_gb, a.bind, a.hours, a.shape, token, a.comfy_port)
    if a.mode == "share":
        return mode_share(run_dir, total, a.cap_gb, a.share_mode, a.slots, a.n, a.prompts, a.freeze, a.wp)
    if a.mode == "exec":
        return mode_exec(run_dir, total, a.cap_gb, cmd)
    return mode_it(run_dir, total) if a.mode == "it" else mode_w1(run_dir, total, a.cap_gb)


if __name__ == "__main__":
    sys.exit(main())
