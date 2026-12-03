# DAPS supplementary material

Code, frozen pre-registration, run records and analysis outputs for the paper *Per-Node Verification and Fair
Settlement of Partitioned Diffusion Workflows on Untrusted Decentralized GPUs* by Anjas Risky Maradita and Pujianto
Yugopuspito (Graduate Informatics Program, Universitas Pelita Harapan). The manuscript is not part of this repository.

Every number in the paper's results comes from a JSON file in `daps/experiments/analysis/`. Each of those files names
the run IDs it was computed from, the analysis script and the SHA-256 of the frozen pre-registration, so any table can
be recomputed from the run records below.

## Contents

| Path | Contents |
|---|---|
| `daps/daps/` | Library: workflow-to-DAG conversion, partitioning, placement policies (P0 to P5, D and its ablations), coordinator and workers, hand-off commitments, per-node checks, attacks, discrete-event simulator, analytical model and Monte Carlo, economics, analysis |
| `daps/comfyui_daps/` | ComfyUI custom nodes for sending and receiving hand-off tensors and for memory caps |
| `daps/program/` | Solana escrow program (fork of the companion study's `trajescrow` with an added `compensate` instruction) and its client |
| `daps/tools/` | Run drivers (DGX Spark, RunPod, open-loop testbed, H2b pool), link shaping and probing, assembly and figure scripts |
| `daps/tests/unit/` | Unit tests (CPU only) |
| `daps/experiments/configs/` | Frozen pre-registration (`freeze_wpD.json`, `prereg_wpD.md`, hashes in `freeze_wpD.sha256.json`), the H2b addendum (`prereg_wpD_h2b.md`), workloads, link profiles, prices |
| `daps/experiments/runs/` | Sanitized run records, one folder per run (manifest, summary, logs; no raw tensors or images) |
| `daps/experiments/analysis/` | Analysis outputs behind every table and figure of the paper |
| `daps/docs/ops/` | Operations log (`LOG.md`), run catalog, figures and dated reports, including the invalid first H2b attempt kept for the record |
| `docs/c5-analytical-model.md` | Statements and derivations of the analytical model (detection over k sub-jobs, deterrence, departure loss) |
| `artifact/` | Git submodule: the companion study's public repository at tag `v2.1` (doi:10.5281/zenodo.24642226), which provides the trajectory check, statistics and escrow orchestrator that DAPS imports, and the prompt splits named in the freeze file |

## Reproducing

Clone with the submodule and install (Python 3.11 or later, CPU is enough for the tests and the analysis):

```bash
git clone --recurse-submodules https://github.com/ditoec/daps-supplementary.git
cd daps-supplementary/daps
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt     # installs ../artifact/code and this package, editable
pytest tests/unit
```

The tests were written on macOS and Linux. On Windows three fail for platform reasons: two check POSIX file
permissions (`chmod 600`) and one coordinator test appears to depend on sub-50 ms sleep timing.

**Recompute an analysis from the run records.** Each file in `experiments/analysis/` lists its `run_ids` and its
`freeze_sha256`. The analysis modules rewrite their file in `experiments/analysis/` in place, so `git diff` shows
any difference from the published result. For example, the placement table:

```bash
python -m daps.analysis.placement --freeze <freeze_sha256> <run_id> [<run_id> ...]
git diff experiments/analysis/placement.json    # only generated_by.commit should change
```

The other families work the same way (`capacity`, `capacity_h2b`, `reclaim`, `settlement`, `sharing_json`, `simval`,
`theory_checks`, `attacks_nodes`). The usage line at the top of each module gives its arguments. Two blocks come from a
second step. A `confirmatory` block holds the same module's output for the run IDs listed inside it, and the
`memory_yield` block of `reclaim.json` is added by `tools/reclaim_memyield.py`. `hv_nodes.json` and `economics.json`
are assembled by `tools/hv_nodes_assemble.py` and `tools/wpd5_econ.py`. Figures are drawn from the analysis files by
`tools/fig_*.py`.

**Re-run the experiments.** The GPU runs need the pinned ComfyUI checkout, the model files listed in
`experiments/configs/models.json` and the hardware described in the paper (DGX Spark units, rented RTX 5090, 4090 and
3090 cards). The drivers are `tools/spark_run.py`, `tools/testbed_run.py`, `tools/gpu_pass.sh`, `tools/h2ext.py` and
`tools/h2b_lead.py` (with `tools/runpod_ctl.py` and `tools/h2b_boot.sh`). The escrow runs need a Solana validator or
Devnet and the program in `program/`. The simulator runs need no GPU (`python -m daps.simrun CONFIG.json --name <name>`, configurations in
`experiments/configs/wpD5/`).

## Notes on the records

- **Commit IDs.** The `commit` and `generated_by` fields refer to the authors' development repository, of which this
  repository is a snapshot. `EXPORT.json` gives the snapshot's source commit.
- **Pre-registration.** The two frozen files are byte-identical to the frozen versions, so their SHA-256 matches
  `freeze_wpD.sha256.json` and the `freeze_sha256` of every run and analysis file. Deviations from the plan are listed
  in the paper and in `daps/docs/ops/LOG.md`.
- **Redaction.** Host names, internal addresses, tokens and the names of people who are not authors were replaced
  (people are named by role, for example "the operator") everywhere except the two frozen files. Raw tensors and
  images are not included.

## Licence

Code (`daps/daps/`, `daps/comfyui_daps/`, `daps/tools/`, `daps/tests/`, `daps/program/`) is under the MIT licence
([LICENSE](LICENSE)). Run records, analysis outputs, configurations, documentation and figures are under CC BY 4.0
([LICENSE-DATA.md](LICENSE-DATA.md)).

## Citation

Please cite the paper and this archive: Maradita, A. R., & Yugopuspito, P. (2026). *Supplementary material for "Per-Node Verification and Fair Settlement of Partitioned Diffusion Workflows on Untrusted Decentralized GPUs"* (v1.0) [Software]. Zenodo. https://doi.org/10.5281/zenodo.24768233
