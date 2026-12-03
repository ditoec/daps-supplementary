# Simulator validation (runbook 6.4, D2.3), 2026-12-01

Testbed vs simulator, 20 configurations, against the acceptance bars frozen in
`experiments/configs/freeze_wpD.json` (`simulator_acceptance`, sha256 7014c5d1…): median error ≤ 10 %,
90th-percentile error ≤ 20 %, best policy preserved in at least 18 of 20 configurations.
Calibration prompts only (`prompts_cal.txt`); the test split was not used.

**Result: not accepted.** Median error 3.4 % (passes), 90th percentile 35.4 % (fails; maximum 104.7 %),
best policy preserved in 18/20 configurations (passes, exactly at the bar). By the frozen rule
(`"above"`), simulator-only results (wpD5) are shown only as a sensitivity check, not as indicative results.

Result file: `experiments/analysis/simval.json` (carries the freeze hash). Figure: `docs/ops/figures/fig_simval.png`
(+ `fig_simval.json`).

## Set-up

* **Testbed**: one DAPS worker per Spark 3–6 (GB10) on the 200 Gb fabric, ComfyUI memory cap 32 GB, started by
  `tools/worker_smoke.py serve` in a host-network container (runs `20261201-wpD2-simval-serve-spark{3..6}-01`).
  The coordinator ran on Spark-4 (`tools/testbed_run.py`, runs `…-simval-coord-01` (smoke cell) and `…-simval-coord-03`).
  Each cell starts cold (`/free` on every worker), then runs its requests one after another (closed loop).
  Latency is measured from `run_job` call to return (plan, dispatch, hand-offs, execution).
  For `home100m40ms` cells, every inbound hand-off goes through the receiving worker's user-space shaper
  (100/100 Mb/s, 40 ms added RTT). `fabric` cells use the direct fabric port.
* **Simulator**: `daps.simrun` with `sim_configs/<cell>.json`, the same pool (4 Sparks + a verify-only planning
  provider), caps, link profile, seed 11, arrival rate 0.002/s and horizon as the testbed trace. Fabric cells use
  `experiments/configs/links_measured.json`, and home cells use the access profile. Both sides use the same merged profiles
  `profiles_spark.json` (cap-32 Spark profiles W1–W5, `tools/merge_profiles.py`) and the same planning
  verification config `verification_simval.json` (sampling rate 0, no settlement costs).
* **Comparison**: the first N requests of both runs (same job ids: N = 4, W4 3), median latency per configuration.
  Error = |sim − testbed| / testbed. Best policy, per (workflow, link profile) group: within the larger testbed
  spread (IQR / median) of the group, at least 5 %; a configuration agrees when it is best in both or in neither
  (`daps/analysis/simval.py`).
* Grid (`grid_simval.json`): P0 and D on the fabric, P4 (HEFTM) and D on `home100m40ms`, W1–W5.
  Pairs: `pairs.json`.

## Per configuration

| Cell | W | Policy | Links | N | Testbed median (s) | Sim median (s) | Error | Best policy agrees |
|---|---|---|---|---|---|---|---|---|
| sv-w1-p0-fab | W1 | P0 | fabric | 4 | 12.33 | 12.27 | 0.5% | yes |
| sv-w2-p0-fab | W2 | P0 | fabric | 4 | 23.13 | 23.29 | 0.7% | yes |
| sv-w3-p0-fab | W3 | P0 | fabric | 4 | 49.86 | 51.23 | 2.8% | yes |
| sv-w4-p0-fab | W4 | P0 | fabric | 3 | 89.16 | 88.53 | 0.7% | yes |
| sv-w5-p0-fab | W5 | P0 | fabric | 4 | 6.13 | 12.54 | 104.7% | **no** |
| sv-w1-p4-home | W1 | P4 | home100m40ms | 4 | 12.82 | 12.34 | 3.8% | yes |
| sv-w2-p4-home | W2 | P4 | home100m40ms | 4 | 24.80 | 23.39 | 5.7% | yes |
| sv-w3-p4-home | W3 | P4 | home100m40ms | 4 | 23.25 | 17.58 | 24.4% | yes |
| sv-w4-p4-home | W4 | P4 | home100m40ms | 3 | 91.67 | 88.56 | 3.4% | yes |
| sv-w5-p4-home | W5 | P4 | home100m40ms | 4 | 9.54 | 12.54 | 31.5% | **no** |
| sv-w1-d-home | W1 | D | home100m40ms | 4 | 12.52 | 12.34 | 1.4% | yes |
| sv-w2-d-home | W2 | D | home100m40ms | 4 | 24.09 | 23.27 | 3.4% | yes |
| sv-w3-d-home | W3 | D | home100m40ms | 4 | 23.22 | 17.58 | 24.3% | yes |
| sv-w4-d-home | W4 | D | home100m40ms | 3 | 90.32 | 88.61 | 1.9% | yes |
| sv-w5-d-home | W5 | D | home100m40ms | 4 | 9.42 | 6.09 | 35.4% | yes |
| sv-w1-d-fab | W1 | D | fabric | 4 | 12.46 | 12.27 | 1.6% | yes |
| sv-w2-d-fab | W2 | D | fabric | 4 | 23.56 | 23.16 | 1.7% | yes |
| sv-w3-d-fab | W3 | D | fabric | 4 | 15.62 | 13.56 | 13.2% | yes |
| sv-w4-d-fab | W4 | D | fabric | 3 | 89.03 | 88.53 | 0.6% | yes |
| sv-w5-d-fab | W5 | D | fabric | 4 | 9.12 | 5.40 | 40.8% | yes |

Every request on both sides finished (no refusals, no timeouts). Run ids: testbed `20261201-wpD2-<cell>-01`,
simulator `20261201-wpD2-sim-<cell>-01`.

## Where the simulator is wrong (observations; causes are likely, not proven)

1. **W5 (FLUX.1-schnell) memory residency.** The four W5 configurations hold the four largest errors (31–105 %),
   and they reverse the sign between policies. The testbed runs W5 on one worker faster than split (P0 6.1 s
   against D 9.1–9.4 s). The simulator predicts the opposite (P0 12.5 s, D 5.4–6.1 s).
   The simulator's unsplit time exceeds its split time by 7.1 s, which is about the profiled load times of FLUX (4.0 s) plus T5-XXL (2.9 s).
   This fits its all-or-nothing LRU residency: FLUX 23.8 GB plus T5 9.8 GB exceed the 32 GB cap, so it reloads both
   on every request. ComfyUI on the testbed instead keeps them, offloading partially. The simulator also
   under-predicts W5 split runs (5.4–6.1 s against 9.1–9.4 s).
2. **Many hand-offs over the shaped home link.** W3 (K = 9) on `home100m40ms`: testbed 23.2 s, simulator 17.6 s
   (24 %), for both P4 and D. W3 on the fabric is 13 %. The simulator charges RTT/2 + bytes/rate per hand-off.
   The testbed's shaper and HTTP hand-off add per-transfer overhead (several round trips per transfer at 40 ms),
   which this model leaves out.
3. W1, W2, W4 (one to six sub-jobs, compute-bound) are within 0.5–5.7 %.

Without W5 (16 configurations, exploratory, not the frozen test): median 2.3 %, 90th percentile 24.3 %, maximum
24.4 %. The 90th percentile would still fail, because of W3 on the home link.

## Limitations

* N is small (4 requests, W4 3) and each cell has one cold first request. The median uses the warm requests.
  The simulator also charges the first request's model loads, from the profiles' cold-minus-warm times.
* Testbed and simulator use different prompts (calibration prompts against the simulator's placeholder).
  Latency of these fixed-step workflows does not depend on the prompt text.
* The verify-only provider and sampling rate 0 make plans feasible without re-execution. Verification cost is not part of this validation.
* The shaper shapes only each receiver's inbound side. With every provider on the same profile, this matches the
  simulator's min(up, down) rate.
* The coordinator first failed on the Sparks' older deployed `links_measured.json` (cross-group pairs without
  goodput). The repository's current file was passed with `--links`, and it is the same file the simulator used.

## For Anjas to decide

* The frozen rule applies as written: the simulator is not accepted, so wpD5 results go in as a sensitivity analysis only.
  Alternatively, a simulator fix (partial-offload residency for models above the cap, per-hand-off overhead) could be
  validated in a new, separately labelled simval round. That would be a post-freeze deviation and must be reported as one.
* The operational definition of "ties within the testbed's own spread" used here (IQR / median of the group's cells, at
  least 5 %) is an implementation choice. The freeze does not define it.
