# Recommendations for the G-D2 freeze (models, simulator error, cross-group links)

Prepared 2026-12-01 for Anjas (paper author), at the operator's request. These are proposals; the freeze
(`experiments/configs/freeze_wpD.json`, `prereg_wpD.md`) is written and hashed by Anjas. Numbers below come from
the logged pre-freeze runs named in `docs/ops/LOG.md`; nothing here uses the test split.

## 1. Models

| Workflow | Model (file, sha256 prefix) | Licence | Recommendation |
|---|---|---|---|
| W1–W4 sampler | SDXL base 1.0 (`sd_xl_base_1.0.safetensors`, 31e35c80) | CreativeML Open RAIL++-M | **Keep.** It is the ESJ paper's model (SDXL, euler, ESJ thresholds frozen per model and sampler), so DAPS sampler sub-jobs reuse the ESJ verifier unchanged and DAPS adds only the non-sampler checks. A different base model would need its own ESJ-style calibration. |
| W2 refiner | SDXL refiner 1.0 (7440042b) | CreativeML Open RAIL++-M | Keep (the standard SDXL two-stage pipeline). |
| W4 ControlNet | diffusers `controlnet-canny-sdxl-1.0` fp16 (b2e7d392) | OpenRAIL++ | Keep. |
| VAE | `stabilityai/sdxl-vae` (63aeecb9) | MIT | Keep. |
| W4 upscaler | Real-ESRGAN x4plus (4fa0d389, GitHub release) | BSD-3-Clause | Keep. |
| Previews | TAESD-XL encoder/decoder (a5648de0 / a3956b8a) | MIT | Keep. |
| W5 | **FLUX.1-schnell** (`flux1-schnell.safetensors` 9403429e, `ae.safetensors` afc8e282), T5-XXL fp16 (6e480b09) and CLIP-L (660c6f5b) from `comfyanonymous/flux_text_encoders` | Apache-2.0 (schnell) | **Keep, cite the official source.** The file is byte-identical (sha256) in six independent copies including Comfy-Org; we downloaded the ungated `unsloth/FLUX.1-schnell` copy only because the official `black-forest-labs` repository asks for a click-through. In the paper, name `black-forest-labs/FLUX.1-schnell` with the sha256, and say the copy was verified by hash. |

Why FLUX.1-schnell for W5 (and not FLUX.1-dev or SD 3.5): it is the only current large diffusion-transformer
model with a permissive licence (FLUX.1-dev is non-commercial; SD 3.5 is under the Stability Community
Licence). It gives the study what W1–W4 cannot: a different architecture (flow-matching DiT), a 9.8 GB T5
text encoder as its own node, and a model that does not fit beside its encoders on a 24 GB card (peak 23.2 GB
on the RTX 4090 and 23.1 GB on the RTX 3090, 29.2 GB on the RTX 5090; pass 1). That is the placement problem
DAPS is about.

Keep the precisions as now (fp16 weights, T5-XXL fp16, no fp8): fp8 and turbo/LCM models are attack
classes in ESJ (A2, A3), so honest runs must not use them.

Not recommended for DAPS: adding SD1.5 (the ESJ paper needs it; DAPS gains no new node type from it), or
quantized FLUX variants (they confound the A2/A3 attack classes).

## 2. Simulator acceptable error (runbook 6.4)

Proposal, for the 20 testbed configurations (every workflow, three policies, two link profiles):

* **makespan error |sim − testbed| / testbed: median ≤ 10 %, 90th percentile ≤ 20 %**, maximum reported;
* **policy ranking preserved**: in at least 18 of the 20 configurations the simulator picks the same best
  policy as the testbed (ties within the testbed's own spread count as agreement);
* below both bars, simulator-only results (larger pools, capacity sweeps) are reported as **indicative**, as
  the runbook says; above either bar, they are dropped from the paper or shown only as a sensitivity check.

Basis (pre-freeze profiles, 98 placement units of at least 0.5 s on the Sparks and the three RTX cards):
the testbed's own run-to-run spread is small when warm (interquartile range / median: median 0.6 %, 90th
percentile 5 %) and larger when cold (median 3 %, 90th percentile 19 %); model loading is up to 63 % of a
cold run (90th percentile). A simulator fed with these profiles cannot be expected to beat the cold spread,
so 20 % at the 90th percentile is the tightest fair bar, and a 10 % median keeps the typical prediction
well inside what matters for comparing policies. The ranking criterion is the one the paper's claims rest
on (which policy wins), so it is required in addition to the error bars. A published number for comparable
DAG/workflow simulators should be cited only after a fresh literature check (CLAUDE.md citation rule).

## 3. Cross-group links (Spark-1/2 ↔ Spark-3..6)

Probed 2026-12-01: the 1 Gb management LAN passes only TCP 22 between the groups (plus 9095 to Spark-4,
which is MinIO); every other port, including Docker-published ones, is refused or dropped, and the 200 Gb
fabrics are not routed to each other. Per the operator ("use any available ports"), cross-group hand-offs
go through **SSH tunnels on port 22** (`ssh -L`), opened from Spark-1/2 with the operator's SSH agent
forwarded from the Mac, so no keys are added on the Sparks. Measured in `20261201-wpD0-links-02`. For the
paper this is a real, typical constraint of idle GPUs behind institutional firewalls; the link profile
`home100m40ms` remains the reference for the controlled experiments.
