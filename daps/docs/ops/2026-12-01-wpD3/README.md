# wpD3: compressed testbed grid, confirmatory H2/H7 run, reclaim and sharing (2026-12-01)

Frozen design: `experiments/configs/freeze_wpD.json` (sha256 7014c5d1…; `grids.wpD3_testbed`, `confirmatory`,
`hypotheses`). Every run manifest below carries that hash. Runs took place 07:18–10:56 UTC on Sparks 3–6, in a quiet
window (`vllm-chat` stopped by `free_while.sh`). `vllm-chat` was restored on all four Sparks after the chains ended;
this was checked at 14:36 UTC (`Up`, healthy, no chain or `free_while` process left). Sparks 1–2 were not used.

## What ran (nothing in the frozen grid was cut)

| Block | Cells × requests | Split | Coordinator run | Wall time (UTC) |
|---|---|---|---|---|
| Pilot (sizing only) | W2 at 12 GB × 5 policies × 5 | dev | `20261201-wpD3-pilot-coord-01` | 07:20–07:31 |
| Cap 12 GB | W2, W4 × P0/P4/D/D-res/D-ver × 5 | test | `…-coord-c12-01` | 07:31–08:20 |
| Confirmatory, 12 GB | W2, W4 × P0/D/D-ver × 5 | confirmatory | `…-confirm-coord-c12-01` | 08:20–08:50 |
| Cap 24 GB | W1–W5 × 5 policies × 5 | test | `…-coord-c24-01` | 08:50–10:01 |
| Confirmatory, 24 GB | W5 × P0/D/D-ver × 5 | confirmatory | `…-confirm-coord-c24-01` | 10:01–10:04 |
| Cap 32 GB | W5 × 5 policies × 5 | test | `…-coord-c32-01` | 10:04–10:09 |
| Reclaim | W4, D, 32 GB × {mid-sampler, mid-VAE, mid-upscale} × 5 | test | `…-coord-reclaim-01` | 10:11–10:46 |
| Sharing | W1 on Spark-4: M0 5 jobs, M1x2 10, M1x3 15, M3x2 5 batches of 2 | test | `20261201-wpD3-share-<mode>-spark4-01` | 10:46–10:56 |

All 285 testbed requests (pilot 25, test 200, confirmatory 45, reclaim 15) and 35 sharing jobs finished. No request was refused, failed or timed out.
Cell runs: `20261201-wpD3-d3-w<n>-c<cap>-<policy>-01`, `…-confirm-…`, `…-d3-rc-<point>-w4-c32-d-01`.
Workers: `20261201-wpD3-serve-c<cap>-spark<n>-01`.

### Set-up

- **Pool:** one host-network DAPS worker per Spark (ComfyUI memory cap = the block's cap), restarted between cap blocks.
- **Links:** every inbound hand-off goes through the receiving worker's shaper (`home100m40ms`: 100/100 Mb/s, 40 ms added RTT).
- **Coordinator:** `tools/testbed_run.py` in a host-network container on Spark-4. It runs one request at a time,
  and each cell starts cold (`/free` on every worker). Latency runs from the coordinator's `run_job` call to its return.
- **Order:** cells run in random order within a block, seed 20261201. Request traces use seed 11 (test, dev) or 20261202 (confirmatory).
- **Planning:** profiles per cap block: `profiles_c12.json`, `profiles_c24.json` (with a new W5 profile at 24 GB),
  and `profiles_c32.json`. The verification config is `verification_wpD3.json` (calibrated pairs and sampling rate 0.1 from the
  freeze). A verify-only planning provider stands for an independent verifier outside the pool.
- **Orchestration:** run from the Mac (`orchestrate*.sh`). Per-Spark chains are `~/esj/logs/d3-chain-spark<n>.sh`, and sharing is
  `d3-share-spark4.sh`.

## Results

Median request latency (s), 5 requests per cell (the first request of a cell is cold). Values come from
`experiments/analysis/placement.json`; bootstrap CIs are in the file. Figure: `docs/ops/figures/fig_wpd3_makespan.png`.

Test split:

| Workflow | Cap (GB) | P0 | P4 | D | D-res | D-ver |
|---|---|---|---|---|---|---|
| W1 | 24 | 12.5 | 12.8 | 12.7 | 12.8 | 12.8 |
| W2 | 12 | 25.2 | 25.5 | 24.0 | 25.3 | 23.8 |
| W2 | 24 | 23.5 | 24.8 | 23.9 | 24.9 | 23.8 |
| W3 | 24 | 49.7 | 23.2 | 23.2 | 23.0 | 23.2 |
| W4 | 12 | 91.0 | 92.6 | 91.5 | 92.0 | 91.7 |
| W4 | 24 | 90.5 | 91.9 | 90.5 | 92.1 | 90.1 |
| W5 | 24 | 7.6 | 9.5 | 9.5 | 9.5 | 9.5 |
| W5 | 32 | 6.2 | 9.5 | 9.5 | 9.6 | 9.5 |

Confirmatory run (`confirmatory` block of `placement.json` and `capacity.json`; never mixed with the rows above):

| Workflow | Cap (GB) | P0 | D | D-ver |
|---|---|---|---|---|
| W2 | 12 | 25.2 | 23.7 | 23.8 |
| W4 | 12 | 90.7 | 91.3 | 91.8 |
| W5 | 24 | 7.7 | 9.5 | 9.6 |

Every cell served 5/5 requests (`capacity.json`).

## Hypotheses against the frozen rules

- **H2 (W2/W4 at 12 GB, W5 at 24 GB; D vs P0): not supported, on both the test and the confirmatory split.**
  - Rule: D serves ≥ 10 percentage points more within the bound, or cuts median makespan by ≥ 10 %.
  - Served share is 100 % for both policies everywhere.
  - D vs P0 median latency, test (confirmatory):
    - W2 at 12 GB: −4.9 % (−5.9 %);
    - W4 at 12 GB: +0.6 % (+0.7 %);
    - W5 at 24 GB: +25.3 % (+23.9 %), so D is slower.
  - On the GB10's unified memory, ComfyUI offloading under a cap costs little. Splitting adds hand-offs over the
    40 ms link. For W5, it also adds a second load of the large models on another worker.
- **H4 (D vs D-res, total model-load time): not testable as frozen on the testbed.**
  - The coordinator records no per-worker model-load time, so the load-time criterion cannot be computed.
  - As a proxy, D-res minus D median makespan, paired on the same requests (`placement.json` terms), is
    −0.9 % to +4.9 % across the 8 blocks. D is faster or equal in 7 of 8 blocks; W3 at 24 GB is −0.9 %.
- **H7 (D vs D-ver: cost ≤ 5 % of median makespan while the H2 gain exceeds it): the cost condition holds; the
  gain condition holds only for W2 at 12 GB.**
  - D-ver − D, paired:
    - test, H2 cells: −0.3 % (W2/12), −0.1 % (W4/12), +0.4 % (W5/24); all blocks: −0.4 % to +0.4 %;
    - confirmatory: +0.6 %, +0.2 %, +0.7 %.
  - An H2 gain exists only for W2 at 12 GB (1.2 s test, 1.5 s confirmatory), and it exceeds the D-ver cost there
    (≤ 0.13 s). For W4 at 12 GB and W5 at 24 GB there is no H2 gain to exceed.
  - The D-set ablation was not in the frozen wpD3 grid.
  - The D-ver cost is priced in the plan only: the testbed coordinator does not re-execute sub-jobs.
- **H9 (time to yield p95 ≤ 10 s): supported.**
  - Measure: GPU memory of the reclaimed worker (host log, 0.5 s samples), from the `reclaimed` event to memory within 1 GiB of its post-reclaim minimum.
  - Results per point (n = 5 each): median 0.57 s mid-sampler, 0.59 s mid-VAE, 2.33 s mid-upscale; p95 over all 15 = 2.56 s, max 2.72 s.
  - Source: `reclaim.json` `memory_yield` (`tools/reclaim_memyield.py`).
  - The coordinator's own `time_to_yield_s` (≈ 0.005 s) only times its `/interrupt` + `/free` calls, so it is not used.
  - Work lost per reclaim equals the time already spent in the sub-job: 8.6 / 46.5 / 64.7 s.
  - Re-placement delay is 2.6–2.7 s, and every request finished on another Spark: 103.5 / 140.9 / 159.4 s, against 90.5 s without reclaim at 24 GB.
  - The H8 payment part ("every finished honest sub-job is paid in full") is not measured: there is no escrow in these testbed runs, so `payments_correct_fraction` is null.
- **H10 (sharing: g_m > 1 for M1 and M3): not supported.**
  - g_m = throughput / M0 throughput: M1x2 0.95, M1x3 0.97, M3x2 1.01. Throughput counts images per wall-clock second.
  - Peak container memory: M0 10.2 GB, M1x2 20.1 GB, M1x3 30.6 GB, M3x2 12.4 GB.
  - E_m needs φ*_m (manuscript Eq. 7). That is Anjas's analytical step, so it is left null.
  - With 5 jobs per slot including each process's cold first job, g_m has no CI. M3x2's 1.01 is within run-to-run noise.

Also visible here, though not asked for in this block: H1 (W1, split not faster than single provider by more than 5 %) holds,
with D +1.5 % vs P0. W3 split plans (P4, D, D-res, D-ver) are 53 % faster than P0.

## Deviations and limitations (to be stated in the paper)

1. **Latency bound:** the freeze sets no latency bound for "served". `capacity.json` uses the job timeout (1800 s),
   so served = completed. H2's first arm is therefore uninformative, and H2 rests on the makespan arm.
2. **Reclaim block:** the freeze names no policy or cap for it. D and the 32 GB workers were chosen. The reclaim is
   timed at the target node's profiled midpoint within its sub-job. In every request the target node's sub-job held
   all three nodes and ran on Spark-4 (`s4`).
3. **Planning set-up:**
   - A verify-only planning provider makes plans feasible. Without it, P4 cannot find an independent verifier when it uses all four Sparks.
   - The money parameters of the verification model are not frozen; they are left at model defaults.
4. **Simulator:** not accepted (`simval.json`: p90 error 35 % > 20 %). Per the frozen rule, simulator-only results are
   shown as sensitivity only (see `../2026-12-01-gd2-prep/simval/README.md`).
5. **Order and timing:**
   - Block order 12 → 24 → 32 GB put the H2 cells first (coordinator priority).
   - The pilot was reduced to W2 at 12 GB, dev split.
   - The session paused twice on API network errors (04:45–07:13 and 11:00–14:36 UTC). No run was affected; the
     second pause started after all runs had finished.
6. **Small samples:** 5 requests per cell (plan 30; freeze `compression_note`). The first request of each cell is cold,
   so medians are warm values, and the bootstrap CIs are wide on the cold side.

## For Anjas to decide

- Whether to fix a latency bound now; this would be a post-freeze deviation. Under the current freeze, H2's first arm cannot discriminate.
- φ*_m for E_m (H10) from the measured rates.
- Whether the memory-based time-to-yield is the H9 measure. The frozen wording does not say which; the API timing is reported alongside.

## Files

- **Analysis:** `experiments/analysis/capacity.json` (D1.1), `sharing.json` (D1.2), `placement.json` (D2.1),
  `reclaim.json` (D2.2). All carry freeze hash 7014c5d1… and validate against `daps.analysis.schema`. Confirmatory
  blocks are in `capacity.json` and `placement.json`. Scripts: `daps/analysis/*.py`, `tools/reclaim_memyield.py`,
  `tools/sharing_peakmem.py`.
- **Figures:** `docs/ops/figures/fig_wpd3_makespan.png`, `fig_wpd3_reclaim_sharing.png` (`tools/fig_wpd3.py`).
- **Inputs:** this folder (grids, profiles, verification config).
- **Catalog:** `docs/ops/catalog/runs.csv`, sharing contact sheets in `docs/ops/catalog/sheets/`.
