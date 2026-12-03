# H2 extension: do discrete cards that must offload gain from splitting? (2026-12-01/02, exploratory)

**Status.** Exploratory and post-freeze, on the **dev split** (`artifact/experiments/configs/prompts_dev.txt`).
It does **not** change the frozen H2 verdict, which is "not supported" on the pre-registered Spark grid
(`experiments/analysis/placement.json`, test and confirmatory splits; `freeze_wpD.json` sha256 `7014c5d1…` untouched).
Operator decision "Yes, start now" (2026-12-02 WIB). Plan and exact steps: [`plan.md`](plan.md). Every action:
`docs/ops/LOG.md` (18:21–20:10 UTC on 2026-12-01).

## Why this extension

On the Sparks a memory cap costs little, because ComfyUI offloads into unified memory, so whole-workflow dispatch (P0)
stayed viable at 12 GB and splitting (D) had nothing to relieve. The first mixed pool (E5, `../2026-12-01-gaps/`)
failed the other way: internet links made every hand-off expensive. This run tests the condition H2 was written for:
discrete consumer cards that offload over PCIe, joined by a LAN-latency private network.

## Design

| Item | Choice |
|---|---|
| Pool | 4 × RTX 4090 (Secure cloud, EU-RO-1), global networking; **no port published**, workers and coordinator use the pods' private addresses only (RFC 1918) |
| Coordinator | on pod1 (it also hosts a worker) |
| Verifier | verify-only planning provider of device `spark` (frozen calibrated pairs hold `rtx4090 → spark`) |
| Caps | W2 and W4 at an emulated **12** and **16** GB (worker `--cap-gb`: ComfyUI `--reserve-vram (total − cap)` plus a per-process CUDA allocation cap); W5 at the natural **24 GB** card (planner cap 24, worker cap 23.5 = the card) |
| W5 only at 24 GB | the FLUX sampler needs 23.78 GB (profile): neither P0 nor D can place W5 at 12 or 16 GB, by the planner's own rule |
| Policies | P0 (whole workflow), D, D-ver (frozen, unchanged), **D-cal** (new, post-freeze) |
| Cells | 20 (W2, W4 × 2 caps + W5) × 10 requests, closed loop, every cell starts cold (`/free` on all workers), seeded trace, random cell order within a block (seed 20261202) |
| Inputs measured on the pool before the grid | links (6 pairs, TCP), per-node profiles on the emulated caps (nvidia-smi peak memory), D-cal parameters |

**What the emulation is and is not.** A 24 GB card capped to 12 or 16 GB reproduces what the frozen H2 is about: the
model-management pattern (offload and reload) and the offload traffic over PCIe of a smaller card. It does not
reproduce a smaller card's memory bandwidth or L2 cache, the host has 61 GB of RAM for offloaded weights (a
home PC may have less), and the cap is a process-level cap on a card that has the full 24 GB.

**D-cal.** D with two measured terms (`daps/policies/daps_cal.py`, `tools/dcal_probe.py`): a hand-off costs
`o_ho + n_rtt·RTT + bytes/goodput` (D: `RTT/2 + bytes/goodput`) and a new sub-job on a provider adds `o_sj`.
Measured on the pool before the grid (`dcal_measure_pod3to4.json`, `dcal_params.json`): `o_sj` = 0.051 s (wall minus
exec of the trivial sub-job, the 0.05 s polling interval), `o_ho` = 0 (a push through `daps.handoff` is within 1 ms of D's
own transfer term), `n_rtt` = 0.5. So on this pool D's transfer model is already right, and D-cal differs from D by
50 ms per new sub-job only.

**Network.** Six pod pairs: RTT 0.17–0.27 ms, goodput **96 Mb/s each way** (1 MB and 50 MB). The private network of
this cloud is capped near 100 Mb/s per pair: LAN latency with the bandwidth of a home line.

## Results (dev prompts, 10 requests per cell, closed loop, the first request of every cell starts cold)

`results_h2ext.json` holds every number below; figure `fig_h2ext_makespan.png`; run folders
`experiments/runs/20261201-wpD3-h2x-*`. Latency is the coordinator's job_received to job_done. Intervals: bootstrap 95 %
(10,000 resamples, seed 20261202). "Planned" is the frozen planner's own estimate of the request (median `est_makespan_s`).

| Workflow, cap | Policy | K | n | Median latency, s [95 % CI] | vs P0 [95 % CI] | Planned (frozen model), s | Rule met |
|---|---|---|---|---|---|---|---|
| W2, 12 GB | P0 | 1 | 10 | 8.12 [7.93, 8.34] | – | 18.8 | – |
| W2, 12 GB | D | 6 | 10 | 8.01 [7.76, 8.09] | −1.4 % [−5.6, +1.3] | 11.1 | **no** |
| W2, 12 GB | D-ver | 6 | 10 | 7.97 [7.75, 8.06] | −1.9 % [−6.0, +1.2] | 11.1 | **no** |
| W2, 12 GB | D-cal | 6 | 10 | 7.87 [7.73, 8.20] | −3.2 % [−7.0, +1.9] | 11.1 | **no** |
| W2, 16 GB | P0 | 1 | 10 | 7.92 [7.69, 8.14] | – | 12.9 | – |
| W2, 16 GB | D | 6 | 10 | 7.95 [7.77, 8.27] | +0.4 % [−4.1, +6.2] | 10.8 | **no** |
| W2, 16 GB | D-ver | 6 | 10 | 7.97 [7.77, 8.73] | +0.6 % [−4.1, +9.2] | 10.8 | **no** |
| W2, 16 GB | D-cal | 6 | 10 | 8.02 [7.87, 8.22] | +1.3 % [−2.5, +5.8] | 10.8 | **no** |
| W4, 12 GB | P0 | 1 | 10 | 31.67 [31.44, 33.86] | – | 50.5 | – |
| W4, 12 GB | D | 5 | 10 | 33.81 [33.47, 41.20] | +6.8 % [+2.8, +29.9] | 50.5 | **no** |
| W4, 12 GB | D-ver | 5 | 10 | 37.79 [33.70, 41.34] | +19.4 % [+5.9, +30.8] | 50.5 | **no** |
| W4, 12 GB | D-cal | 5 | 10 | 33.42 [33.23, 34.14] | +5.6 % [−1.2, +7.9] | 50.5 | **no** |
| W4, 16 GB | P0 | 1 | 10 | 30.96 [30.72, 31.11] | – | 56.7 | – |
| W4, 16 GB | D | 5 | 10 | 34.27 [33.57, 35.91] | +10.7 % [+8.4, +16.0] | 56.7 | **no** |
| W4, 16 GB | D-ver | 5 | 10 | 33.16 [32.90, 33.36] | +7.1 % [+6.2, +8.1] | 56.7 | **no** |
| W4, 16 GB | D-cal | 5 | 10 | 34.32 [34.18, 34.67] | +10.9 % [+10.3, +12.4] | 56.7 | **no** |
| W5, 24 GB | P0 | 1 | 10 | 4.05 [3.98, 4.35] | – | 11.5 | – |
| W5, 24 GB | D | 4 | 10 | 16.12 [16.03, 16.19] | +298.1 % [+270.6, +304.6] | 11.9 | **no** |
| W5, 24 GB | D-ver | 4 | 10 | 16.21 [16.12, 16.26] | +300.2 % [+272.6, +306.5] | 11.9 | **no** |
| W5, 24 GB | D-cal | 4 | 10 | 16.26 [16.21, 16.38] | +301.6 % [+274.5, +309.0] | 11.9 | **no** |

**The frozen H2 rule (a median makespan cut of at least 10 % against P0; the served share is 100 % everywhere) is met in 0 of 5
cells by D and in 0 of 5 by D-cal** (D-ver likewise). The pre-registered H2 verdict stays "not supported"; this
extension gives no support for H2 on a pool of discrete cards either.

### What the numbers say

1. **The emulated small caps did not force an offload that costs time.** P0 runs W2 in 8.1 s at 12 GB and 7.9 s at
   16 GB, W4 in 31.7 s and 31.0 s (2–3 % apart). The profiled peaks (nvidia-smi, per node) are 11.1–11.4 GB at the 12 GB
   cap and up to 12.0 GB at the 16 GB cap, so the SDXL-class nodes fit inside the smaller cap and a request never has to
   swap a whole model. There is little for splitting to relieve at these caps. A card below about 8 GB (where one node's
   models no longer fit) was not tested; that is where splitting might be needed rather than optional.
2. **Splitting did not shorten any of these workflows.** W2 (K = 6) matches P0 within ±3 %; W4 (K = 5) is 6–11 % slower;
   W5 (K = 4) is about four times slower (16.1 s against 4.05 s). The chains are sequential after the text encoders, so
   there is no parallelism to gain, while every cut sends a hand-off over a link of 96 Mb/s (W4: 14 MB per cut, about 1.2 s;
   W5: 9.4 MB, about 0.8 s).
3. **The planner's model is wrong for P0, and that is what makes D look good on paper.** The frozen planner predicts P0 at
   18.8 s for W2 at 12 GB (measured 8.1 s) and 50.5 s for W4 (31.7 s measured), because the coordinator plans every request
   from an empty residency, so P0 is charged a cold load of every model each time. D's own estimate is also high, but
   less (11.1 s planned, 8.0 s measured for W2): the planner expected a 41 % cut for W2 at 12 GB and the machines gave
   1 %. For W5 it is the other way: D planned 11.9 s, measured 16.1 s. This is the warm-residency error already found in
   the pre-registered simulator validation (gap E3), now seen on a testbed that does not use the simulator.
4. **D-ver and D-cal are replicates of D in this pool.** An offline check on the measured inputs gives identical
   node-to-provider assignments for D, D-ver and D-cal in all five cells, and the D-cal terms measured on the pool are
   o_sj = 0.051 s and o_ho = 0 (D's transfer term already predicts a push to within 1 ms at 96 Mb/s and 0.17 ms RTT), so
   D-cal cannot differ from D by more than 50 ms per new sub-job. Their spread is the run-to-run noise at one plan: up to
   12 % for W4 at 12 GB (D 33.8 s, D-ver 37.8 s, D-cal 33.4 s), as large as the D-against-P0 difference in that cell.
5. **Network.** The private network is capped near 96 Mb/s per pair (RTT 0.17–0.27 ms). A faster link would shrink the
   hand-off cost, but would not create parallelism in these workflows; that is reasoning from the structure of W2, W4
   and W5, not a measurement. W3 (four parallel prompt branches) is the only workflow that gained from splitting in the
   pre-registered grid (−53 %) and was not part of H2.

## Deviations and incidents (all in `docs/ops/LOG.md`)

* **W5 only at 24 GB** (planner evidence above), not at 12 and 16 GB; the planner cap is the nominal 24 GB and the worker
  cap is 23.5 GB (the card reports 23.52 GiB).
* **D-ver and D-cal were run although their plans equal D's** (offline check before the grid), as replicates; all four policies have 10 requests.
* **A single pair for the D-cal fit** (pod3 → pod4, 20 repetitions, three sizes): a second planned measurement (pod1 → pod2) was not run.
* **The first start of the pods looped**: with global networking the first container start cannot resolve the relay's
  name and the container exits before RunPod's network sidecar attaches; fixed by a retrying start command
  (`update-pod`), about US$0.12 lost.
* **The W5 profile failed twice** (cap above the card's memory; a dot in a run name), fixed in `h2_pod.sh`, which was
  hot-patched on the pods from the relay; the failed attempts are kept as run folders (`…profwrap-w5-c23.5-pod3-01`).
* **Link probes ran while three pods profiled** (CPU load, not GPU), pair by pair, two at a time.
* **The coordinator ran on pod1**, which also hosts a worker (the coordinator is light; its CPU use was not measured).
* Dev prompts only; exploratory; the freeze file, `prereg_wpD.md` and the thresholds are untouched; D and D-ver are the frozen policies.

## Cost

Balance US$19.97 before the first create (18:21 UTC) and US$14.23 after deleting everything (19:57 UTC): **about US$5.74**
(4 × RTX 4090 Secure at US$0.89/h, one CPU relay at US$0.12/h, 1 h 36 min). RunPod's billing report lags the balance.
Pods and network volumes were read back after deletion: none left. The queued-pod list still shows the resolved or
cancelled queue entries of the earlier E4/E5 run.

## Files

| File | What it holds |
|---|---|
| [`plan.md`](plan.md) | design and exact steps |
| `results_h2ext.json`, `fig_h2ext_makespan.png` / `.json` | results, intervals, the frozen rule per cell |
| `grid_h2_c12.json`, `grid_h2_c16.json`, `grid_h2_c24.json` | the three block grids |
| `links_h2.json` | measured links, labels only |
| `profiles_h2_c12.json`, `profiles_h2_c16.json`, `profiles_h2_c24.json` | per-node profiles on the emulated caps (c24 = worker cap 23.5) |
| `dcal_params.json`, `dcal_measure_pod3to4.json` | D-cal parameters and the raw micro-benchmarks they come from |
| `logs/` | coordinator logs per block and the pods' controller logs (private addresses scrubbed) |
| `experiments/runs/20261201-wpD3-h2x-*`, `…-h2ext-*` | cell, profile and worker run folders (sanitized; `scrub_pod_hosts.py --private --check` clean) |
| `daps/policies/daps_cal.py`, `tools/dcal_probe.py`, `tools/h2_pod.sh`, `tools/h2ext.py`, `tools/h2ext_report.py` | code, with tests |
| `docs/ops/catalog/runs.csv` | +25 rows |
