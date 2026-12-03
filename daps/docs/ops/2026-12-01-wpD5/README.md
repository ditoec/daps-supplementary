# wpD5: simulator studies, C5 model checks, economics (2026-12-01, post-freeze)

Freeze: `experiments/configs/freeze_wpD.json`, sha256 `7014c5d1bff7227453c954c9cc562cbacf77c21a64bb8f24269470507de384b8`
(in every simulator manifest as `checks_freeze_sha256`). No prompts are used here (the simulator replays profiled
node times). Actions and times: `docs/ops/LOG.md`, 2026-12-01 04:10–(end) UTC.

> **Status of the simulator results: SENSITIVITY ONLY.** The simulator validation (D2.3,
> `experiments/analysis/simval.json`, commit 36b27a8) did not pass the frozen acceptance bars: median makespan
> error 3.4 % (bar 10 %), **90th percentile 35.4 % (bar 20 %)**, best policy preserved in 18 of 20 configurations
> (bar 18). Per `freeze_wpD.json → simulator_acceptance`, simulator-only results are therefore shown **only as
> sensitivity**. Every number in sections 2–4 below is a simulator number and carries that label; none of them
> supports or refutes a hypothesis on its own. The hypothesis tests proper are the testbed's (wpD3).

## 1. Set-up

| Item | Value | Source |
|---|---|---|
| Grid | pools of 6, 12, 32 providers × 13 policies (P0–P5, D, D-res, D-link, D-ver, D-set, D-avail, D-part) × availability none / trace | freeze `grids.wpD5_simulator` |
| Device mix | RTX 3090 / 4090 / 5090 / GB10 in equal shares (round robin), one owner each, all may verify | freeze |
| Memory caps | RTX 3090/4090 23 GB, RTX 5090 31 GB (card minus 1 GB), GB10 32 GB (largest memory-cap check cap) | design choice |
| Profiles | `experiments/configs/wpD5/profiles_mixed.json`: Spark cap-32 profiles W1–W4, W5 from the memory-cap run `20261201-wpD2-memcap-w5-c32-spark4-02`, RunPod RTX 3090/4090/5090 profiles W1–W5 (`tools/merge_profiles.py`) | measured |
| Workload | W1–W5 equal mix, Poisson arrivals **0.03 requests/s per provider**, horizon 3600 s, seeds 1…reps (same seed = same request trace for every policy) | rate chosen post-freeze (below) |
| Links | `home100m40ms` for every provider (volunteer GPUs at home); no measured matrix | design choice |
| Verification | freeze `verification` (calibrated pairs, p = 0.1); money terms 0 (no SOL or electricity price read); settlement modelled as a 1.03 s delay (Devnet median time to confirmed) | `verification_wpD5.json` |
| Availability trace | **SYNTHETIC**: per provider alternating available / off periods, exponential, means 1800 s / 300 s, seed 20261201; departure rates for D's term (f) estimated from the same trace | `availability_synthetic.json` |
| Latency bound | **120 s** (served share), plus 60 s and 300 s in the results JSON | chosen post-freeze (the freeze sets none) |

Code: `tools/wpd5_sim.py` (configs and grid), `daps/simrun.py`, `daps/sim/engine.py` (adds the `load_s` counter, the
total profiled model-load time, for H4). The simulator is deterministic: the same config gives the same summary
(content hash, run ID excluded) on the Mac (macOS arm64) and on a Spark CPU (Linux aarch64), checked 2026-12-01
(`2f962947…` for `mixed6-trace-D-s01`).

Outputs:

* `runs_table.csv`: one row per run (metrics, request-trace sha256, summary sha256 and the run-ID-free
  `summary_content_sha256`); this is the run catalog for the simulator runs;
* `wpd5_results.json`: cell means with bootstrap 95 % CIs, paired comparisons (same seed), simulator analogues of
  H2, H3, H4, H7, H8, and the cloud-price economics of the simulated pools (`tools/wpd5_results.py`);
* `experiments/analysis/wpD5/mixed<n>-<avail>/capacity.json` and `placement.json` (runbook 10, D1.1 and D2.1;
  `tools/wpd5_analysis.py`), with a `note` field carrying the sensitivity-only label;
* `c5_params.json`, `theory_checks.json` (D4.1; `tools/wpd5_c5.py`); `economics_wpd5.json` (`tools/wpd5_econ.py`);
* figures in `docs/ops/figures/`: `fig_wpd5_capacity`, `fig_wpd5_makespan`, `fig_wpd5_worklost`, `fig_wpd5_theory`
  (each with a `.json` of the plotted numbers).

Committed per run: `manifest.json` only (host name pseudonymised by `tools/wpd5_scrub.py`). `summary.json` and
`request_trace.json` (up to 2 MB each, about 5 GB in all) stay local and are reproduced from the manifest's config
and seed; their hashes are in `runs_table.csv`.

## 2. Simulator grid (3900 runs, 50 seeds per cell; SENSITIVITY ONLY)

3 pools × 13 policies × 2 availabilities × 50 seeds = 3900 runs, all finished, none failed. 2739 ran on the Mac,
1161 on the CPUs of Spark-1 and Spark-2 (32-provider pool, seeds 6–50; LOG 07:30, 08:09 UTC). Cells: mean over
seeds, bootstrap 95 % CI; paired comparisons on the same seed (identical request trace, checked by hash: 0
mismatches).

Share of requests served within 120 s (%) / mean of the per-run median makespan (s), per cell:

#### Availability none: served within 120 s (%) / median makespan (s) / reps

| Policy | 6 providers | 12 providers | 32 providers |
|---|---|---|---|
| P0 | 100.0 [100.0, 100.0] / 19.9 (n=50) | 100.0 [100.0, 100.0] / 17.3 (n=50) | 100.0 [100.0, 100.0] / 17.3 (n=50) |
| P1 | 99.8 [99.6, 99.9] / 22.9 (n=50) | 100.0 [100.0, 100.0] / 17.6 (n=50) | 100.0 [100.0, 100.0] / 16.4 (n=50) |
| P2 | 2.8 [2.7, 3.0] / 3.7 (n=50) | 56.0 [55.6, 56.4] / 28.8 (n=50) | 7.6 [7.2, 7.9] / 573.9 (n=50) |
| P3 | 20.2 [19.8, 20.7] / 3.1 (n=50) | 0.7 [0.6, 0.8] / 4960.5 (n=50) | 0.3 [0.2, 0.3] / 20634.3 (n=50) |
| P4 | 20.2 [19.8, 20.7] / 3.1 (n=50) | 0.7 [0.6, 0.8] / 4960.5 (n=50) | 0.3 [0.2, 0.3] / 20634.3 (n=50) |
| P5 | 16.6 [16.3, 17.0] / 5.7 (n=50) | 40.2 [33.2, 47.5] / 512.0 (n=50) | 30.7 [26.0, 35.7] / 1295.5 (n=50) |
| D | 99.8 [99.6, 99.9] / 30.4 (n=50) | 100.0 [100.0, 100.0] / 12.4 (n=50) | 100.0 [100.0, 100.0] / 12.2 (n=50) |
| D-res | 99.5 [99.3, 99.7] / 37.7 (n=50) | 99.9 [99.9, 100.0] / 26.2 (n=50) | 100.0 [100.0, 100.0] / 21.9 (n=50) |
| D-link | 99.8 [99.6, 99.9] / 30.4 (n=50) | 100.0 [100.0, 100.0] / 12.4 (n=50) | 100.0 [100.0, 100.0] / 12.2 (n=50) |
| D-ver | 99.9 [99.9, 100.0] / 19.0 (n=50) | 100.0 [100.0, 100.0] / 12.2 (n=50) | 100.0 [100.0, 100.0] / 12.1 (n=50) |
| D-set | 99.8 [99.6, 99.9] / 30.4 (n=50) | 100.0 [100.0, 100.0] / 12.4 (n=50) | 100.0 [100.0, 100.0] / 12.2 (n=50) |
| D-avail | 99.8 [99.6, 99.9] / 30.4 (n=50) | 100.0 [100.0, 100.0] / 12.4 (n=50) | 100.0 [100.0, 100.0] / 12.2 (n=50) |
| D-part | 100.0 [100.0, 100.0] / 19.9 (n=50) | 100.0 [100.0, 100.0] / 17.3 (n=50) | 100.0 [100.0, 100.0] / 17.3 (n=50) |


#### Availability trace: served within 120 s (%) / median makespan (s) / reps

| Policy | 6 providers | 12 providers | 32 providers |
|---|---|---|---|
| P0 | 97.0 [95.6, 98.1] / 28.0 (n=50) | 95.0 [94.0, 96.0] / 23.0 (n=50) | 99.9 [99.9, 100.0] / 17.3 (n=50) |
| P1 | 91.5 [89.3, 93.6] / 37.8 (n=50) | 88.2 [86.3, 90.1] / 36.2 (n=50) | 99.8 [99.7, 99.9] / 19.3 (n=50) |
| P2 | 3.2 [3.0, 3.3] / 3.7 (n=50) | 43.2 [42.8, 43.5] / 19.5 (n=50) | 6.6 [6.2, 7.0] / 535.8 (n=50) |
| P3 | 18.3 [17.9, 18.8] / 3.1 (n=50) | 0.7 [0.6, 0.8] / 1482.5 (n=50) | 0.3 [0.2, 0.3] / 2600.4 (n=50) |
| P4 | 18.3 [17.9, 18.8] / 3.1 (n=50) | 0.7 [0.6, 0.8] / 1482.2 (n=50) | 0.3 [0.2, 0.3] / 2597.4 (n=50) |
| P5 | 21.0 [20.0, 21.9] / 4.7 (n=50) | 59.9 [56.1, 63.3] / 74.6 (n=50) | 67.8 [63.9, 71.2] / 99.3 (n=50) |
| D | 90.9 [88.5, 93.0] / 44.5 (n=50) | 90.2 [88.5, 92.0] / 31.0 (n=50) | 100.0 [100.0, 100.0] / 15.7 (n=50) |
| D-res | 86.0 [83.1, 88.7] / 53.6 (n=50) | 63.2 [58.8, 67.7] / 89.5 (n=50) | 61.6 [55.0, 68.5] / 102.6 (n=50) |
| D-link | 90.9 [88.5, 93.0] / 44.5 (n=50) | 90.2 [88.5, 92.0] / 31.0 (n=50) | 100.0 [100.0, 100.0] / 15.7 (n=50) |
| D-ver | 93.6 [91.6, 95.4] / 35.6 (n=50) | 89.6 [87.6, 91.6] / 32.9 (n=50) | 100.0 [99.9, 100.0] / 16.1 (n=50) |
| D-set | 90.9 [88.5, 93.0] / 44.5 (n=50) | 90.2 [88.5, 92.0] / 31.0 (n=50) | 100.0 [100.0, 100.0] / 15.7 (n=50) |
| D-avail | 90.5 [88.1, 92.6] / 44.7 (n=50) | 90.1 [88.2, 92.0] / 31.2 (n=50) | 100.0 [100.0, 100.0] / 15.6 (n=50) |
| D-part | 97.6 [96.3, 98.7] / 28.0 (n=50) | 94.6 [93.5, 95.6] / 23.1 (n=50) | 99.9 [99.9, 100.0] / 17.3 (n=50) |


How to read the table:

* **Medians are over completed requests only.** In the 6-provider pool P2, P3, P4 and P5 complete only 3–21 % of
  the requests (in the 12-provider pool P2 and P3/P4 about 60 %). The others are rejected at placement because
  the plan has no calibrated verifier that is independent of the workflow's owners (C5 A4; the reason is
  "verifier: no calibrated, independent verifier" in every case counted on seed 1). Their low makespans
  describe the survivors only. Use the served share.
* **P3 (HEFT) and P4 (HEFT-M) give identical results** in every cell.
* **D-link and D-set match D** (identical summaries on the seeds checked, except small re-placement tie-break differences in the 6-provider trace cells):
  * D-link because every provider has the same access link (`home100m40ms`, no measured matrix);
  * D-set because the settlement fee is 0, with no SOL price.

  So the link and settlement terms are **not exercised** by this grid. D-avail equals D without departures
  (λ = 0).
* Under load, HEFT-type list schedulers (P3/P4) and node-level round robin (P2) saturate from 12 providers up,
  with median makespans of 500–20 000 s past the 3600 s horizon. D, P0, P1 and D-part stay at 12–45 s.

Further paired comparisons (relative difference in median makespan, D vs X, mean [95 % CI]):

| Pool | Availability | D vs D-res | D vs D-part (no partitioning) | D vs P5 (residency-greedy) |
|---|---|---|---|---|
| 6 | none | −19.5 % [−21.2, −17.9] | **+52.3 %** [+48.2, +56.6] | (P5 serves 17 %) |
| 6 | trace | −17.0 % [−18.7, −15.2] | **+59.8 %** [+55.1, +64.7] | (P5 serves 21 %) |
| 12 | none | −52.7 % [−53.5, −51.9] | −28.3 % [−29.9, −26.8] | −88.5 % [−92.1, −84.6] |
| 12 | trace | −61.6 % [−64.6, −58.5] | **+32.8 %** [+27.0, +38.5] | −40.1 % [−46.9, −33.2] |
| 32 | none | −43.9 % [−46.3, −41.6] | −29.2 % [−31.6, −26.8] | −94.9 % [−96.6, −93.1] |
| 32 | trace | −79.3 % [−82.6, −75.8] | −9.0 % [−10.9, −7.0] | −75.8 % [−78.0, −73.8] |

Partitioning (D vs its no-partition ablation D-part, which behaves like P0) helps in the larger pools without
churn. It costs makespan in the 6-provider pool and under churn at 12 providers. In the 6-provider pool the
verification term alone costs D 11.3 s [10.6, 12.1] per request (D vs D-ver).

Model-load time (sum of profiled load times per run, D vs D-res, paired):

| Pool | Availability | D vs D-res |
|---|---|---|
| 6 | none | −50.4 % [−51.6, −49.2] |
| 6 | trace | −35.7 % [−37.4, −34.0] |
| 12 | none | −88.4 % [−89.1, −87.7] |
| 12 | trace | −67.5 % [−68.5, −66.5] |
| 32 | none | −96.2 % [−96.3, −96.1] |
| 32 | trace | −89.7 % [−90.0, −89.3] |

## 3. Frozen hypotheses: simulator analogues (SENSITIVITY ONLY, not tests)

The decision rules are the freeze's, applied to the simulator's numbers. None of these is a test of the
hypothesis. The H2/H3/H4/H7 tests are the testbed's (wpD3); H8's simulator part is the only one the freeze
assigns to the simulator, and it inherits the simulator's sensitivity-only status.

* **H2 (D vs P0: +10 pp served or −10 % median makespan).**
  * The rule is met in the 12- and 32-provider pools without departures: makespan −28.3 % [−29.9, −26.8] and −29.2 % [−31.6, −26.8].
  * It is not met elsewhere:
    * 6 providers: D +52.7 % / +60.0 % slower;
    * 12 providers with the trace: −4.7 pp served, +33.8 % makespan;
    * 32 providers with the trace: −9.0 % [−10.9, −7.0], just short of the 10 % rule.
  * The freeze's H2 is about 12–16 GB caps for W2/W4 and 24 GB for W5. These pools use card-sized caps, so this is only an analogue.
* **H3 (whole-job dispatch throughput ≥ 95 % of D's).** The rule is met in all six cells: P0/D and P1/D are between −0.2 % and +0.8 %. It is uninformative below saturation, where every policy that places a request completes it.
* **H4 (D cuts total model-load time by ≥ 10 % vs D-res).** The rule is met in all six cells: −36 % to −96 % (table above).
* **H7 (verification and settlement terms cost ≤ 5 % of median makespan while the H2 gain exceeds it).**
  * Met in 12 providers without departures (cost 0.23 s, 1.8 %) and in 32 providers, both with and without departures (0.8 % and 0 %).
  * Not met in 6 providers: the cost is 37 % and 20 %, and there is no H2 gain.
  * Not met in 12 providers with the trace: there is no H2 gain.
  * The settlement part is not exercised (fee 0, D-set ≡ D).
* **H8, simulator part (D cuts work lost by ≥ 10 % vs D-avail, synthetic trace).** The rule is **not met** in any pool. Work lost, D vs D-avail:
  * 6 providers: +26.3 % [−3.1, +65.4];
  * 12 providers: +4.5 % [−5.7, +14.6];
  * 32 providers: +0.5 % [−8.4, +10.9].

  Under this trace a sub-job (≤ 90 s) meets a departure with probability of about 5 % (D9 with λ = 1/1848 s), so the departure term rarely changes a placement. The paid-in-full half of H8 is a testbed result (reclaim runs).
* **H10** is not a simulator question (sharing modes, wpD3).

## 4. Economics (read prices only)

Prices: `experiments/configs/prices.json`, the Runpod GPU catalog read on 2026-12-01 (US$/h):

| Card | Community | Secure |
|---|---|---|
| RTX 3090 | 0.22 | 0.50 |
| RTX 4090 | 0.34 | 0.89 |
| RTX 5090 | 0.69 | 1.39 |

The secure prices are also the rates billed for the RunPod passes. **No electricity tariff and no SOL price were
read.** Energy is reported in joules (measured), and both prices appear only as labelled sweeps.

Single-GPU cost per image from the profiles (`economics_wpd5.json`). Warm = sum of node execution times; cold
adds every model's load once.

| Workflow | Device | Warm s/image | Cold s/image | J/image (warm) | US$/image warm, community | Warm, secure | Cold, community |
|---|---|---|---|---|---|---|---|
| W1 | RTX 3090 | 7.9 | 12.5 | 2886 | 0.0005 | 0.0011 | 0.0008 |
| W1 | RTX 4090 | 4.7 | 17.6 | 1815 | 0.0004 | 0.0012 | 0.0017 |
| W1 | RTX 5090 | 3.0 | 11.5 | 1564 | 0.0006 | 0.0012 | 0.0022 |
| W1 | GB10 | 12.3 | 13.9 | 1083 | — | — | — |
| W2 | RTX 3090 | 16.1 | 23.3 | 5963 | 0.0010 | 0.0022 | 0.0014 |
| W2 | RTX 4090 | 8.7 | 30.1 | 3472 | 0.0008 | 0.0021 | 0.0028 |
| W2 | RTX 5090 | 5.9 | 18.5 | 3258 | 0.0011 | 0.0023 | 0.0035 |
| W2 | GB10 | 23.2 | 26.7 | 2030 | — | — | — |
| W3 | RTX 3090 | 32.2 | 36.8 | 11715 | 0.0020 | 0.0045 | 0.0023 |
| W3 | RTX 4090 | 21.3 | 34.2 | 7340 | 0.0020 | 0.0053 | 0.0032 |
| W3 | RTX 5090 | 13.5 | 22.0 | 6432 | 0.0026 | 0.0052 | 0.0042 |
| W3 | GB10 | 50.4 | 52.0 | 4377 | — | — | — |
| W4 | RTX 3090 | 62.3 | 69.0 | 19057 | 0.0038 | 0.0087 | 0.0042 |
| W4 | RTX 4090 | 45.9 | 66.3 | 11964 | 0.0043 | 0.0114 | 0.0063 |
| W4 | RTX 5090 | 32.1 | 44.9 | 10534 | 0.0062 | 0.0124 | 0.0086 |
| W4 | GB10 | 88.5 | 90.9 | 5800 | — | — | — |
| W5 | RTX 3090 | 4.7 | 17.6 | 1700 | 0.0003 | 0.0007 | 0.0011 |
| W5 | RTX 4090 | 2.8 | 22.0 | 1095 | 0.0003 | 0.0007 | 0.0021 |
| W5 | RTX 5090 | 1.9 | 15.9 | 956 | 0.0004 | 0.0007 | 0.0030 |
| W5 | GB10 | 5.4 | 17.4 | 459 | — | — | — |

Settlement cost per sub-job (Devnet fees, lamports; US$ only on a **SOL-price sweep, not a price**):

| Path | Lamports per sub-job | US$ at SOL = 50 | 100 | 300 |
|---|---|---|---|---|
| Release | 25 000 | 0.00125 | 0.0025 | 0.0075 |
| Slash and compensate | 55 000 | 0.00275 | 0.0055 | 0.0165 |

At a SOL price above about US$25, one release fee exceeds the whole warm compute cost of a W1 or
W5 image on a community RTX card (US$0.0003–0.0006). This is the D5 point: settlement does not scale with work,
so cuts must pay for themselves. Electricity at 0.05–0.30 US$/kWh (sweep) adds US$0.00008–0.0005 per W4 image on
the GB10 (5800 J).

Simulated pools (`wpd5_results.json → economics_cloud`): RTX busy time × community price per completed request.

| Pool | D | P0 | P1 |
|---|---|---|---|
| 6 | US$0.00194 | US$0.00197 | US$0.00201 |
| 12 | US$0.00190 | US$0.00210 | US$0.00204 |
| 32 | US$0.00193 | US$0.00207 | US$0.00203 |

D is 2–10 % below P0 per request. The GB10 busy time has no rental price (2–6 s per request) and is excluded.

## 5. C5 model: closed forms vs Monte Carlo (`theory_checks.json`, `fig_wpd5_theory.png`)

n = 200 000 draws per check, seed 20270201. **All 17 checks pass: the closed form lies inside the Monte Carlo 95 % CI.**

* D1, gain per sub-job, × 8 (W4's chain s3 sampler, s23 exact KSampler, s8 VAE tolerance, s26 upscale tolerance, × 2 attacks);
* D2, coalitions of 2 and 3;
* D3, square-root rule vs grid search: V* 0.001040 vs 0.001040;
* D4, fraud at every position with B at the D6 floor: requester pays once, honest providers paid;
* D9–D11 with the exponential model, and D9–D10 by trace replay.

Inputs, with provenance in `c5_params.json`:

* **Measured:** sub-job costs = RTX 4090 warm exec × US$0.34/h (US$0.00012–0.00131 per sub-job), p = 0.1 (freeze), α = 0 (no honest exceedance in calibration), Devnet fees.
* **Illustrative:** the attack parameters (β, r) are the two illustrative attacks of `mc_params_provisional.json`, because wpD4 had not reported.
* **Synthetic:** the departure trace (λ = 1/1848 s; d = 88.5 s, W4 on the GB10).

So D1–D3 check the algebra, not deterrence at measured attack rates. Re-run `tools/wpd5_c5.py` with wpD4's β and q
when they exist. With the illustrative numbers, p* for the upscale sub-job s26 is 1.0. This is a deterrence gap
at p = 0.1 for an attack that saves half the cost and is caught 20 % of the time. It is an illustration, not a
finding.

## 6. Deviations and limitations

1. **Simulator not accepted** (simval p90 35.4 % > 20 %). Everything in sections 2–4 that comes from the simulator is sensitivity only.
2. **Arrival rate** 0.03 requests/s per provider: chosen post-freeze from a probe of one seed (0.012 / 0.03 / 0.06). The freeze sets no rate. The probe runs were deleted.
3. **Latency bound** 120 s: chosen post-freeze (the freeze sets none). Shares at 60 s and 300 s are in the JSON.
4. **Synthetic availability trace** (no public trace converted). D-avail's λ is estimated from the same trace (in-sample).
5. **Money terms 0** in the scheduler (no SOL or electricity price). The settlement term (D-set) and, with a single link profile, the link term (D-link) are not exercised.
6. **Repetitions.** The 07:13 UTC cut to 10 repetitions was withdrawn. All cells have the frozen 50.
   * The Mac slept on battery for about 2.5 h (04:45–07:11 UTC), so runs from before 07:13 were redone.
   * The 32-provider pool ran partly on Spark CPUs. Determinism across platforms was checked.
7. **`daps/sim/engine.py` changed post-freeze:** an added counter (`load_s`); behaviour unchanged, 325 tests pass.
8. **Attack parameters in the C5 checks are illustrative** (wpD4 pending).
9. Committed per run: the manifest only. Summaries and request traces (9 GB) are reproducible and hashed.

## 7. Reproduce

```bash
cd daps
.venv/bin/python tools/wpd5_sim.py run --pools 6 12 32 --reps 50 --workers 7 --tag main   # skips runs already listed
.venv/bin/python tools/wpd5_scrub.py experiments/runs/*-wpD5-sim-*
.venv/bin/python tools/wpd5_results.py --runs experiments/configs/wpD5/runs_all.txt --bound 120 --out docs/ops/2026-12-01-wpD5
.venv/bin/python tools/wpd5_analysis.py --runs experiments/configs/wpD5/runs_all.txt --bound 120
.venv/bin/python tools/wpd5_c5.py --out docs/ops/2026-12-01-wpD5
.venv/bin/python tools/wpd5_econ.py --out docs/ops/2026-12-01-wpD5
```

Figures: see `docs/ops/figures/README.md`. A re-run reproduces each run's `summary_content_sha256` in
`runs_table.csv` (the simulator is deterministic).
