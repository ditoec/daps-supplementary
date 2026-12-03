# G-D2 hand-over (2026-12-01): what the freeze rests on

For Anjas (paper author). Runbook §7 asks for five items before the freeze: the honest-variation report, the
memory-cap check, the simulator validation, the pilot report and a proposed main grid with Spark hours. Under the
operator's 10-hour schedule the freeze was written and hashed by Claude on the operator's approval
(`experiments/configs/freeze_wpD.json`, sha256 `7014c5d1…`, `prereg_wpD.md`; LOG 04:13 UTC); this page is the
evidence it rests on, for your review. Every number below is from logged pre-freeze runs on calibration prompts;
the LOG entry and run IDs are given for each.

## 1. Honest variation (D3.1, `experiments/analysis/hv_nodes.json`)

| Scope | Result | Source |
|---|---|---|
| Unit to unit, six DGX Sparks (GB10), W1–W5 | **Every non-sampler output bitwise equal** to Spark-4: W1 200, W2 180, W3 900, W4 72, W5 80 per Spark | `docs/ops/2026-11-30-wpD0-spark/hv-w{1..5}/`, figure `fig_hv_matrix.png` |
| Across generations (RTX 3090 Ampere, RTX 4090 Ada, RTX 5090 Blackwell, GB10 Blackwell), 18 workflow × device-pair comparisons (5 distinct device pairs) | Deterministic nodes bitwise equal everywhere (Empty*Image/Latent, ImageCompositeMasked, Canny, LatentUpscaleBy, LoadImage). Learned nodes never: CLIP/T5 text encoders rel L2 3e-7 to 8.5e-6 (worst 8.2e-5); VAE decode PSNR median 55–63 dB on Ampere/Ada, 73–77 dB between the two Blackwell devices (worst 48.0 dB); ESRGAN 70–72 dB, bitwise between GB10 and RTX 5090 | `runpod/*/`, `runpod/p2-*/` pair files |
| Sharing (L1-S, W1, 50 prompts) | M1x2, M1x3, M1x4 bitwise equal to M0 (images and trajectories); M3x2 / M3x4 differ on every job (PSNR median 37.9 / 36.3 dB; final-latent rel L2 2.1 % / 3.0 %) | `docs/ops/2026-11-30-wpD0-spark/l1s-sampler-w1/`, `fig_l1s_w1_sharing.png` |

Correction (logged 07:16 UTC, after the freeze): the comparison counts quoted in `freeze_wpD.json` →
`checks_rationale` (CLIPTextEncode 0/1120, VAEDecode 0/620, EmptySD3LatentImage 120/120, "21 device pairs") were
tallied over pair files that included duplicates (the flipped W5 Spark-4/RTX 4090 copy among them). Deduplicated, from
`hv_nodes.json`: CLIPTextEncode 0/1000, VAEDecode 0/560, EmptySD3LatentImage 60/60, 18 comparisons. The worst honest
values, and so the thresholds, are unchanged (8.2e-5, 3.3e-6, 54.7 dB, 48.0 dB). The freeze file is not edited; this
is reported as a deviation.

Consequence (frozen): exact checks for the deterministic nodes, tolerance for text encoders (rel L2 ≤ 5e-4),
VAE decode (PSNR ≥ 40 dB) and ESRGAN (PSNR ≥ 45 dB); H5 is expected to hold.

## 2. Memory-cap check (runbook 6.1)

Spark-4, whole workflow on one worker, caps 32/24/16/12 GB, host-side GPU memory of the worker container
(the GB10 reports GPU memory per process only on the host; `tools/gpu_mem_host.sh`). Every run completed, no OOM.

| Workflow | Peak GPU memory at 32 / 24 / 16 / 12 GB |
|---|---|
| W1 | 9.4 / 9.7 / 9.7 / 8.6 GB |
| W2 | 15.4 / 15.4 / – / 12.7 GB |
| W3 | 9.7 GB (32, 16) |
| W4 | 20.4 / – / 16.8 / 12.7 GB |
| W5 (FLUX.1-schnell) | 33.0 / 25.1 / 16.9 / 12.7 GB — ComfyUI keeps W5 under the cap by offloading |

On the RTX cards (nvidia-smi): W5 peak 23.2 GB (3090, 4090), 29.2 GB (5090); W2 11–12 GB. Profiles: whole-
workflow warm time W1 12.3 s on the GB10 vs 7.9 / 4.7 / 3.0 s on the 3090 / 4090 / 5090, energy per execution
lowest on the GB10 (`fig_profiles_devices.png`). On the GB10, latency did not change between caps of 12 and 32 GB.

## 3. Simulator validation (D2.3)

Run by a separate session on Sparks 3–6 with the new testbed driver (`tools/testbed_run.py`); results in
`simval/` and `experiments/analysis/simval.json` when done. Acceptance (frozen): median ≤ 10 %, p90 ≤ 20 %,
best policy preserved in ≥ 18/20 configurations.

## 4. Pilot

Run after the simulator validation (5 repetitions per cell on a reduced grid, calibration/dev prompts; sizing and
bug-finding only, never reported as a result). Note: the effect-size thresholds were frozen before the pilot.

## 5. Main grid (frozen, compressed by operator decision)

`freeze_wpD.json` → `grids`: wpD3 testbed (Sparks 3–6; W1–W5 × P0/P4/D/D-res/D-ver × caps × home100m40ms × 5 reps
on the test split, plus reclaim and sharing), wpD4 attacks (AD1–AD9 × 20 test jobs, honest controls 20+20,
verifier on the other Spark of the 1–2 pair; Devnet end-to-end W2/W4), wpD5 simulator (pools 6/12/32, 13
policies, availability none/trace, 50 reps). Spark hours: wpD3 about 4–5 h on four Sparks, wpD4 about 4–5 h on
two Sparks, wpD5 CPU only.

## 6. Other inputs to the freeze

* Models: SDXL family and FLUX.1-schnell, sha256 on all six Sparks (`RECOMMENDATIONS.md` §1).
* Links: fabrics 17–58 Gb/s; cross-group only through SSH tunnels, 0.9 Gb/s (`links_measured.json`).
* Devnet settlement per sub-job: release 25,000 lamports / 86,836 CU / 1.03 s; slash + compensate 55,000 /
  145,279 / 1.10 s (`escrow/settlement_devnet.json`).

## 7. What you should review

1. The thresholds and margins in `freeze_wpD.json` → `checks_rationale` (calibration-only; no dev re-tuning across
   generations).
2. Plain `KSampler` checked exact by a same-class verifier only (no cross-generation data for it).
3. The hypothesis rules (effect sizes set without a pilot) and the compressed repetitions.
4. The deviations listed at the end of `prereg_wpD.md`.
