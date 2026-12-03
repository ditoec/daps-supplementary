# H2 extension: plan and exact steps (built 2026-12-01 evening UTC; folder dated 2026-12-02)

**Status: executed 2026-12-01 18:21–19:57 UTC (results in README.md).** Exploratory, after the G-D2 freeze, **dev split only** (`artifact/experiments/configs/prompts_dev.txt`).
The frozen H2 verdict (not supported on the pre-registered Spark grid, `experiments/analysis/placement.json`) is not
changed by anything here. Operator decision "Yes, start now" (2026-12-02, WIB). Budget: balance US$19.97, floor US$2,
no top-up assumed.

**Question.** On discrete consumer cards that must offload over PCIe, joined by a fast private network, does splitting
a workflow (policy D) beat whole-workflow dispatch (P0) by the frozen H2 margin (median makespan cut ≥ 10 %)?

## Pool and emulation

| Item | Choice |
|---|---|
| Pods | 4 × RTX 4090 Secure (US$0.89/h), EU-RO-1, global networking (private network, private addresses 10.x), **no port published** |
| Coordinator | on pod1 (it also hosts a worker; the coordinator is light) |
| Verifier | verify-only planning provider of device `spark` (as in wpD3 and E5: the frozen calibrated pairs hold `rtx4090 → spark`, not `rtx4090 → rtx4090`) |
| Relay | one CPU pod (US$0.12/h) behind a token path: code in, results out; it carries no worker traffic |
| Caps | W2 and W4 at emulated **12** and **16** GB (the worker's `--cap-gb`: ComfyUI `--reserve-vram (total − cap)` plus a per-process CUDA allocation cap); W5 at the natural **24 GB** card (planner cap 24, worker cap = card) |
| Why W5 only at 24 | the FLUX sampler needs 23.78 GB (profile): neither P0 nor D can place it at 12 or 16 GB (planner evidence), and the 4090 holds 23.52 GiB (the worker accepts at most 23.5), so the planner cap is the card's nominal 24 GB |
| Emulation, honestly | a 24 GB card capped to 12/16 GB reproduces the offload traffic over PCIe and the model-swap pattern of a smaller card; it does not reproduce a smaller card's memory bandwidth or its smaller L2 cache, and the host has 61 GB of RAM for offloaded weights |

## Policies and cells

P0 (whole workflow, frozen), D (frozen), D-ver (frozen ablation), **D-cal** (post-freeze; `daps/policies/daps_cal.py`).
10 requests per cell, closed loop, every cell starts cold (`/free` on all workers), seeded request trace, cells in a
random order within the block (seed 20261202). Grids: `grid_h2_c12.json`, `grid_h2_c16.json`, `grid_h2_c24.json`.

## D-cal (new variant; D is untouched)

Same as D, with two measured terms: a hand-off costs `o_ho + n_rtt·RTT + bytes/goodput` (D: `RTT/2 + bytes/goodput`)
and a sub-job on a provider that holds none of the workflow's sub-jobs adds `o_sj`. The three parameters are
**measured on the pool before the grid** (`tools/dcal_probe.py measure` and `fit`; micro-benchmarks, not the grid):
`o_sj` = median (client wall time − ComfyUI execution time) of the trivial sub-job of W2 through the worker;
`o_ho` = median over three sizes of (push time through `daps.handoff` − D's transfer term at the link probe's RTT and
goodput); `n_rtt` stays 0.5 (one RTT regime). With D's values it places exactly as D (unit test).

## Steps (each pod command: `exec-pod … bash /work/daps-ws/daps/tools/h2_pod.sh <command>`)

1. **Bundle and relay.** `git archive` of `daps/` at the committed HEAD plus the ESJ submodule's `code` and
   `experiments/configs`; relay pod; `daps-ws.tgz` and `gpu_pass.sh` uploaded.
2. **Pods** with `PASS=h2`, `LIFETIME_MIN` 270/265/265/265 (self-removal guard). Start command retries the fetch
   (the first start with global networking cannot resolve the relay name; see the incident in the LOG).
3. **Profiles** (about 15 min, parallel): pod1 cap 12 (W2, W4), pod2 cap 16 (W2, W4), pod3 cap 23.5 (W5); each merged
   with `merge_profiles.py` into `profiles-c<cap>-<pod>.json`, put on the relay. The cap check is the profile's peak
   memory (nvidia-smi) per node.
4. **Links** (`linkprobe.py`, TCP, private addresses): serve on all pods; probe the 6 pairs; merge to `links_h2.json`.
5. **D-cal parameters:** workers at cap 12 on all pods; `measure` on pod1 (peer pod2) and pod3 (peer pod4);
   `fit` → `dcal_params.json`.
6. **Grid, block by block** (c12, c16, c24): workers restarted with the block's cap; coordinator on pod1:
   `testbed_run.py --grid grid_h2_<blk>.json --workers workers.local.json --profiles <blk profiles> --verification
   2026-12-01-wpD3/verification_wpD3.json --links links_h2.json --prompts prompts_dev.txt --reps 10 --wp wpD3
   --shuffle-seed 20261202`. Run folders collected (`collect`), downloaded, sanitized.
7. **Teardown:** delete pods and relay, read the lists back, read the balance.
8. **Analysis:** `tools/h2ext_report.py` → `results_h2ext.json`, `fig_h2ext_makespan.png`.

## Stop rules

Every `create` and each block start: read the balance first. Delete all pods when the balance reaches US$2 (rate
US$3.68/h). If the money does not cover the whole grid: fewer repetitions first, then drop the c16 block; log it.
