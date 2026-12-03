# Gaps E4 and E5 on Runpod: launch plan (built 2026-12-01, to run after wpD3/wpD4/wpD5)

Both gaps are **exploratory, after the freeze, on the dev split** (`artifact/experiments/configs/prompts_dev.txt`).
Neither changes `freeze_wpD.json`.

**Budget.** The operator's US$20 top-up; the balance was US$24.15 when the main thread read it after the top-up.
Hard floor: stop every pod when the balance reaches US$2.

**Prices** (read 07:34 UTC; re-read stock and prices before creating anything):

| Card | Cloud | US$/h |
|---|---|---|
| RTX 4090 | Secure | 0.89 |
| RTX 5090 | Secure | 1.39 |
| RTX 3090 | Community | 0.22 |
| RTX 3090 | Secure | 0.50 |
| Relay | CPU pod | about 0.12 |

**One set of three pods does both gaps** (`PASS=3w`). Each pod sets up the locked environment and downloads the
models once (about 35 min), runs E4, then serves as an E5 testbed worker until its lifetime guard removes it.

## Decisions (coordinator, 2026-12-01)

| # | Decision |
|---|---|
| 1 | **Approved by the operator ("Yes, HTTPS + token")**: worker, hand-off and probe traffic go through RunPod's HTTPS proxy, and every port needs the token. Plain TCP is a fallback flag, used only if the proxy fails. This departs from runbook §0 rule 4 ("research ports stay inside the cluster"), limited to the rented pods, for about 3 h, with dev-split prompts only. Logged as an operator decision |
| 2 | E5 workers: **Sparks 1–2** (cap 24 GB) plus the three pods (`e5/pool_e5.json`). Operator decision "Start at 11:00": Sparks 3–6 stay with wpD3 until about 13:00. The E4 reference replay runs on **Spark-1** (unit-to-unit bitwise equality holds on all six Sparks) |
| 3 | RTX 3090: **Community with a public IP first** (`supportPublicIp: true`, needed only for the TCP fallback), else Secure |
| 4 | **`minCudaVersion: "13.0"`**, not 12.8: the locked environment is torch 2.14.1+cu130, as in passes 1–2 (a host whose driver cannot run CUDA 13.0 fails at `setup_env.sh`) |
| 5 | **10 repetitions per cell** (`e5/grid_e5.json`): the E2 lesson is that n = 5 is too thin |

## Transport

**HTTPS** (`E5_TRANSPORT=https`, default):
- **Ports and URLs.** The pod ports are exposed as HTTP (`47130/http` for the allowlist proxy, `47103/http` for the hand-off server). Peers reach them as `https://<pod_id>-<port>.proxy.runpod.net/t/<token>`.
- **TLS and the token.** TLS ends at RunPod, and the path (with the token) is inside TLS, so the token never travels in clear. Between the proxy and the pod, traffic stays in RunPod's network.
- **No other port is open.** The link probe goes through the hand-off server's `/probe/{ping,sink,source}` paths, which also need the token. There is no separate probe port.

**Proxy limits and how they are kept:**
- Earlier passes showed a per-request timeout of about 100 s, HTTP 413 on large bodies, and HTTP/2 stream drops on long uploads. The relay worked with 64 MB parts over HTTP/1.1.
- `daps.handoff` therefore sends every hand-off to a URL-form endpoint in parts of `DAPS_HANDOFF_CHUNK_MB` (default **16 MB**). Each is a `PUT …?part=i&parts=n&sha256=<whole>`; the receiver assembles the parts, checks the sha256 and decodes, as before.
- Fetches (the coordinator's relay and re-sends) use `Range` in 16 MB chunks. The server caps a part at 64 MB.
- Every request uses HTTP/1.1 on its own connection. Proxy 502/503/504 and connection errors are retried 3 times with back-off.
- At 16 MB a request stays under 100 s down to about 1.3 Mb/s.
- E5 hand-offs (W2, W5: latents, conditioning, one 1024² image) are at most about 12 MB, so they go as a single request.
- The worker calls (`/prompt`, `/history` polling, `/free`, `/interrupt`) are small and return at once. `ComfyClient` uses a 30 s timeout per call, and no call waits on the job.
- Covered by tests through a limit-enforcing stand-in proxy: 413 without chunks, success with them, every carried body at or under the limit.

**TCP fallback** (`E5_TRANSPORT=tcp`), only if the proxy fails:
- Ports `47130/tcp` and `47103/tcp`, plain HTTP on public ports, with the token in the path.
- There is no separate probe port: the probe uses the same token-gated `/probe` paths, so every port needs the token.
- Workers file: `e5_setup.py workers --transport tcp`. Links: `linkprobe.py probe-http --target http://<pod-ip>:<port mapped to 47103>`.

**Smoke check** (both transports) after a pod is up:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<pod_id>-47103.proxy.runpod.net/t/$(cat ~/esj/secret/e5.token)/probe/ping
```

- `204`: the HTTPS path works.
- `403`: the token is wrong.
- `502`: nothing is listening. The servers bind to the container's private address, so check `e5serve.log`. If the proxy cannot reach that address, use the TCP fallback.

## What was built (code, tested on fake workers, nothing rented)

| Piece | File | Notes |
|---|---|---|
| Plain-KSampler honest variation | `daps/hv.py` `--samplers plain` | Only units that are a plain `KSampler` alone: W2 refiner stage, W4 high-resolution pass, W5 FLUX sampler. Output latents compared by max-abs and rel L2 (`hv_pair.py` unchanged). Test and confirm prompt files are still refused |
| Pod pass 3 (E4) | `tools/gpu_pass.sh` `PASS=3` / `3w` | ROLE=ref (RTX 4090): dev-split committed inputs W2 (20), W4 (10), W5 (20) plus its own outputs, put on the relay as `hv-ksin-<w>`, `hv-ksref-<w>`. Followers replay and compare on the pod, producing `ks-<w>-rtx4090-vs-<card>.pair.json` |
| Pod worker mode (E5) | `tools/gpu_pass.sh` `PASS=worker` / `3w`, `E5_TRANSPORT` | Runs `worker_smoke.py serve --token-file` on the container address. The token comes from env `WORKER_TOKEN`, is written mode 600, then unset |
| Transport | `daps/handoff.py` | Endpoint forms: `host:port` (cluster, unchanged), or `https://…/t/<tok>` / `http://…/t/<tok>` (remote: parts, Range, retries). Token-gated `/probe` paths. The server speaks HTTP/1.1 keep-alive |
| Worker token | `daps/handoff.py`, `daps/workerproxy.py` | Opt-in: every request goes under `/t/<token>`. Without a token, behaviour is unchanged |
| Coordinator relay | `daps/coordinator.py` (`Worker.public`, `Worker.net`) | Opt-in. A worker with `public: false` gets direct pushes only from its own `net`. Other senders keep the hand-off in their outbox; the coordinator fetches and pushes it before the receiver runs (`handoff_resent`, `relay: true`, bytes, seconds) |
| Link probe over HTTP(S) | `tools/linkprobe.py probe-http` | RTT is an HTTP round trip on a kept-alive connection. Goodput moves 1 and 50 MB in hand-off-sized chunks. Writes the same links format (`rtt_kind: http_request`), usable by `Links.from_measured`. The token is read from a file and refused in the URL |
| testbed_run.py | `--workers` keys `public`, `net` | Opt-in; old workers files behave as before |
| E5 pool, grid, simulator configs | `docs/ops/2026-12-01-gaps/e5/` | `pool_e5.json` (Sparks 1–2 at 24 GB + RTX 4090/3090/5090), `grid_e5.json` (W2/W5 × P0/D/D-ver, `fabric` = measured links, **10 reps**), `sim_configs/` (same cells for the simulator; they read `../links_e5.json`, written at launch) |
| Setup / workers file / token | `tools/e5_setup.py` | `token` (mode 600); `workers --transport https\|tcp` (built at launch, mode 600, never committed); `configs` |
| Assembler (E4) | `tools/hv_sampler_assemble.py` | Writes `docs/ops/2026-12-01-e4-ksampler/hv_sampler_xgen.json` with `exploratory: true`, `split: dev` and the freeze hash. Refuses `experiments/analysis/`, because the runbook §10 families are fixed |
| Scrub | `tools/scrub_pod_hosts.py` | Public IPv4, `/t/<token>` and RunPod proxy host names become placeholders; `--check` |
| Tests | `tests/unit/test_remote_workers.py` | Tokens; the relay; a whole testbed grid with token-protected fake pods and relayed fake Sparks; chunked hand-offs and Range fetches through a limit-enforcing proxy; token-gated probe paths and `probe-http`; jobs through proxied pods; the tools |

## Cost and time (10 repetitions)

**Per pod:**

| Step | Time |
|---|---|
| Set-up and models | ~35 min |
| E4 (followers wait for the RTX 4090's references) | ~30 min |
| Links | ~15–20 min |
| E5: 6 cells × (cold start ~3 min + 10 requests × ~30–40 s) | ~55–65 min |
| **Total** | **about 2.5 h** |

`LIFETIME_MIN=210` (3.5 h) gives the margin.

**Worst case at 210 min** (the guard removes every pod by then):

| Item | US$ |
|---|---|
| RTX 4090 (Secure) | 3.12 |
| RTX 5090 (Secure) | 4.87 |
| RTX 3090 Community / Secure | 0.77 / 1.75 |
| Relay (about 4.5 h) | 0.54 |
| **Total** | **≈ 9.3–10.3** |

That is about half the US$20, and the US$2 floor is not at risk.

## Launch steps (main thread)

**0. Preconditions.**
- the wpD4 confirmatory W4 block on Sparks 1–2 has finished, no `esj-*` container runs there and production is up; the balance read is ≥ US$10.
- The balance has been read.
- Transport: HTTPS through the RunPod proxy, approved by the operator (`E5_TRANSPORT=https`, the default).
- The token exists only on the Mac and on Spark-1 under `~/esj/secret/`, mode 600.

**1. Bundle and relay.**

```bash
cd ~/Documents/Git/decentralized-research-paper
W=$(mktemp -d); mkdir -p $W/artifact
git archive HEAD daps | tar -x -C $W && rm -rf $W/daps/program
(cd artifact && git archive HEAD code experiments/configs) | tar -x -C $W/artifact
echo "$(git rev-parse HEAD) $(cd artifact && git rev-parse HEAD)" > $W/DEPLOYED_COMMITS
tar -czf daps-ws.tgz -C $W . && shasum -a 256 daps-ws.tgz
```

Relay pod:
- **Spec:** CPU pod `cpu3c`, 4 vCPU, Secure, image `python:3.12`, disk 20 GB, ports `8000/http`, env `POD_TOKEN` = a new 32-hex token. It needs no network volume.
- **Start command:**

  ```
  curl -fsSL https://raw.githubusercontent.com/ditoec/decentralized-research/10a800730714b4ff6c9b6cdf6295ff0801939081/code/tools/pod_server.py -o /s.py && mkdir -p /r/up && POD_WORK=/r exec python3 /s.py
  ```

- **Upload** `daps-ws.tgz` and `daps/tools/gpu_pass.sh` to `$RELAY/up/`, in chunks (`putbig`) if needed.

**2. Token.** Create it on the Mac:

```bash
python3 daps/tools/e5_setup.py token --out ~/esj/secret/e5.token
```

Then copy it to Spark-1 `~/esj/secret/`, mode 600.

**3. Three pods.** Make one create call per card. Settings that differ per card:

| | RTX 4090 | RTX 3090 | RTX 5090 |
|---|---|---|---|
| cloud | Secure | Community (`supportPublicIp: true`), else Secure | Secure |
| env `ROLE` / `CAP_GB` | `ref` / 23 | `follower` / 23 | `follower` / 31 |

All three pods:
- **Image:** `runpod/pytorch:1.0.2-cu1281-torch280-ubuntu2404`.
- **GPU:** `minCudaVersion: "13.0"`.
- **Disk:** 120 GB.
- **Ports:** `47130/http, 47103/http` (HTTPS, approved). Only if the proxy fails: `47130/tcp, 47103/tcp` with `E5_TRANSPORT=tcp`.
- **Env:** `CARD`, `ROLE`, `CAP_GB`, `PASS=3w`, `E5_TRANSPORT`, `LIFETIME_MIN=210`, `RELAY=https://<relay>-8000.proxy.runpod.net/<POD_TOKEN>`, `WORKER_TOKEN=<token>`, `POD_CLOUD`, `POD_HOURLY_USD`.
- **Start command:** entrypoint `["/bin/bash","-c"]`, cmd `curl -fsSL $RELAY/up/gpu_pass.sh -o /gpu_pass.sh && exec bash /gpu_pass.sh`.

Read every pod back. Pod IDs (HTTPS), or public IPs and mapped ports (TCP), go into the git-ignored
`addrs.local.json`, never into the repo.

**4. E4 on the pods (automatic).** The 4090 makes and uploads the inputs and references. The 3090 and 5090 wait
up to 75 min for them, replay, and PUT `ks-<w>-rtx4090-vs-<card>.pair.json` to the relay. Watch `$RELAY/up/<card>/gpu.log`.

**5. E4 on Spark-1.**
- **When:** after wpD3, a redeploy of the current commit to Sparks 1–2 only, and the 4090's `hv-ksin-*`/`hv-ksref-*` on the relay. Set `R=~/esj/code/daps-ws/daps/tools/daps_run.sh`.
- **For each `w` in w2, w4, w5:**
  1. Get `hv-ksin-$w.tar` into `~/esj/runs/` and `hv-ksref-$w.tar` into `~/esj/runs/ref-rtx4090/`.
  2. Run:

```bash
bash $R 20261201-wpD2-kswrap-run-$w-spark1-01 20 --cap-gb 24 exec -- python3 -m daps.hv run \
    --worker '{WORKER}' --handoff '{HANDOFF}' --inputs-run <ID from hv-ksin-$w.id> --device spark1 --name ks-$w-spark1
bash $R 20261201-wpD2-kspair-$w-spark1-01 2 --cap-gb 8 exec -- python /opt/esj/code/daps-ws/daps/tools/hv_pair.py \
    /runs/ref-rtx4090/<ID from hv-ksref-$w.id> /runs/<ks-$w-spark1 run> --label-a rtx4090 --label-b spark1 \
    > ks-$w-rtx4090-vs-spark1.pair.json
```

- **Assemble:**

```bash
python3 daps/tools/hv_sampler_assemble.py --pair ks-*.pair.json --freeze daps/experiments/configs/freeze_wpD.json \
    --out daps/docs/ops/2026-12-01-e4-ksampler/hv_sampler_xgen.json
```

- **Expected:** 3 workflows × 3 pairs (4090–3090, 4090–5090, 4090–Spark) = 9 rows. Not bitwise across generations, as for the text encoders; rel L2 is reported per row.

**6. E5 links** (about 15–20 min, while the pods are up).

Start from the measured Spark links:

```bash
cp daps/experiments/configs/links_measured.json daps/docs/ops/2026-12-01-gaps/e5/links_e5.json
```

**HTTPS:** from Spark-1, run this for each pod:

```bash
python3 daps/tools/linkprobe.py probe-http --a spark1 --b <card> \
    --target https://<pod_id>-47103.proxy.runpod.net --token-file ~/esj/secret/e5.token \
    --sizes-mb 1,50 --reps 10 --out <links_e5.json>
```

- **Pod to pod:** same command with `exec-pod` on one pod against another pod's URL, for the pairs `rtx4090|rtx3090`, `rtx4090|rtx5090` and `rtx3090|rtx5090`.
- **Spark-2 to the pods:** taken as equal to Spark-1 to the pods (same site and uplink; stated in the report).
- **TCP fallback:** the same `probe-http` with `--target http://<pod-ip>:<port mapped to 47103>`.
- **Labels only** go into the file.

**7. E5 testbed** (about 60–70 min).

Workers:
- On Sparks 1–2, start `serve` workers as in the wpD3 chain: `--cap-gb 24 --bind <fabric-ip>`, no `--shape`.
- Build the workers file:

```bash
python3 daps/tools/e5_setup.py workers --pool daps/docs/ops/2026-12-01-gaps/e5/pool_e5.json \
    --addrs ~/esj/secret/addrs.local.json --token-file ~/esj/secret/e5.token --transport https \
    --out ~/esj/code/daps-ws/daps/workers_e5.local.json
```

  The container sees it as `/opt/esj/code/daps-ws/daps/workers_e5.local.json`. It is git-ignored by `*.local.json`
  and mode 600. Delete it after the run.

Coordinator, on Spark-1:

```bash
DAPS_DOCKER_NETWORK=host bash $R 20261201-wpD3-e5-coord-01 2 --cap-gb 8 cmd -- python3 tools/testbed_run.py \
    --grid docs/ops/2026-12-01-gaps/e5/grid_e5.json --workers workers_e5.local.json \
    --profiles experiments/configs/wpD5/profiles_mixed.json --verification experiments/configs/wpD5/verification_wpD5.json \
    --links docs/ops/2026-12-01-gaps/e5/links_e5.json --prompts /opt/esj/code/daps-ws/artifact/experiments/configs/prompts_dev.txt \
    --reps 10 --wp wpD3 --shuffle-seed 20261201
```

Simulator (Mac, CPU). Then compare with `daps.analysis.simval`, as in `2026-12-01-gd2-prep/simval/`. This is a
mixed-pool re-validation for E3, reported as exploratory.

```bash
for c in daps/docs/ops/2026-12-01-gaps/e5/sim_configs/*.json; do python3 -m daps.simrun $c --name sim-$(basename $c .json) --wp wpD3; done
```

**8. Teardown and records.**
- **Pods and relay:** let the pods' guards remove them, or `delete-pod` once E5 is done. Then delete the relay and read the pod list back.
- **Money:** read the balance and log the cost per pod.
- **Clean before commit:** run `tools/sanitize_runs.py` and `tools/scrub_pod_hosts.py`, each with `--check`.
- **Commit:** links_e5.json (labels only), the E4 JSON, the E5 run folders, LOG lines.

## Operator decision (exposure), 2026-12-01

**"Yes, HTTPS + token."**
- **The decision.** E5 worker, hand-off and probe traffic go through RunPod's HTTPS proxy, and every port needs the per-run token.
- **Why the operator decided.** Both transports make the worker ports reachable through RunPod, a departure from runbook §0 rule 4 ("research ports stay inside the cluster").
- **Limits of the approval:**
  - only the three rented pods; the Sparks stay inside the cluster;
  - about 3 h (pod lifetime guard 210 min);
  - dev-split prompts only.
- **TCP fallback:** a flag, not used unless the proxy fails. Logged in `docs/ops/LOG.md`.
