#!/bin/bash
# Build the code bundle for a pod pass driven over SSH (H2b, runbook 8.4), from COMMITTED code only:
#   daps/                         git archive of the paper repo's daps/ at HEAD
#   artifact/code, artifact/experiments/configs   git archive of the ESJ artifact submodule at its HEAD
#   DEPLOYED_COMMITS              "<paper repo HEAD> <artifact HEAD>" (read by gpu_pass.sh into every manifest)
# Usage (Git Bash, repository root):  bash daps/tools/h2b_bundle.sh OUT_DIR
# Writes OUT_DIR/daps-ws.tgz, OUT_DIR/gpu_pass.sh, OUT_DIR/relay_local.py, OUT_DIR/h2b_pod.sh.
set -euo pipefail
out=${1:?OUT_DIR}; mkdir -p "$out"
root=$(git rev-parse --show-toplevel); cd "$root"
[ -z "$(git status --porcelain -- daps)" ] || { echo "daps/ has uncommitted changes: commit first (the bundle is HEAD)"; exit 1; }
dc=$(git rev-parse HEAD); tc=$(git -C artifact rev-parse HEAD)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
git -c core.autocrlf=false archive --format=tar HEAD daps | tar -x -C "$tmp"
git -C artifact -c core.autocrlf=false archive --format=tar --prefix=artifact/ HEAD code experiments/configs | tar -x -C "$tmp"
echo "$dc $tc" > "$tmp/DEPLOYED_COMMITS"
tar --owner=0 --group=0 --numeric-owner -czf "$out/daps-ws.tgz" -C "$tmp" daps artifact DEPLOYED_COMMITS   # root-owned: tar on the pod must not chown to a Windows uid
for f in gpu_pass.sh relay_local.py h2b_pod.sh; do git show "HEAD:daps/tools/$f" > "$out/$f"; done   # committed copies, LF line endings
echo "bundle: $out/daps-ws.tgz ($(du -h "$out/daps-ws.tgz" | cut -f1)), commits $dc $tc"
