# DAPS figures (candidates for the paper and the thesis)

Every figure here is drawn by a committed script from logged runs; each PNG has a `.json` next to it with the
plotted numbers. **All are pre-freeze** (calibration prompts, before Anjas's G-D2 freeze); the paper's figures
are redrawn from the frozen analysis JSON (runbook §10) once the freeze exists. No attack data exists yet: the
attack study (wpD4, A/F series) starts after the freeze, and its figures will be added here then.

| File | What it shows | Source runs | Script |
|---|---|---|---|
| `fig_links_goodput.png` | wpD0 link matrix: RTT and single-stream goodput per Spark pair (1/50/500 MB); cross-group pairs marked blocked | `20261201-wpD0-links-01` | `tools/linkprobe.py` → `experiments/configs/links_measured.json` |
| `fig_settlement_devnet.png` | Per-sub-job escrow on Solana Devnet: compute units per instruction (a) and time to confirmed per call (b), release vs dispute path | `20261201-wpD1-escrow-devnet-02`, `-03` | `tools/fig_settlement.py` |
| `fig_l1s_w1_sharing.png` | L1-S honest variation of W1 under GPU sharing vs exclusive M0: image PSNR (a), final-latent relative L2 (b); M1x2 bitwise equal | `20261130-wpD2-l1s-*-spark6-01` | `tools/l1s_metrics.py`, `tools/fig_l1s.py` |
| `fig_l1s_w1_image_sheet.jpg` | The same, as images: M0 / M3x2 / M3x4 for selected prompts (worst, median, best PSNR) | same | `tools/l1s_sheet.py` |
| `fig_hv_matrix.png` | Non-sampler outputs bitwise equal to the reference device, per workflow, node type and device: all six Sparks unit to unit (W1–W4, reference Spark-4) and the RTX 3090/4090/5090 cross-generation (W1 against Spark-4, W2 against the RTX 4090), with median PSNR / relative L2 where not equal | `20261130-wpD2-hv-*`, RunPod pass 2026-12-01 | `tools/hv_hash_compare.py`, `tools/hv_pair.py`, `tools/fig_hv_matrix.py` |
| `fig_profiles_devices.png` | Whole-workflow warm time (a) and energy per execution (b), W1–W5, on the DGX Spark (GB10) and the RTX 3090/4090/5090 | `20261130-wpD2-prof-*` (Spark-6 W1/W3, Spark-4 W2/W4 at 32 GB; RunPod pass) | `daps.profile`, `tools/fig_profiles.py` |
| `fig_simval.png` | Simulator validation (D2.3): simulator vs testbed median request latency for 20 configurations (W1–W5; P0/D on the fabric, P4/D on `home100m40ms`; Sparks 3–6), ±20 % band; error median 3.4 %, p90 35.4 %, max 104.7 %, best policy 18/20: not accepted under the frozen bars | `20261201-wpD2-sv-*`, `20261201-wpD2-sim-sv-*` | `daps/analysis/simval.py`, `tools/fig_simval.py` |
| `fig_wpd3_makespan.png` | wpD3 testbed: median request latency (95 % CI) per policy for each (workflow, worker cap) block, Sparks 3–6, `home100m40ms`; filled = test split, hollow = confirmatory H2/H7 cells | `20261201-wpD3-d3-*`, `20261201-wpD3-confirm-*` | `daps/analysis/placement.py`, `tools/fig_wpd3.py` |
| `fig_wpd3_reclaim_sharing.png` | (a) time to yield after owner reclaim from the host GPU memory log (H9 bar 10 s); (b) W4 request latency with one reclaim per point vs no reclaim; (c) W1 sharing throughput gain g_m vs M0 (H10) | `20261201-wpD3-d3-rc-*`, `…-serve-c32-spark4-01`, `20261201-wpD3-share-*` | `tools/reclaim_memyield.py`, `tools/sharing_peakmem.py`, `tools/fig_wpd3.py` |
| `fig_wpd5_capacity.png` | wpD5 simulator, **sensitivity only** (simulator not accepted by simval): share of requests served within 120 s vs pool size (6/12/32 providers, RTX 3090/4090/5090 and GB10 in equal shares), D and the baselines P0–P5, availability none and synthetic trace | `20261201-wpD5-sim-*` (list: `experiments/configs/wpD5/runs_main.txt`, `runs_spark*.txt`) | `tools/wpd5_sim.py`, `tools/wpd5_results.py`, `tools/fig_wpd5_capacity.py` |
| `fig_wpd5_makespan.png` | wpD5 simulator, **sensitivity only**: median request makespan per policy and ablation, per pool size (log scale) | same | `tools/fig_wpd5_makespan.py` |
| `fig_wpd5_worklost.png` | wpD5 simulator, **sensitivity only**: work lost to departures, D vs D-avail, under the SYNTHETIC availability trace, with the paired difference (H8, simulator part) | same | `tools/fig_wpd5_worklost.py` |
| `fig_wpd5_theory.png` | C5 closed forms (D1–D3, D9–D11) against their Monte Carlo estimates, standardized difference; D3 and D4 in the note. Attack parameters ILLUSTRATIVE, trace SYNTHETIC | `docs/ops/2026-12-01-wpD5/c5_params.json` (profiles, Devnet settlement runs) | `tools/wpd5_c5.py`, `tools/fig_wpd5_theory.py` |

Pending (data being collected in the second session, 2026-12-01):

* W5 (FLUX.1-schnell) on the Sparks (models still being staged) and W3/W4/W5 cross-generation;
* memory-cap residency on the GB10 (no usable memory reading inside the container yet; see LOG 2026-12-01 00:55);
* L1-S M1x3 and M1x4 (need a production quiet window on a Spark).

Regenerate:

```bash
cd daps
.venv/bin/python tools/wpd5_results.py --runs experiments/configs/wpD5/runs_all.txt --bound 120 --out docs/ops/2026-12-01-wpD5
for f in capacity makespan worklost; do .venv/bin/python tools/fig_wpd5_$f.py docs/ops/2026-12-01-wpD5/wpd5_results.json --out docs/ops/figures/fig_wpd5_$f.png; done
.venv/bin/python tools/wpd5_c5.py --out docs/ops/2026-12-01-wpD5 && .venv/bin/python tools/fig_wpd5_theory.py docs/ops/2026-12-01-wpD5/theory_checks.json --out docs/ops/figures/fig_wpd5_theory.png
.venv/bin/python tools/fig_settlement.py experiments/runs/20261201-wpD1-escrow-devnet-02 experiments/runs/20261201-wpD1-escrow-devnet-03 --out docs/ops/figures/fig_settlement_devnet.png
.venv/bin/python tools/fig_l1s.py docs/ops/2026-11-30-wpD0-spark/l1s-sampler-w1 --out docs/ops/figures/fig_l1s_w1_sharing.png
```
