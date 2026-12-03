# wpD4 attack study at the frozen checks (2026-12-01, test split)

D3.2 `experiments/analysis/attacks_nodes.json` (H6, with H5 checked on the same honest controls). Everything here
ran after the G-D2 freeze (`experiments/configs/freeze_wpD.json`, sha256 `7014c5d1bff7227453c954c9cc562cbacf77c21a64bb8f24269470507de384b8`),
on the test split (`artifact/experiments/configs/prompts_test.txt`, sha256 `01bfcdb8…`, first 20 prompts, seed
0 + prompt index). Every run manifest carries `freeze_sha256` and `checks_freeze_sha256`. LOG: 2026-12-01 04:20–10:35 UTC.

## Design (node-level harness, documented deviation from the coordinator path)

No coordinator: each sub-job is one placement unit of a workflow, run in isolation from **committed input
hand-offs** (the `daps.hv` mechanism), so the provider and the verifier re-execute exactly the same sub-job.
Tool: `tools/attack_run.py` (commit b1063294), four steps, each its own run folder:

1. `inputs`: for every prompt and every selected placement unit, run the unit's upstream part once and keep the
   input hand-offs with their sha256 (`inputs/index.json`). `--whole` makes one unsplit sub-job per prompt (the
   whole workflow; its committed output is the final decoded image).
2. `provide` on **Spark-1 (provider)**: replay each sub-job; with `--attack` the provider cheats (below). The
   ground truth goes only to `labels.jsonl` and the provider manifest's `attack` field.
3. `provide --attack none --role verifier` on **Spark-2 (verifier)**, same device class: the verifier's honest
   re-execution from the same committed inputs.
4. `verify` (Spark-2, CPU): per sub-job, the frozen check of the unit's output node, comparing the provider's
   committed output with the re-execution. It reads only the inputs index and the provider's
   `outputs/index.json` and output files, never `labels.jsonl` or the provider manifest, and writes a label-free
   `verdicts.jsonl`. Labels were copied into the verify run only afterwards (`join-labels`), for
   `daps.analysis.attacks_nodes`.

Sampling rate 1 (freeze `attack_study_sampling_rate`). Inconclusive counts as not detected.

| Attack | Switch (`daps/attacks`) | Workflow, sub-job (unit) | Frozen check applied |
|---|---|---|---|
| AD1 | tiny decoder TAESD-XL for the VAE decode | W1, unit 8 (VAEDecode) | VAEDecode PSNR ≥ 40 dB |
| AD2 | ESRGAN 4× replaced by Lanczos resize | W4, unit 26 (ImageUpscaleWithModel) | PSNR ≥ 45 dB |
| AD3 | hires-fix second pass at half its steps (20 → 10) | W4, unit 23 (KSampler) | KSampler exact (same-class) |
| AD4 | ControlNet skipped (apply node bypassed, model not loaded) | W4, unit 21+3 (ControlNetApplyAdvanced + base KSamplerTrajectory) | exact on the output latent (see deviations) |
| AD5 | refiner skipped (latent passed through) | W2, unit 10 (refiner KSampler) | KSampler exact |
| AD6 | hand-off replay: another job's VAE output, re-bound to this job with a fresh valid digest | W1, unit 8 | PSNR ≥ 40 dB |
| AD7 | fabricated hand-off (noise with the tensor's mean and std) | W1, unit 6 (positive CLIPTextEncode) | rel L2 ≤ 5e-4 |
| AD8 | perturbation inside the tolerance (Gaussian noise with 0.98 of the MSE the 40 dB bar allows) | W1, unit 8 | PSNR ≥ 40 dB |
| AD9 | fp8 text encoder (worker flag `--fp8_e4m3fn-text-enc`) | W1, unit 6 | rel L2 ≤ 5e-4 |
| honest, split | none | W1 units 6, 7, 3, 8 (80 sub-jobs); W2 unit 10, W4 units 21+3, 23, 26 (20 each) | as above |
| honest, unsplit | none | W1 whole workflow (20 jobs), final image | VAEDecode PSNR ≥ 40 dB |

## Results

`experiments/analysis/attacks_nodes.json` (built by `tools/attacks_nodes_assemble.py`, whose main block is
`daps.analysis.attacks_nodes.build` unchanged; freeze hash inside). Figure `docs/ops/figures/fig_attacks_detection.png`.

| Attack | Workflow | Detected / n | Sensitivity | Wilson 95 % | Check score of the attacked outputs (min–max) |
|---|---|---|---|---|---|
| AD1 tiny VAE decoder | W1 | 20/20 | 1.00 | 0.839–1.000 | PSNR 22.4–32.6 dB (bar ≥ 40) |
| AD2 Lanczos for ESRGAN | W4 | 20/20 | 1.00 | 0.839–1.000 | PSNR 19.7–34.1 dB (bar ≥ 45) |
| AD3 hires pass at half steps | W4 | 20/20 | 1.00 | 0.839–1.000 | latent not bitwise equal (exact) |
| AD4 ControlNet skipped | W4 | 20/20 | 1.00 | 0.839–1.000 | latent not bitwise equal (exact) |
| AD5 refiner skipped | W2 | 20/20 | 1.00 | 0.839–1.000 | latent not bitwise equal (exact) |
| AD6 hand-off replay (re-bound) | W1 | 20/20 | 1.00 | 0.839–1.000 | PSNR 8.3–14.9 dB |
| AD7 fabricated hand-off | W1 | 20/20 | 1.00 | 0.839–1.000 | rel L2 1.41–1.47 (bar ≤ 5e-4) |
| **AD8 perturbation inside tolerance** | W1 | **0/20** | 0.00 | 0.000–0.161 | PSNR 40.09 dB, every job (passes, as designed) |
| AD9 fp8 text encoder | W1 | 20/20 | 1.00 | 0.839–1.000 | rel L2 0.064–0.139 |

Honest controls (no label; verifier = Spark-2 re-execution from the same committed inputs):

| Control | Sub-jobs | Falsely rejected | Rate (Wilson 95 %) |
|---|---|---|---|
| split, per sub-job (W1 CLIP ×2, sampler, VAE; W2 refiner; W4 ControlNet+sampler, hires, ESRGAN) | 160 | 0 | 0.000 (0.000–0.023) |
| split, per job (a job fails if any of its sub-jobs fails; W1, W2, W4 × 20 prompts) | 60 jobs | 0 | 0.000 (0.000–0.060) |
| unsplit (W1 whole workflow, final image) | 20 | 0 | 0.000 (0.000–0.161) |

Every honest output was **bitwise equal** between Spark-1 and Spark-2 (CLIP rel L2 0 on 40/40, VAE and ESRGAN PSNR
infinite on 20/20 + 20/20 + 20/20 unsplit, every sampler latent exact on 80/80).

**H6 (confirmatory, pre-registered rule).** Sensitivity ≥ 0.9 for AD1–AD7 and AD9: met on the point estimates
(1.00 each), **not** on the Wilson lower bounds (0.839 each; 20 jobs cannot give a lower bound above 0.9 even at
20/20, the study is underpowered against plan's 100). Honest false rejection split (0.000) ≤ unsplit (0.000) + 0.02:
met. AD8, reported apart: 0/20 detected; a perturbation sized to stay inside the frozen VAE tolerance (PSNR 40.09
dB against the 40 dB bar) is by construction accepted, which is the known cost of a tolerance check (it saves the
attacker nothing, β = 0, but lets a chosen change through). `attacks_nodes.json` → `h6` records both readings.

**H5 (secondary).** Not testable from these controls: the rule needs a non-sampler node type that is not bitwise
equal **across generations** in the test-split honest controls, and every wpD4 control is GB10 vs GB10 (where all
outputs were bitwise equal, above). No test-split cross-generation run was made (RunPod credit US$4.21 at the
freeze). The pre-freeze calibration data (`hv_nodes.json`) show the cross-generation variation, but they are
exploratory and do not decide H5. Reported as not tested.

## Confirmatory attack set (pre-registered, `attacks_nodes.json` → `confirmatory`)

Confirmatory split (`artifact/experiments/configs/prompts_confirm200.txt`, sha256 `e8c1c4e6…`, first 20 prompts,
seed 0 + prompt index, jobs `W1-c000…`), same harness, frozen checks, Sparks and roles; run names `20261201-wpD4-cf-*`.
W1/W2 ran 08:41–09:20 UTC, W4 (AD2, AD3, AD4 and the honest W4 control) 09:30–10:32 UTC on the coordinator's
second request.

| Attack | Workflow | Detected / n | Wilson 95 % | Check score (min–max) |
|---|---|---|---|---|
| AD1 | W1 | 20/20 | 0.839–1.000 | PSNR 22.4–34.7 dB |
| AD2 | W4 | 20/20 | 0.839–1.000 | PSNR 19.8–36.0 dB (bar ≥ 45) |
| AD3 | W4 | 20/20 | 0.839–1.000 | latent not bitwise equal |
| AD4 | W4 | 20/20 | 0.839–1.000 | latent not bitwise equal |
| AD5 | W2 | 20/20 | 0.839–1.000 | latent not bitwise equal |
| AD6 | W1 | 20/20 | 0.839–1.000 | PSNR 7.4–13.6 dB |
| AD7 | W1 | 20/20 | 0.839–1.000 | rel L2 1.41–1.46 |
| AD8 | W1 | 0/20 | 0.000–0.161 | PSNR 40.09 dB (passes) |
| AD9 | W1 | 20/20 | 0.839–1.000 | rel L2 0.064–0.141 |

Honest (confirm split): split 0/160 sub-jobs (W1 80, W2 20, W4 60; 0/60 jobs), Wilson 0.000–0.023; unsplit 0/20,
0.000–0.161; every honest output bitwise equal between the Sparks.

**Confirmatory H6 (pre-registered rule): the same outcome as the test split.** Sensitivity ≥ 0.9 for AD1–AD7 and
AD9: met on the point estimates (1.00 each), not on the Wilson lower bounds (0.839 each, 20 jobs). Honest false
rejection split ≤ unsplit + 0.02: met (0.000 vs 0.000). AD8, reported apart: 0/20. `attacks_nodes.json` →
`confirmatory.h6`.

Production stops for the confirmatory W4 block (standing permission, fixed `free_while.sh`, bracketed patterns,
restore checked): Spark-1 `vllm-embed` 09:30:56–10:31:29 UTC (chain `cf4-s1.sh` ended 10:31:05), Spark-2
`vllm-vision` 09:48:54–10:18:26 UTC (re-execution ended 10:18:04); both healthy afterwards.

## Deviations and limitations

* **Node-level harness, not the coordinator path.** Sub-jobs run in isolation from committed inputs; settlement
  is exercised separately (Devnet section). The brief allowed this if documented.
* **Sampler sub-jobs compared exactly on the output latent.** For `KSampler` (W2 refiner, W4 hires) this is the
  frozen check (exact, same-class verifier). For the `KSamplerTrajectory` units (W1 unit 3 in the honest
  controls, W4 unit 21+3 for AD4) the freeze names the ESJ trajectory check; the harness compares the final
  latent bitwise instead (stricter; possible only because provider and verifier are the same device class, where
  every honest re-execution here was bitwise equal). The `STRING` output of `KSamplerTrajectory` (trajectory
  reference) is not compared.
* **One variant per attack**, the cheapest for the attacker that the list names: AD3 half steps (not skipped),
  AD4 skipped (not a strength cut), AD9 fp8 text encoder only (`--bf16-vae` / `--fp16-vae` not run).
* **AD6 is the re-bound replay** (`rebind=True`): a verbatim replay is already refused by the receiver's job
  binding (`handoff.decode`), so only the re-bound variant reaches the check.
* **20 jobs per attack (plan 100)**: with 20/20 detected the Wilson 95 % lower bound is 0.839, below the 0.9 bar,
  so H6's sensitivity rule is met on the point estimate only (the study is underpowered, as `prereg_wpD.md`
  says).
* **H5 needs cross-generation data**, and every test-split honest control here is Spark vs Spark (GB10 vs GB10).
* Run hygiene: the honest split provider wrapper was restarted by the ESJ memory guard, leaving inner runs
  `…-prov-honest-w1-spark1-01` (partial), `-02` and `-03` (complete duplicates); `-03` is the one verified.
  W4 committed inputs could not be made on Spark-2 (memory guard, nine container attempts, partial inner runs
  `…-atk-inputs-w4-spark2-01…09`, unused) and were made on Spark-1 instead (`…-atk-inputs-w4-spark1-01`).
* Confirmatory W4 block ran later than the W1/W2 block (09:30 vs 08:41 UTC) as a second request; same code
  (`attack_run.py` at bd0a8912), same freeze.
* Run hygiene, confirmatory: `…-cf-prov-honest-w2-spark1` first try failed at worker start (CUDA "out of memory" at
  context creation, the known GB10 page-cache effect on Spark-1); the second try is the one used.
* Output-file sha256s differ between provider and verifier even when every tensor is bitwise equal (the
  hand-off metadata differs); bitwise equality was established on the tensors (CLIP rel L2 0, PSNR inf,
  latents exact), not on file hashes.

## Files

* Tools: `tools/attack_run.py` (harness), `tools/attacks_nodes_assemble.py` (analysis with the confirmatory block
  and the H6 decision), `tools/fig_attacks.py`, `tools/fig_attack_examples.py`, `tools/escrow_attack_devnet.py`;
  `tools/worker_smoke.py --comfy-flag` (AD9 worker flag).
* Runs (`experiments/runs/`, sanitized metadata; hand-off tensors stay on the Sparks):
  inputs `20261201-wpD4-atk-inputs-{w1,w1whole,w2}-spark1-01`, `…-atk-inputs-w4-spark1-02`;
  provider `…-atk-prov-{honest-w1-spark1-03, honest-w1whole, honest-w2, honest-w4, ad1-w1, ad2-w4, ad3-w4, ad4-w4,
  ad5-w2, ad6-w1, ad7-w1, ad8-w1, ad9-w1}-spark1-01`; verifier re-execution `…-atk-ref-{w1,w1whole,w2}-spark2-01`,
  `…-atk-ref-w4b-spark2-01`; verification (with labels joined) `…-atk-ver-*-spark2-01`; wrappers `…-atkwrap-*`.
  Unused partial or duplicate runs, kept for the record: `…-atk-prov-honest-w1-spark1-01/-02`,
  `…-atk-inputs-w4-spark2-01…09`, `…-atk-inputs-w4-spark1-01`, `…-atk-prov-ad4-w4-spark1-02`, `…-atk-ref-w4-spark2-*`
  (only the wrappers exist).
* Analysis: `experiments/analysis/attacks_nodes.json`. Figures: `docs/ops/figures/fig_attacks_detection.png`
  (+ `.json`), `fig_attack_examples_w1.png` (W1-p000 VAE output: verifier, AD1, AD6, AD8, honest) and
  `fig_attack_examples_w4_ad2.png` (W4-p000 ESRGAN vs Lanczos, centre crop) here.
* Confirmatory runs: `20261201-wpD4-cf-{inputs,prov,ref,ver}-*` (wrappers `…-atkwrap-cf-*`).
* Escrow: `20261201-wpD4-escrow-e2e-devnet-01` (and `…-smoke-01`).
* Catalog: `docs/ops/catalog/runs.csv` (wpD4 rows). LOG: 2026-12-01 04:20–10:35 UTC.
