# Gaps E4 and E5 on Runpod: results (2026-12-01, 14:39–16:20 UTC)

**Status.**
- **Exploratory, after the G-D2 freeze, dev split only** (`artifact/experiments/configs/prompts_dev.txt`).
- **Neither result changes `freeze_wpD.json`.**
- **Transport:** RunPod's HTTPS proxy with a per-run token (operator decision "Yes, HTTPS + token").
- **Machines:** Sparks 1–2 (operator decision "Start at 11:00"; Sparks 3–6 not touched).
- **Plan, tooling and decisions:** `runpod_e4_e5_plan.md`. **Every step:** `docs/ops/LOG.md` (14:36–16:20 UTC).

## E4: plain KSampler across GPU generations

- **What was compared.** The plain-KSampler units are the W2 refiner stage, the W4 high-resolution pass and the W5 FLUX sampler. Each ran from the same committed inputs on the RTX 5090 (reference), RTX 4090, RTX 3090 and the GB10 (Spark-1). The output latents were compared.
- **Workload.** 20 W2, 10 W4 and 20 W5 dev prompts.
- **Files.** `../2026-12-01-e4-ksampler/hv_sampler_xgen.json` (9 rows, freeze hash, `exploratory: true`) and `fig_e4_ksampler_xgen.png`.

| Workflow | vs RTX 3090 | vs RTX 4090 | vs GB10 (Spark-1) | Bitwise equal |
|---|---|---|---|---|
| W2 (refiner) | 0.21 % (max 0.42 %) | 0.24 % (0.38 %) | 0.19 % (0.42 %) | 0 of 20 each |
| W4 (high-res pass) | 0.36 % (0.48 %) | 0.37 % (0.47 %) | 0.36 % (0.51 %) | 0 of 10 each |
| W5 (FLUX, 4 steps) | 11.0 % (22.2 %) | 10.7 % (20.3 %) | 10.4 % (20.1 %) | 0 of 20 each |

Relative L2 of the output latent, median (max), against the RTX 5090.

- **Not bitwise.** The plain sampler is never bitwise equal across generations.
- **SDXL stages.** The two SDXL stages differ by a few tenths of a percent.
- **FLUX.** The FLUX sampler differs by about 10 % (up to 22 %).
- **Same distance from the 5090.** Ampere, Ada and GB10 sit at almost the same distance from it.
- **What this supports.** It supports the frozen rule that plain KSampler is checked exact only by a verifier of the same class. A cross-class tolerance check would need a threshold far above these honest values for FLUX. Calibrating a sampler check for flow-matching models stays future work (gap E11).

## E5: real mixed pool (Sparks 1–2 + RTX 4090/3090/5090 over the internet)

- **Pool.** Sparks 1–2 (GB10, cap 24 GB, private fabric) plus three rented pods in EU-RO-1/EU-CZ-1, reached through the HTTPS proxy. Hand-offs from a pod to a Spark were relayed by the coordinator.
- **Grid.** W2 and W5 × P0 / D / D-ver, 10 requests per cell, closed loop, cold start per cell.
- **Simulator.** The same configurations replayed in the simulator with the measured links (`e5/links_e5.json`), seed 11, first 10 requests.
- **Files.** `e5_results.json`, `fig_e5_mixed_pool.png`.

| Cell | Sub-jobs (K) | Providers used | Testbed median (IQR/median) | Simulator median | Error |
|---|---|---|---|---|---|
| W2 P0 | 1 | RTX 5090 | 7.0 s (0.02) | 5.9 s | 15 % |
| W2 D | 7 | RTX 3090, RTX 5090, Spark-1, Spark-2 | 26.8 s (0.12) | 6.7 s | 75 % |
| W2 D-ver | 7 | same | 27.2 s (0.02) | 6.7 s | 75 % |
| W5 P0 | 1 | RTX 5090 | 3.3 s (0.12) | 15.8 s | 375 % |
| W5 D | 4 | RTX 3090, RTX 5090, Spark-1 | 16.0 s (0.04) | 13.9 s | 13 % |
| W5 D-ver | 4 | same | 16.4 s (0.02) | 13.9 s | 16 % |

- **Every request finished:** 60 of 60.
- **Relays.** The W2 D/D-ver cells relayed 10 hand-offs each (2.6 MB) through the coordinator. The W5 cells needed none.

**Findings:**
- **Splitting lost.** On this pool, with real internet links between sites, the best single provider (P0 on the RTX 5090, 32 GB) was about 4× faster for W2 and about 5× faster for W5. Splitting the workflow across sites with D was slower.
- **The planner's cost model was wrong.** D predicted its split plans to be about as fast as P0 (simulator 6.7 s vs 5.9 s for W2). Measured, the hand-offs over 12–17 Mb/s links with 210–320 ms round trips, plus the relay, cost about 20 s per request.
- **D-ver changed nothing.** It produced the same placements and latency as D. The verification term did not move any placement here.
- **Simulator re-validation on a mixed pool:** median error 45 %, 90th percentile 75 %, best policy preserved in 3 of 6. Not accepted under the frozen bars, which are applied for reference only.
  - **W2 D/D-ver:** the misses are the internet hand-off and relay costs.
  - **W5 P0:** the simulator charges a cold model load on every repetition, the warm-residency error already found in the pre-registered validation (gap E3).
- **Limit:** with a 32 GB card in the pool, P0 can hold W5 whole. The motivating case (W5 on a 24 GB card only) needs a pool without the RTX 5090.

## Links (`e5/links_e5.json`, HTTPS proxy, 16 MiB chunks; labels only)

| Pair | RTT median | 50 MB up / down | Note |
|---|---|---|---|
| Spark-1 – RTX 5090 (EU-RO-1) | 211 ms | 11.7 / 16.7 Mb/s | 10 reps |
| Spark-1 – RTX 3090 (EU-CZ-1) | 322 ms | 11.5 / 18.3 Mb/s | 10 reps |
| Spark-1 – RTX 4090 (EU-RO-1) | 224 ms | 7.2 / 15.7 Mb/s | 5 reps (time) |
| RTX 5090 – RTX 3090 | 46 ms | 290 / 399 Mb/s | 10 reps, from the 5090 |
| RTX 5090 – RTX 4090, RTX 3090 – RTX 4090 | – | – | probe did not finish in 13 min; stopped before E5; approximated by the 5090–3090 pair (`measured: false`) |
| Spark-2 – each pod | – | – | copied from Spark-1 (same site and uplink; marked) |

## What went differently from the plan (all in the LOG)

1. **Late start.** It started at 14:39 instead of 11:00 UTC: the operator's Mac slept from about 10:50 to 14:35.
2. **No capacity at first.** At 14:39 there was no RTX 3090/4090/5090 capacity with CUDA ≥ 13.0 in either cloud.
   - **RTX 5090:** deployed directly.
   - **RTX 4090:** queued on Secure (deployed 15:15).
   - **RTX 3090:** Community was empty; deployed on Secure at US$0.50/h.
3. **E4 reference moved to the RTX 5090** (coordinator cost check). The 5090 must not bill idle while the 4090 waits in the queue. `gpu_pass.sh` got `REF_CARD`; the queued pods were cancelled and re-created as followers.
4. **Spark-1 E4 incidents.**
   - **W2:** the first replay failed at worker start (CUDA context OOM, GB10 page cache) and ran again as `-02`.
   - **W5:** stopped by the memory guard and retried automatically after `free_while.sh` stopped `vllm-embed`.
5. **First E5 attempt failed, all 60 requests** (runs `…-e5-*-01`, `…-e5-coord-01`, kept as a record).
   - **Cause:** Cloudflare in front of the RunPod proxy refuses urllib's default User-Agent (HTTP 403, error 1010).
   - **Fix:** `ComfyClient` sends a named User-Agent (commit 6292ecd, unit test).
   - **Rerun:** redeployed to Sparks 1–2 (freeze hash checked) and run again as `-02`.
6. **Production containers stopped for memory.** `vllm-embed` (Spark-1) and `vllm-vision` (Spark-2) were stopped for the runs under the standing permission (one container each, never Wazuh). They restarted at 16:18 when the holder ended, and the restore was verified.

## Cost

| Item | Rate | Time |
|---|---|---|
| RTX 5090 (Secure) | US$1.39/h | 14:41–16:18 |
| RTX 3090 (Secure) | US$0.50/h | 14:47–16:18 |
| RTX 4090 (Secure) | US$0.89/h | 15:15–16:18 |
| Relay (CPU) | US$0.12/h | 14:39–16:20 |

- **Balance:** US$24.15 before and US$19.97 after, so **about US$4.18** for E4 and E5.
- **Billing:** for 2026-12-01, billing read US$9.87 at about 16:20 UTC, but it lags the balance.
- **Teardown:** nothing is left running or queued (pod list read back empty).

## Files

| File | What it holds |
|---|---|
| `../2026-12-01-e4-ksampler/hv_sampler_xgen.json` | E4 data |
| `fig_e4_ksampler_xgen.png` / `.json` | E4 figure |
| `e5_results.json`, `fig_e5_mixed_pool.png` / `.json` | E5 results and figure |
| `e5/links_e5.json` | Measured links (labels only) |
| `e5/pool_e5.json`, `e5/grid_e5.json`, `e5/sim_configs/` | E5 pool, grid and simulator configs |
| `experiments/runs/20261201-wpD2-ks*`, `…-kspair-*`, `…-kswrap-*` | E4 runs, Sparks and pods; sanitized, scrubbed, `--check` clean |
| `experiments/runs/20261201-wpD3-e5*`, `…-sim-e5-*` | E5 runs |
| `docs/ops/catalog/runs.csv` | Catalog, +34 rows |
