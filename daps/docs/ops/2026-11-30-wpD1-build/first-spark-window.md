# First Spark window after the wpD1 hardware-free build: what to run

For the operator, once the VPN works (gap G1) and the Spark administrator has agreed the port range and quiet windows (G4).
Addresses, ports and container names go only in the git-ignored `daps/docs/local-nodes.md`; below they
are placeholders. Every step runs inside a research container (`tools/spark_run.py`, label `research=esj`).
Log each step in `daps/docs/ops/LOG.md`. Nothing here needs the model approvals except step 4.

1. **Install** on each Spark (in the container): `pip install -r daps/requirements-dev.txt`, then
   `pytest daps/tests/unit` (expect all passing; it needs no GPU).
2. **Link matrix (runbook §2.3).** On every Spark: `python daps/tools/linkprobe.py serve --bind <internal-ip> --port <port>`.
   From every other Spark: `python daps/tools/linkprobe.py probe --a sparkI --b sparkJ --target <ip>:<port> --bind <own-ip> --run-id <run_id>`.
   The result is `daps/experiments/configs/links_measured.json` (labels only). Then the shaper acceptance:
   the same probe through `python daps/tools/shaper.py --profile home100m40ms --bind <ip> --port <p> --target <ip>:<port>`,
   30 transfers at 1 MB and 50 MB, against ±5 % goodput and ±2 ms RTT (runbook 3.4).
3. **GPU tests (runbook 3.1, 3.2).** Two ComfyUI workers at `8b25bbc` with `comfyui_daps` and `KSamplerTrajectory`
   symlinked into `custom_nodes/`, `DAPS_MEM_CAP_GB` set, SD1.5 staged; a hand-off server per worker
   (`daps.handoff.Server`); then `DAPS_COMFY_A=… DAPS_COMFY_B=… DAPS_HANDOFF_B=… pytest daps/tests/integration -m integration`.
4. **After model approval (G3):** stage and hash the models of `daps/experiments/configs/models.json` on all six
   Sparks (fill `sha256`), then one W1 image per Spark (wpD0 acceptance).
5. **wpD2 measurements, quiet windows only:** `python -m daps.profile …` per workflow, device and cap;
   `python -m daps.hv inputs …` on Spark-4 (calibration/dev prompts only) and `python -m daps.hv run …` per device;
   sharing modes with `daps.sharing.m1_launch_plan` and `daps.sharing.run_jobs`. Never start the CUDA MPS daemon.
6. **Escrow:** the fork's deploy keypair (`anchor keys sync` in `daps/program`), local-validator test
   (`DAPS_LOCALNET=1 pytest daps/tests/integration/test_escrow_localnet.py`), then Devnet only with the operator.
