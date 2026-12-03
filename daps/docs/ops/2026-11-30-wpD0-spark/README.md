# DAPS first Spark session, 2026-11-30/12-01 (wpD0 and the hardware-free part of wpD1/wpD2)

Everything here ran on the six DGX Sparks inside research containers (`esj-research:main`, label
`research=esj`, the unchanged ESJ `spark_run.py` with its memory and disk guards), with every ComfyUI
worker and hand-off server bound to 127.0.0.1 **inside its container** (no published ports, nothing
reachable from the host or the cluster). That is why none of it needed the port range (gap G4).
None of it is a timing result: no quiet window was agreed, co-tenants (including production
`vllm-chat`) were running and are recorded by `spark_run.py` in each run's `logs/cotenants.json`.
Nothing new was downloaded: only models already staged and hashed for ESJ (SD1.5, SDXL base) were used.

All results below are **pre-freeze** (before G-D2) and on the calibration split only. They are written
to this report folder, not to `daps/experiments/analysis/`, so the manuscript placeholders stay red until
the full study and the freeze exist.

## 1. What ran

| Step | Runbook | Runs | Outcome |
|---|---|---|---|
| Deploy | §2.1 | `~/esj/code/daps-ws/` on all six | DAPS `daps/` (without `program/`) + artifact v2.1 code and configs; commits in `DEPLOYED_COMMITS` |
| Unit tests on a Spark | 3.x | `20261130-wpD1-unittests-spark4-0{1,3}` | 309 passed, 2 skipped; the 10–13 others need `paper2/`, which is kept off the Sparks |
| GPU acceptance 3.1/3.2 | 3.1, 3.2 | `20261130-wpD1-gpuit-spark4-02` | 2/2 passed with `--cache-none` (every prompt recomputed): no-cut rewrite gives a bit-identical image; W1 cut between sampler and VAE across two workers gives the image of the whole run. Run `-01` is void: ComfyUI served the no-cut prompt from cache |
| One W1 image per Spark | §2.4 acceptance | `20261130-wpD0-w1smoke-spark{1..6}-01` | 6/6 ok; the six PNGs are identical and the 66 trajectory tensors are identical on all six (one job: smoke check) |
| Honest variation W1, unit to unit | §6.3 | inputs `20261130-wpD2-hv-inputs-w1-spark4-01`; replays `…-hv-w1-spark{1..6}-01` | see §2 |
| Honest variation W3, unit to unit | §6.3 | inputs on Spark-4 (for 3–6) and Spark-1 (for 1–2); replays `…-hv-w3-spark{n}-01` | see §3 |
| L1-S, W1 sampler and image | §6.3 last item | `20261130-wpD2-l1s-{m0,m1x2,m3x2,m3x4}-spark6-01` | see §4 |
| L1-S, W1 non-sampler nodes, M1x2 | §6.3 last item | `…-hv-w1-m1x2{a,b}-spark5-01` against `…-hv-w1-spark5-01` | see §4 |

## 2. Honest variation of W1 non-sampler nodes, unit to unit

Fifty calibration prompts (`prompts_cal.txt`, first 50, seed 0+i). Inputs committed once on Spark-4
(index sha256 fc875e46…), copied to the other five and checked; each Spark replays every non-sampler
placement unit in isolation. Compared by the job-bound hand-off digest (`hv-w1/unit_digest_compare_vs_spark4.json`).

| Node type | Outputs per Spark | Bitwise equal to Spark-4 |
|---|---|---|
| CLIPTextEncode (SDXL, both encoders) | 100 | 100 on each of Sparks 1, 2, 3, 5, 6 |
| EmptyLatentImage | 50 | 50 on each |
| VAEDecode (SDXL VAE from the checkpoint, 1024²) | 50 | 50 on each |

So between GB10 units, at this software stack, every W1 non-sampler node is bitwise reproducible: the
`exact` check applies unit to unit. This says nothing about other GPU generations (RunPod pass) or about
the node types that need new models.

## 3. Honest variation of W3 non-sampler nodes, unit to unit

W3 = four SDXL branches composited on a 2048² canvas; same 50 prompts (all four branches use the prompt,
seeds 0+i+b). Inputs: 600 committed hand-offs (200 sampled latents for VAEDecode, 400 images and canvases
for ImageCompositeMasked), 12 GB, made on Spark-4 (index 30d73701…) for Sparks 3–6. For Sparks 1–2 they
were **regenerated on Spark-1** (copying 12 GB through the operator's Mac was not practical) and checked
digest by digest: **600/600 input hand-offs identical** to Spark-4's (`hv-w3/inputs_spark1_vs_spark4.json`;
the index files differ only because of the metadata-order effect in §5). Those inputs include full sampler
runs, so W3's samplers were also bitwise identical between Spark-1 and Spark-4.

| Node type | Outputs per Spark | Bitwise equal to Spark-4 |
|---|---|---|
| CLIPTextEncode | 250 | 250 on each of Sparks 1, 2, 3, 6 |
| EmptyLatentImage | 200 | 200 on each |
| VAEDecode | 200 | 200 on each |
| ImageCompositeMasked | 200 | 200 on each |
| EmptyImage | 50 | 50 on each |

Spark-5 is missing: its replay was stopped by the 200 GB disk guard (§6). File: `hv-w3/unit_digest_compare_vs_spark4.json`.

## 4. Level L1-S: GPU sharing against exclusive use

Spark-6 (sampler and image) and Spark-5 (non-sampler nodes); W1; same 50 calibration prompts, seed 0.

| Mode | What runs | Images bitwise equal to M0 | Trajectories bitwise equal to M0 |
|---|---|---|---|
| M1x2 | two worker processes on one GPU, 25 jobs each, both busy for the whole 695 s | 50/50 | 50/50 |
| M1x2, non-sampler nodes | two concurrent replays of the W1 hv inputs (Spark-5) | — | 200/200 outputs per replay, both replays |
| M3x2 | batches of two jobs differing only in seed; element 0 compared | 0/50 | 0/50 |
| M3x4 | batches of four | 0/50 | 0/50 |
| M1x3, M1x4 | — | not run: M1x3 tripped the 15 GB memory guard twice next to production | |

For M3, element 0 has the same conditioning, sigmas and initial latent as the M0 job (checked bitwise on
p00007), so the difference comes from the batched model arithmetic. Its size (`l1s-sampler-w1/*.metrics.jsonl`):

| Against M0, 50 jobs | M3x2 min / median / max | M3x4 min / median / max |
|---|---|---|
| Image PSNR (dB) | 25.3 / 37.9 / 49.4 | 24.7 / 36.3 / 48.4 |
| Max pixel difference (of 255) | 31 / 151 / 249 | 33 / 160 / 255 |
| Final-latent relative L2 | 0.6 % / 2.1 % / 20 % | 0.6 % / 3.0 % / 25 % |
| First denoised prediction, relative L2 | 2.1 % / 3.8 % / 9.0 % | 2.4 % / 4.5 % / 10 % |

`l1s-sampler-w1/l1s_w1_m0_m3.jpg` shows the lowest, median and highest PSNR jobs with the difference x8.

Reading (pre-freeze, for Anjas at G-D2): time-slicing (M1) leaves W1 bitwise unchanged on the GB10, so
the frozen checks would apply unchanged to M1. Batching (M3) does not: a verifier re-executing in M0 sees
an honest difference, so M3 either needs the batch to be re-executed as committed (batch index and seed are
already in the commitment) or a tolerance that covers it; whether the ESJ sampler thresholds (v1/v2)
already cover these distances is a calibration question, not answered here.

## 5. Findings for the build

1. **Compare hand-offs by digest, never by file hash.** The safetensors writer does not fix the order of
   the `__metadata__` keys, so files holding identical tensors can differ. The job-bound `daps_digest`
   (canonical payload with the tensor bytes) is stable. `tools/hv_hash_compare.py` reads it.
2. **Disable ComfyUI's cache in identity tests.** A repeated or identical prompt is served from cache,
   which compares an image with itself (`--cache-none` in `worker_smoke.py it`).
3. **Containers write root-owned `__pycache__`** into the bind-mounted code; redeploys failed until they
   were removed. Runs set `PYTHONDONTWRITEBYTECODE=1`.
4. **ESJ prompt files are `<index>\t<text>`**; `daps.hv` used the whole line. Fixed before any data.
5. **Moving data:** the operator's Mac relays at about 2 MB/s down and 0.5 MB/s up over the VPN.
   Spark-4 reaches Sparks 3, 5, 6 (fabric and LAN) and Spark-1 reaches Spark-2 (pair) over SSH; no SSH
   path was found between the two groups. Cross-group copies of large inputs therefore regenerate them on
   the other side and check them digest by digest (W3).
6. **Container names** are `esj-<run-id>` (the copied `spark_run.py` fixes the prefix; not edited, rule 9),
   not `daps-<run-id>` as runbook §0 rule 3 asks. The label `research=esj` is set.

## 6. What this session could not do, and why

| Item | Blocked by |
|---|---|
| Link matrix (`linkprobe.py`) and shaper acceptance (±5 %, ±2 ms) | Port range on the internal interfaces (Spark administrator, G4) |
| Profiles (3.3), sharing throughput g_m, time-to-yield, simulator validation | Timing needs quiet windows (Spark administrator) |
| W2, W4, W5; ControlNet, ESRGAN, refiner, FLUX node types; AD1–AD9 | Model repositories and licences (Anjas, G3); attack data also needs the G-D2 freeze |
| Cross-generation honest variation, RunPod profiles | RunPod pass (account holder; after models) |
| Policy D's verification term, escrow on Devnet | `verification.json` (Anjas, G2); program deploy keypair and Devnet SOL (operator) |
| Freeze, main runs wpD3–wpD5, economics | G-D2 (Anjas), `prices.json` (G5), availability traces (G6) |

## 7. wpD0 acceptance (runbook §2.4) after this session

| Item | Status |
|---|---|
| Links measured | **Open**: needs the port range (G4). Topology and a preliminary ICMP matrix are in `../2026-11-30-wpD0-gap/` §6 |
| Port range agreed and quiet-window schedule written | **Open** (Spark administrator) |
| Models hashed on all Sparks | Only the ESJ models exist (SD1.5 on 3–6, SDXL base on all six, hashed for ESJ). The DAPS models wait for G3 |
| One W1 image through a worker on every Spark | **Done**: 6/6, identical images and trajectories |
| Manifests complete | **Done** for every run here (DAPS manifest fields of runbook §4; `evidence_level` testbed; no profile, link or verification files exist yet, so their hashes are null) |

## 8. Data left on the Sparks

Raw outputs stay on the Sparks under `~/esj/runs/` (ESJ rule); only metadata is in `daps/experiments/runs/`.
The W3 runs hold about 24 GB per Spark (12 GB inputs, 12 GB outputs) on Sparks 1, 2, 3, 4 and 6. Free disk
after the session: Spark-1 390 GB, Spark-2 641, Spark-3 239, Spark-4 223, Spark-5 213, Spark-6 322. Spark-4
and Spark-5 are close to the 200 GB guard; deleting the W3 outputs after G-D2 (the digests are kept) would
give Spark-4 back about 12 GB. No research container is left running. The DAPS workspace stays at
`~/esj/code/daps-ws/` on every Spark.
