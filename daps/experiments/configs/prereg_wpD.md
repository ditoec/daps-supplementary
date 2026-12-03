# DAPS pre-registration (G-D2)

Frozen 2026-12-01T04:13:20Z together with `freeze_wpD.json` (its SHA-256 is recorded in `docs/ops/LOG.md` and in
every later manifest as `freeze_sha256`). Written by Claude on the explicit approval of the operator (Ekki
Rinaldi), in place of the paper author (Anjas Maradita), because the remaining programme was compressed into
about 10 hours; the paper states this and the paper author reviews it afterwards. Nothing in this file may be
changed after the hash; a deviation is logged and reported as a deviation.

## Splits

Calibration (`prompts_cal.txt`, 400) and dev (`prompts_dev.txt`, 200) were the only prompts used before the
freeze. Main runs use the test split (`prompts_test.txt`, 400); the confirmatory run uses `prompts_confirm200.txt`
with request-trace seed 20261202. Hashes are in `freeze_wpD.json`.

## Hypotheses and decision rules

Exactly as `freeze_wpD.json` → `hypotheses` (H1–H10, research plan §5), each with its test and the rule under
which it counts as supported. Confirmatory: H2, H6, H7. All others are reported as pre-registered secondary
tests. A hypothesis whose rule is not met is reported as not supported; none is rewritten.

## Checks

Per node type as `freeze_wpD.json` → `checks` (exact for the nodes that were bitwise equal in every honest
comparison; tolerance for the text encoders, VAE decode and the ESRGAN upscaler; inherit for nodes covered by a
neighbouring check). Sampler sub-jobs with trajectories use the ESJ check at the ESJ frozen thresholds
(`thresholds_v2_sdxl_euler.json`, sha256 in the freeze file). Thresholds come from calibration-split honest
variation only; the margins are stated in `checks_rationale`. Known limitation: they were not re-tuned on the
dev split across generations (no dev-split cross-generation data in the compressed schedule).

## Attack list (final)

AD1–AD9 as in research plan §6 and `daps/attacks`. AD8 (tolerance-exploiting perturbation) is the expected weak
point and is reported separately. 20 test jobs per attack, the same jobs for every attack; honest controls split
and unsplit (20 each); labels never reach the verifier.

## Grids and repetitions

As `freeze_wpD.json` → `grids`. Compressed by operator decision: testbed 5 repetitions per cell (plan 30),
attacks 20 jobs (plan 100), simulator 50 repetitions (plan 200). With these counts the confidence intervals are
wide; effect sizes are reported with intervals, and the paper says the study is underpowered relative to the plan.

## Simulator

Acceptable makespan error: median ≤ 10 %, 90th percentile ≤ 20 %, best policy preserved in ≥ 18 of 20
configurations. Below the bars, simulator-only results are reported as indicative; above, only as sensitivity.

## Deviations already known at the freeze

* The freeze is by the assistant on the operator's approval, not by the paper author.
* No pilot preceded the effect-size thresholds (the pilot runs in parallel, for sizing only).
* Cross-group Spark links run through SSH tunnels (only TCP 22 passes between the two Spark groups).
* RunPod credit left at the freeze: US$4.21, so main runs use the Sparks; RTX cards enter through the profiles
  and honest-variation data of the two RunPod passes (simulator studies).
