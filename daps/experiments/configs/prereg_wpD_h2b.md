# Pre-registration: H2b addendum (capacity under concurrent load on capped discrete cards)

Written and committed on 2026-12-02 before any H2b pod was created. Its sha256 is recorded in the addendum
`freeze_wpD_h2b.json`, which `daps/tools/h2b_lead.py` writes on the lead pod after the pilot and before the first
grid cell. Nothing in `freeze_wpD.json`, `prereg_wpD.md` or the frozen thresholds changes. H2 stays "not supported"
and is reported unchanged; H2b is reported next to it. Plan: runbook §8.4.

## Question and hypothesis

When requests arrive concurrently, does splitting a workflow across cards (D) serve more requests within a latency
bound than whole-job dispatch to the least-loaded card (P1)?

**H2b (confirmatory):** at load (b), for W2 and W4, D serves at least 10 percentage points more requests within the
latency bound than P1, **or** cuts the median latency by at least 10 % against P1. Supported if this holds for at
least one of W2 and W4 in the main grid and in the same direction in the confirmatory block. Load (a) and load (c)
are secondary.

## Pool

- Four rented GPU pods with one RTX 4090 each (RunPod Secure, global networking, private addresses only), one DAPS
  worker per pod, memory cap 12 GB emulated (`--cap-gb 12`), inbound hand-offs through the `home100m40ms` shaper.
  The RTX 4090 is a calibrated device of the frozen checks (`verification_wpD3.json`); 4 x RTX 3090 and
  multi-GPU pods were not available on 2026-12-02.
- Host RAM per worker limited to 16 GB through cgroup v2 if the pod allows it (`h2b_pod.sh ramprobe`); otherwise
  no limit. The limit actually applied to each worker is recorded in the addendum and reported.
- Profiles: the extension's RTX 4090 profiles at the 12 GB cap (`daps/docs/ops/2026-12-02-h2-ext/profiles_h2_c12.json`,
  same device and cap). Verification config: `verification_wpD3.json`. Policies P0, P1 and D as frozen.

## Pilot (dev prompts; sizing only, never a result)

- W2 and W4: P0, one request at a time, 10 requests. **Latency bound = 3 x the P0 median** of that workflow.
- W2 and W4: P1 at a saturating Poisson rate (W2 1.0/s, W4 0.25/s), 16 requests (2 warm-up). **P1 throughput** =
  completed measured requests / (last completion − first measured arrival). **Load (b) = 0.7 x, load (c) = 1.0 x**
  that throughput.
- **Go/no-go:** mean model loads per request in the P1 pilot cell (ComfyUI "Requested to load" lines of all four
  workers, before and after the cell). If it is below 1.0 for both W2 and W4, the condition H2b is about does not
  occur on this pool: the pass stops and that is the reported finding.

## Main grid (test prompts, `prompts_test.txt`) and confirmatory block (`prompts_confirm200.txt`)

- Load (a), one at a time: P0, P1, D; 10 measured requests after 2 warm-up (secondary; reduced from 30 for budget).
- Loads (b) and (c), open loop: P1 and D; 30 measured requests after 3 warm-up, trace seed 11.
- Confirmatory: load (b), P1 and D, W2 and W4, 30 measured after 3 warm-up, trace seed 20261204.
- Main cells run in a random order (seed 20261204), then the confirmatory block. A cell runs only if the lead pod's
  remaining lifetime covers its estimated duration plus 15 minutes; skipped cells are listed in the status file
  and reported.
- Latency = arrival to job done (queueing included). Served share = measured requests done within the bound.
- Test prompts may overlap with those of wpD3 and wpD4; nothing is tuned on them.

## Analysis (fixed now)

Per cell: served share within the bound with a Wilson 95 % interval, median and p95 latency with bootstrap 95 %
intervals (10,000 resamples, seed 20261204), throughput, model loads per request. H2b verdict by the rule above.
Budget: at most the RunPod balance above a US$2 floor; pods remove themselves at their lifetime.
