# DAPS (second experiment): gap from the ESJ run, 2026-11-30

Assessment before starting the DAPS experiment, against `docs/daps/01-research-plan.md` v0.4, `02-tech-runbook.md` v0.4.1 and `03-c5-analytical-model.md`. Repository state: paper repo `main` at `a9154f4`, `artifact/` at v2.1 (`10a8007`). Nothing was run, rented or downloaded for this assessment.

## 1. Where DAPS stands

- `daps/` holds only a README, an ops LOG with decisions, and empty `experiments/{configs,runs}`. **No DAPS code exists.** The runbook says the same ("Nothing is built yet").
- `paper2/` builds a manuscript whose results are all red `{R|…}` placeholders, fed by `paper2/tools/results_daps.py` from `daps/experiments/analysis/*.json`, which do not exist yet.
- Schedule: wpD0 (setup) is planned for 2026-12-01 to 12-07; wpD1 (build) runs 6 weeks to 2027-01-18. **The first DAPS measurement that can feed the paper is the wpD2 profiling and honest-variation pass (from 2027-01-19).** wpD0 produces one real measurement: the Spark link matrix.

So "running the second experiment" today means starting wpD0, and most of the gap is build work, not run time.

## 2. What the ESJ run already gives DAPS

| ESJ asset | Location | DAPS use |
|---|---|---|
| Pinned environment (Python 3.12, torch 2.14.1+cu130, ComfyUI `8b25bbc`), Docker image `esj-research:main` on the Sparks | `artifact/code/env/` | Worker base image, unchanged |
| Run tooling: `spark_run.py`, `free_while.sh`, `pod_job.sh`, `pod_server.py`, `pod_selfstop.sh`, `pull_run.py`, `release_pod.py`, `run_catalog.py`, `sanitize_runs.py`, `stage_copy.py` | `artifact/code/tools/` | Copied into `daps/tools/` per runbook §2.1 (with source commit in the header) |
| `trajver`: `commit.py` (Merkle), `job.py`, `comfy_env.py` (pinned batching), `verify.py`, `montecarlo.py`, `theory.py`, `attacks/` | `artifact/code/trajver/` | Hand-off commitments, sampler check unchanged, base for the C5 Monte Carlo |
| ComfyUI node `KSamplerTrajectory` | `artifact/code/comfyui_trajectory/` | Allowlisted on every worker |
| Orchestrator (`relay`, `service`, `verifier`, `events`, `assign`) | `artifact/code/orchestrator/` | Library for per-sub-job escrow and the event-log format |
| `trajescrow` program (17 instructions incl. `release`, `refund`, `slash`, `timeout_refund`) and Devnet testbed (450 jobs, 2026-11-27) | `artifact/code/program/`, run `20261127-wp5-testbed-01` | Base of the private fork; per-job fee baseline |
| Thresholds v1/v2 (SDXL Euler), calibrated pairs, p and deterrence model, confirmatory result | `artifact/experiments/configs/`, ESJ analysis | Inputs that DAPS reads, never re-derives |
| Prompt splits (cal, dev, test, confirm200) | `artifact/experiments/configs/prompts_*.txt` | Copied by hash; the DAPS test split must stay untouched until G-D2 |
| SDXL base (sha256 `31e35c80…`), SD1.5, SDXL-Turbo, LCM-LoRA, hashed on the Sparks | `artifact/experiments/configs/models.json` | W1–W4 base model; SD1.5 for integration tests |
| W1 timings on RTX 3090/4090/5090 and Sparks (P5 runs) | `artifact/experiments/runs/*-p5-w1-*` | Sanity check for wpD2 profiles only (whole-job, no per-node split, no power) |
| Operational lessons (§4 below) | ESJ LOG, runbook | Change several DAPS steps |

## 3. Gaps

### 3.1 Inputs and approvals (blockers; not engineering)

| # | Gap | Owner | Blocks |
|---|---|---|---|
| G1 | ~~No VPN route to the Sparks from the operator's Mac.~~ **Resolved 2026-11-30 ~12:00 UTC** (VPN reconnected); see §6. | Operator | — |
| G2 | **`experiments/configs/verification.json` does not exist** (p, calibrated pairs, sampler thresholds). The plan says Anjas fills it from ESJ outputs. | Anjas | Policy D's verification term and constraints (3.5), escrow integration (3.8) |
| G3 | **Exact model repositories and licences** for the §2.4 models are not yet approved (the list is approved, the repos are not). Candidates below, licences still to verify against each model card. | Anjas | wpD0 model staging, W2–W5, AD1 |
| G4 | **Port range and quiet-window schedule** not agreed (runbook proposes 47100–47199, written to git-ignored `daps/docs/local-nodes.md`). W5 (FLUX) windows not scheduled. | Spark administrator | Link probe, any multi-Spark run, all timing |
| G5 | **Price file** `prices.json` (dated, sourced cloud rental prices) for economics. | Anjas | 3.12, wpD5 only |
| G6 | **Availability traces** (Failure Trace Archive or similar) not chosen; licence and fit check not done. | Anjas / operator | Simulator churn (wpD5), departure term priors |

Candidate models for G3 (to confirm; sizes approximate, per Spark):

| Model | Candidate source | Approx. size |
|---|---|---|
| SDXL refiner 1.0 | `stabilityai/stable-diffusion-xl-refiner-1.0` | 6 GB |
| SDXL canny ControlNet | `diffusers/controlnet-canny-sdxl-1.0` (fp16) | 2.5 GB |
| ESRGAN 4× | Real-ESRGAN `RealESRGAN_x4plus.pth` | 0.07 GB |
| TAESD-XL (AD1) | `madebyollin/taesdxl` | < 0.1 GB |
| SDXL VAE | `stabilityai/sdxl-vae` | 0.3 GB |
| FLUX.1-schnell + ae | `black-forest-labs/FLUX.1-schnell` | 24 GB |
| T5-XXL, CLIP-L text encoders | ComfyUI-packaged `t5xxl_fp16`, `clip_l` | 10 GB |

Total about 43 GB per Spark, about 260 GB over six. Spark egress is slow, so staging goes through the operator's machine or a relay as in ESJ, then `stage_copy.py` over the site LAN.

### 3.2 Build (wpD1, 6 weeks; none of it exists)

| Runbook | Component | Reuse from ESJ | Size of gap |
|---|---|---|---|
| 2.1 | `daps/` layout, `pyproject.toml`, editable `trajver` + orchestrator, copied tools | Tools copy directly | Small |
| 2.3 | `tools/linkprobe.py` | None | Small (first real measurement) |
| 3.1 | `dag.py` (ComfyUI API JSON → DAG, co-location edges) | None | Medium |
| 3.2 | `comfyui_daps`: `DapsSend`, `DapsRecv` (job-bound SHA-256 digests), `DapsMemCap` | `trajver/commit.py` | Medium; bit-identity across a cut is the acceptance test |
| 3.3 | `profile.py` with power sampling (100 ms, joules per node) | ESJ logged no power | Medium |
| 3.4 | `tools/shaper.py` (token bucket + delay, asymmetric) | None | Medium |
| 3.5 | `partition.py` + `policies/` (P0–P5, D, six ablations), constraints incl. verifier independence and D4 bond floor | None | **Large** (P3 must reproduce Topcuoglu 2002 Fig. 2; P4 Kulagina Alg. 1) |
| 3.6, 3.6b | `rewrite.py`, `coordinator.py`, allowlist, load generator, `availability.py`, reclaim hook | `orchestrator/events.py` | **Large** |
| 3.7 | `checks/` (exact / tolerance / inherit), frozen-file reader | `trajver/thresholds.py` pattern | Medium |
| 3.8 | `escrow.py` + `daps/program/` fork with `compensate` | Orchestrator, Relay, program tests | Medium-large (Rust/Anchor; new program ID; all ESJ tests must pass unchanged) |
| 3.9 | `attacks/` AD1–AD9 as worker switches | `trajver/attacks/` pattern | Medium |
| 3.10 | `sim/` discrete-event simulator on the same policy code | None | **Large** |
| 3.11 | `theory.py` (D1–D11), sympy checks, Monte Carlo | `trajver/montecarlo.py`, `trajver/theory.py` | Medium |
| 3.12–3.14 | `economics.py`, sharing modes M1/M3, `analysis/` + JSON schema for `results_daps.py` | None | Medium |

### 3.3 Measurements that ESJ did not make and DAPS needs

- **Per-node profiles** (time, peak memory, cold/warm load, output size, power) for every node type, on 4 device types and 4 memory caps. ESJ timed whole W1 jobs only.
- **Honest variation of non-sampler nodes** on fixed, committed inputs (CLIP ×2, FLUX encoders, VAE encode/decode, canny + ControlNet apply, latent upscale, ESRGAN, composite). ESJ's E1 image check compared final images after different trajectories, so it cannot be reused as per-node data.
- **Spark link matrix** (goodput and RTT, 1/50/500 MB, 30 each, all 15 pairs).
- **Memory-cap behaviour** on unified memory vs discrete cards (12/16/24/32 GB).
- **Sharing modes** M1 (2–4 processes) and M3 (batch 2, 4) against M0, including honest variation at level L1-S.
- **Owner reclaim**: time-to-yield and work lost; ESJ had no churn.
- **Per-sub-job settlement** with the `compensate` path on Devnet.

## 4. ESJ lessons that change the DAPS plan

1. **ComfyUI batching and VAE tiling depend on free memory** (ESJ runbook, pinned-batching finding). DAPS emulates memory caps and shares GPUs (M1, M3), which change free memory by design. So the VAE-decode honest-variation study must run with `comfy_env.pinned_batching` on and record it, otherwise caps and sharing will show up as false non-reproducibility (H5, D1.3). Worth one explicit pilot cell: VAE decode on one Spark, pin on/off × cap 12/32 GB.
2. **RTX 5090 and 3090 were out of stock on 2026-11-28; only the RTX 4090 on Secure Cloud was available.** The §6.2 pass should be priced on the day and may need Secure Cloud (account holder decides). At 11-28 prices, three cards × 1.5 h cost about US$1.2 (Community) to US$4.2 (Secure). The ESJ confirmatory 4090 session cost US$1.34 for 1.5 h.
3. **Budget:** balance today **US$18.13** (live read), no pods running. Minus the US$10 ESJ reserve leaves US$8.13, so the US$6 DAPS cap fits, with US$2 margin.
4. **Spark memory:** SDXL jobs needed about 35 GB free; W2 (base + refiner) and W5 (FLUX, about 34 GB of weights) need more. Expect to use the standing `free_while.sh` permission (stop/start, never Wazuh) for W5 and the memory-cap check, inside the administrator's windows.
5. **Scrubbing:** an ESJ incident (2026-11-28) published host and container names. DAPS stays in the private repo, but run `sanitize_runs.py --check` before every commit anyway, since the thesis repo and a future public release will draw on these runs.
6. **Old clones:** `thesis-anjasmaradita-gpu` is a pre-split clone; all DAPS work goes in `decentralized-research-paper` on `daps/<topic>` branches.

## 5. Proposed order of work

**Now, no approvals needed (Claude can do in this repo):**
1. wpD0 scaffold: `daps/` layout, `pyproject.toml`, tool copies with source commit headers, manifest extension (runbook §4).
2. `tools/linkprobe.py` and `tools/shaper.py` with unit tests (loopback), ready for the first Spark window.
3. `dag.py` and the W1–W5 workflow JSONs at `8b25bbc` (W1 from ESJ; W2–W5 written against core nodes only), with the "rewrite with no cuts is bit-identical" test.
4. A draft `models.json` for DAPS with the candidate repos above, for Anjas to approve (no download).

**Needs G1 (VPN) + G4 (Spark administrator):** link matrix; one W1 image through a worker on every Spark; model hashing after staging. That completes wpD0 acceptance.

**Needs G2/G3:** W2–W5 runs, policy D, escrow integration.

**Later, needs the account holder's approval per pod:** the §6.2 RunPod pass (wpD2), after `profile.py` and the honest-variation inputs exist.

## 6. Spark inventory and topology (2026-11-30, read-only)

Probed over SSH after the VPN came back, about 12:00 UTC. Only read-only commands were run (`free`, `df`, `docker ps/images`, `ls`, `find`, `nvidia-smi`, `/sys/class/net`, `ping`). No container was started or stopped.

| Spark | Avail. memory (of 121 GB) | Free disk (home) | ESJ image | Models in the research folder | GPU util. at probe |
|---|---|---|---|---|---|
| 1 | 51 GB | 470 GB | `esj-research:main` | SDXL base, SDXL-Turbo, LCM-LoRA (no SD1.5) | 39% (production) |
| 2 | 32 GB | 695 GB | `esj-research:main` | SDXL base only | 0% |
| 3 | 39 GB | 292 GB | `esj-research:main` | SD1.5, SDXL base, SDXL-Turbo, LCM-LoRA | 0% |
| 4 | 45 GB | 305 GB | `esj-research:main` | same as 3 | 0% |
| 5 | 46 GB | 218 GB | `esj-research:main` | same as 3 | 0% |
| 6 | 44 GB | 383 GB | `esj-research:main` | same as 3 | 0% |

All six run driver 580.178.04. No research container is running. Spark-1, 3 and 4 still hold exited ESJ containers (exit 137, 3–4 days old).

**Topology (from `/sys/class/net`, nominal speeds):**
- **Sparks 1 and 2** form a separate 200 Gb pair: two direct 200 Gb ports between them.
- **Sparks 3, 4, 5 and 6** share a 200 Gb fabric (two 200 Gb ports each, on two common subnets).
- **Between the two groups there is only the 1 Gb management LAN**, which all six share.

So the runbook's "slower link" profile for Sparks 1–2 (runbook §2.2) is real: **1 Gb between {1, 2} and {3–6}**. This gives DAPS three real link classes on owned hardware (200 Gb within a group, 1 Gb across groups, shaped home links on top) without emulation for the 1 Gb case.

**Preliminary RTT** (`rtt_prelim.tsv`; ICMP, 10 packets per pair and network, exploratory, **not** the wpD0 linkprobe measurement): 0% loss on all 44 pair-network combinations, average RTT 0.39–1.14 ms on both networks. ICMP RTT does not separate the 200 Gb fabric from the 1 Gb LAN (both sit at host-stack latency). Only goodput at 50–500 MB will separate them, which needs `linkprobe.py` and the agreed port range (G4).

**Consequences for the plan:**
1. **Disk on Spark-5:** 218 GB free. Staging the about 43 GB of DAPS models takes it to about 175 GB, under the 200 GB `spark_run.py` disk guard, so research work would pause there. Either stage on Spark-5 only after Anjas/Spark administrator agree to archive or move old raw ESJ runs off it, or do not stage W2–W5 models on Spark-5. Sparks 3 and 4 stay above the guard (about 250 and 260 GB).
2. **Memory on Spark-2:** 32 GB available, below the about 35 GB an SDXL job needed in ESJ. Spark-2 work needs a `free_while.sh` stop (standing permission) or an administrator window. Spark-2 also lacks SD1.5, which the integration tests use.
3. **Spark-1 is busy** (39% GPU at the probe, production ComfyUI node). Keep it as a worker or verifier for capacity runs, but take no timing from it outside a window.
4. **Coordinator on Spark-4** (runbook §2.2) sits on the 3–6 fabric, so sub-jobs placed on Sparks 1–2 cross the 1 Gb LAN. That is the cross-group case to record in `links_measured.json`.

**What can run now and what still waits:**
- Runs now: nothing more without approvals. Goodput needs the port range (Spark administrator, G4). Model staging needs the repositories (Anjas, G3). The "one W1 image through a worker on every Spark" check needs the DAPS worker, which the cloud build session is writing on `daps/build-wpd1`.
- Next on the Sparks, once G4 is agreed: `linkprobe.py` over the fabric and the LAN (30 × 1/50/500 MB per pair), saved as the first DAPS run.
