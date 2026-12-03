# DAPS run catalog

Built 2026-12-01 with `tools/run_catalog.py` (copied unchanged from the ESJ artifact) on each Spark, where
the images are, then merged by run ID: `runs.csv` (one row per run: inputs such as code and ComfyUI commits,
models, prompts, seeds, sampler, node and provider; outputs such as jobs, image hashes, images on disk and
times) and `sheets/<run_id>.jpg` (contact sheets of the first 8 images of runs that keep images). Wrapper runs
(`*-hvwrap-*`, `*-profwrap-*`) are left out: their results are in the `hv-*` / `prof-*` runs they start. RunPod
runs are catalogued from their metadata in `experiments/runs/` (their images stayed on the pods). Nothing that
matches a host name or an internal address is written. Pre-freeze runs only (calibration prompts).

Rebuild (on each Spark, then merge by `run_id`):

```bash
python3 ~/esj/code/daps-ws/daps/tools/run_catalog.py ~/esj/runs/2026113*-wpD* ~/esj/runs/20261201-wpD* --out ~/esj/catalog-daps --sheet 8
```

wpD5 simulator runs (`*-wpD5-sim-*`, 3900, no images) are catalogued in
`docs/ops/2026-12-01-wpD5/runs_table.csv`: one row per run with its metrics, freeze hash, request-trace sha256 and
summary hashes (`tools/wpd5_results.py`). They are not in `runs.csv`, whose columns describe image runs.

Close-out 2026-12-01: 46 further runs (RunPod passes 1–2, memory-cap, escrow, E4/E5 and other metadata-only runs)
were catalogued locally from `experiments/runs/` with the same tool and merged by `run_id` (362 rows). Runs without
job records (worker `serve` folders, coordinators, link probes) are not rows of `runs.csv`; their results are in the
analysis JSONs and the per-study READMEs.

