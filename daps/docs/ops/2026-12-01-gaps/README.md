# DAPS gap register (2026-12-01, during the 10-hour compressed run)

What the compressed programme of 2026-12-01 leaves open and what each gap does to the paper's claims. Written at about 07:34 UTC, while wpD3 (Sparks 3–6), wpD4 (Sparks 1–2) and wpD5 (CPU)
were still running; the status column is as of then and is updated at the end of the day. Effort figures are
estimates, not measurements. Prices are from the Runpod catalogue read at 07:34 UTC.

Priority: **P1** a pre-registered claim cannot be tested, or a stated fact is wrong; **P2** a claim stands but is
weak or narrow; **P3** submission housekeeping.

## 1. Gaps in the evidence

| # | Gap | Effect on the paper | Fix | Effort | Compute | Owner | P |
|---|---|---|---|---|---|---|---|
| E1 | **Repetitions compressed**: testbed 5 per cell (plan 30), attacks 20 jobs (plan 100), simulator 10–50 (plan 200; wpD5 cut to 10 at 07:13 UTC, asked to restore 50) | Wide intervals on every effect; the paper must call the study underpowered | Re-run the frozen grids at plan counts as a pre-registered extension (same freeze, new run IDs) | Spark time (not planned, §3) | Sparks | Engineer | P1 |
| E2 | **H6 cannot pass its own bar at n = 20.** Perfect detection 20/20 has a Wilson 95 % lower bound of 0.839; the bound reaches 0.90 only from n = 35 (0.901), 0.93 at n = 50, 0.96 at n = 100 | H6 can be reported only on point estimates; reviewers will see the lower bound under 0.9 | At least 35 jobs per attack (50 preferred) | Attack harness (not planned, §3) | Sparks 1–2 (or all six for correctness runs) | Engineer | P1 |
| E3 | **Simulator not accepted** (`simval.json`: median 3.4 %, p90 35.4 %, best policy 18/20). The misses are W5 (P0 predicted 12.5 s vs 6.1 s measured warm: the simulator charges a cold load on every repetition; D predicted 5.4 s vs 9.1 s) and W3 on `home100m40ms` (−24 %, hand-off/link term too small) | All simulator-only results (wpD5: pools of 6/12/32, mixed devices, H8) are sensitivity analyses only; RQ2 at scale rests on the testbed | Fix warm residency for W5 and the hand-off/link cost; re-validate on **new** configurations (not the same 20, to avoid tuning to them). Report as a deviation | ½ day code + 1 h Spark | Sparks 3–6 | Claude | P1 |
| E4 | **Plain `KSampler` has no cross-generation honest-variation data** (W2 refiner, W4 high-resolution pass, W5 FLUX) | Sub-jobs on an RTX provider are not verified at this node unless a same-class verifier exists; weakens H6 for heterogeneous pools | Capture plain-sampler outputs in `daps.hv` and run one pass on RTX 3090/4090/5090 vs a Spark (exploratory: the frozen check is not changed) | ½ day code + ~1.5 h per card | Runpod ≈ US$5 | Claude | P2 |
| E5 | **No real heterogeneous testbed.** Main runs use the Sparks only (one GPU type, memory caps emulate small cards); RTX cards enter only through profiles in the simulator, which is not accepted (E3) | RQ1/RQ2 on mixed pools have no measured evidence; the motivating case (W5 on a real 24 GB card) is emulated | Add RTX 4090 / 3090 / 5090 pods as workers to the Spark testbed over the real internet (coordinator on a Spark connects out to the pods' public TCP ports): W5 and W2 cells, P0 vs D, and a mixed-pool simulator re-validation | ½–1 day engineering + ~6 h run | Runpod ≈ US$15–20 | Claude + Engineer | P2 |
| E6 | **Availability traces are synthetic** (`experiments/configs/wpD5/availability_synthetic.json`); the paper's limitations say they come from volunteer computing | A stated fact is wrong until fixed; H8 rests on a synthetic trace | Limitations text corrected to "synthetic" (commit after 828e270). Optional: fetch a real trace (Failure Trace Archive, check licence) and re-run the `trace` arm on CPU | 2–4 h | CPU | Anjas (trace choice) / Claude | P1 (text) |
| E7 | **Attack study is node-level, not through the coordinator** (`docs/ops/2026-12-01-wpD4/README.md`): sub-jobs replay from committed inputs on Spark-1, verifier on Spark-2 | H6 tests the checks, not the full pipeline; the Devnet end-to-end escrow (W2/W4, 5 honest + 5 attacked) is the only end-to-end evidence and is not yet run | Run the Devnet end-to-end set; state the harness as a documented deviation | 2–3 h | Sparks 1–2 + Devnet (free) | wpD4 session | P2 |
| E8 | **AD2/AD3/AD4 (W4) at risk**: W4 committed inputs were stopped by the ESJ memory guard four times (MemAvailable 8.8–14.9 GB with co-tenants); moved to Spark-1 with `vllm-embed` stopped at 07:29 | If W4 does not finish, three attacks are missing from H6 | Run W4 in a window with co-tenants stopped (free_while.sh), or on Sparks 3–6 after wpD3 | 1–2 h | Sparks | wpD4 session | P1 |
| E9 | **Confirmatory run compressed**: H2/H7 queued in the wpD3 chain (5 reps, confirm split, seed 20261202); H6 confirmatory only if the main attacks finish by 11:30 UTC | Confirmatory evidence thin or missing for H6 | Run the confirmatory attack set with the E2 extension | with E2 | Sparks | Engineer | P1 |
| E10 | **No dev-split re-tuning of the thresholds across generations** (known at the freeze) | Thresholds rest on calibration data only | Collect dev-split cross-generation honest data with E4's pass and report the margin | with E4 | Runpod | Claude | P2 |
| E11 | **FLUX sampler not covered by the trajectory check** (ESJ calibration is SDXL Euler) | W5 is used for RQ1/RQ2 and its non-sampler checks only (stated) | Future work: calibrate the trajectory check for flow-matching samplers | weeks | Sparks + Runpod | — | P3 |

## 2. Gaps in process and paper

| # | Gap | Fix | Owner | P |
|---|---|---|---|---|
| R1 | The freeze was written by Claude on the operator's approval, not by the paper author | Anjas reviews `freeze_wpD.json`, `prereg_wpD.md`, the deviations in the LOG and `2026-12-01-gd2-prep/README.md`; the paper already says so | Anjas | P1 |
| R2 | Deviations after the freeze: rationale counts tallied with duplicate pair files (thresholds unchanged); reclaim block policy D and cap 32 GB chosen because the freeze names neither; pilot ran after the effect sizes were set; wpD5 repetitions; node-level attack harness | Collect them in one "Deviations" paragraph of the paper and in `prereg_wpD.md`'s companion note (the frozen file itself is not edited) | Claude | P1 |
| R3 | Generated result sentences carry "wording by the authors" | Authors rewrite each D-paragraph around the generated numbers | Anjas, Pujianto | P1 |
| R4 | Five references carry `[verify]`; the positioning table is marked "check every cell" | Verify against primary sources (`docs/08-reference-verification.md` method) | Claude / Anjas | P3 |
| R5 | Architecture figure missing (`thesis/gambar/thesis_architecture.png` left this repository in the split) | Copy from the private paper repository or redraw | Claude | P3 |
| R6 | Corresponding author's e-mail, author contributions, Data Availability with DOI (code, sanitized runs, analysis JSONs on Zenodo) | Authors supply; Claude prepares the Zenodo bundle | Authors / Claude | P3 |
| R7 | Venue not chosen (ESJ template is a placeholder) | Decide at G-D2 review; swap template and reference style | Authors | P3 |
| R8 | Thesis export of the DAPS chapters not started | After R3 | Claude | P3 |

## 3. Status at the end of 2026-12-01

No further compute round is planned (operator decision, 2026-12-01), with one exception: the operator reopened it on
2026-12-02 for the H2 extension below. The gaps that remain open are reported in the paper as limitations and
deviations; none of them is hidden.

| # | Status |
|---|---|
| E1 | Simulator restored to the frozen 50 repetitions (wpD5). Testbed (5 per cell) and attacks (20 jobs): **not planned**; the paper states that the study is underpowered against its plan |
| E2 | **Not planned.** H6 is reported as met on the point estimates and not met on the Wilson lower bounds (0.839 at n = 20) |
| E3 | **Not planned.** Simulator not accepted; every simulator-only result is a sensitivity analysis (deviations paragraph) |
| E4 | **Done** (exploratory, dev split): plain-sampler output latents never bitwise equal across RTX 5090 vs 3090/4090/GB10; median rel L2 W2 0.19–0.24 %, W4 0.36–0.37 %, W5 FLUX 10–11 % (max 22 %); frozen check unchanged. `2026-12-01-e4-ksampler/hv_sampler_xgen.json`, paper §4-5 |
| E5 | **Done** (exploratory, dev split, 60/60 requests): over internet links D was several times slower than P0 on one card (W2 7.0 vs 26.8 s, W5 3.3 vs 16.0 s); simulator on this pool not accepted (median 45 %, p90 75 %). `e5_results.json`, `README_e4_e5.md`, paper §4-5 and Discussion |
| H2x | **Done** (2026-12-02, exploratory, dev split, 200/200 requests): 4 RTX 4090 pods on a private network, 12 and 16 GB emulated caps, W2/W4 (W5 at 24 GB), P0 vs D, D-ver and the new D-cal. The frozen H2 rule (≥ 10 % cut) is met in 0 of 5 cells by D and by D-cal; W2 −1.4 %/+0.4 %, W4 +6.8 %/+10.7 %, W5 +298 %. The pre-registered "not supported" verdict stands. `docs/ops/2026-12-02-h2-ext/`, paper §4-5 |
| E6 | Limitations text corrected to "synthetic"; a real trace is **not planned** |
| E7 | Devnet end-to-end escrow run (`20261201-wpD4-escrow-e2e-devnet-01`, downstream sub-job of an attacked one simulated); node-level harness stated as a deviation |
| E8 | Closed: AD2–AD4 on W4 20/20 each |
| E9 | Closed: confirmatory H2/H7 (testbed) and H6 (all attacks, confirm split) decided |
| E10 | Partly covered by E4 (dev split); thresholds not re-tuned (frozen) |
| E11 | Future work in the paper |
| D1.3 | Honest variation under sharing (testbed): **not planned**; placeholder in the paper notes that only the pre-freeze L1-S data exists |
| R1–R8 | Open for the authors (review of the freeze and deviations, wording, references, figure, declarations, venue, thesis export) |

## 4. Runpod budget

Spent on Runpod 2026-11-23 to 2026-12-01: **US$65.33** (billing read, 07:34 UTC); balance **US$4.15**; no pods
or volumes exist. Headroom under the US$200 cap: **US$134.67**. Stock at 07:34 UTC: RTX 4090 Secure HIGH
(US$0.89/h), RTX 5090 Secure LOW (US$1.39/h), RTX 3090 Community LOW (US$0.22/h); Community 4090/5090 none.

| Use | Gap | Estimate |
|---|---|---|
| Plain-sampler and dev-split honest variation, three cards × ~1.5 h | E4, E10 | ≈ US$5 |
| Heterogeneous testbed, three pods × ~6 h | E5 | ≈ US$15–20 |
| Margin (disk, restarts, Secure fallback) | | ≈ US$5 |
| **Top-up suggested** | | **≈ US$25–30** (total spend then ≈ US$95 of 200) |

The operator added US$20 at 07:37 UTC (balance US$24.15); it was used for E4 and E5 the same day (§3). Final spend
is in the LOG.
