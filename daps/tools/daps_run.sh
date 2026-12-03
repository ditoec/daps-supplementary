#!/bin/bash
# Run tools/worker_smoke.py in a research container on THIS Spark, under the ESJ spark_run.py guards
# (label research=esj, memory and disk guards, co-tenant log). Meant to be started detached:
#   nohup setsid bash ~/esj/code/daps-ws/daps/tools/daps_run.sh <run-id> <margin-gb> <worker_smoke args...> \
#       > ~/esj/logs/<run-id>.log 2>&1 < /dev/null &
# The deployed DAPS and artifact commits are read from ~/esj/code/daps-ws/DEPLOYED_COMMITS.
set -u
rid=$1; margin=$2; shift 2
read -r dc tc < ~/esj/code/daps-ws/DEPLOYED_COMMITS
args=$(printf '%q ' "$@")
cd ~/esj || exit 1
# GB10: CUDA context creation fails with "out of memory" when page cache is high although MemAvailable is fine
# (ESJ finding 2026-11-26; seen again on Spark-1 and Spark-4 2026-12-01), so drop our own files from the cache first
python3 ~/esj/code/tools/evict_cache.py "~/esj/runs/*" "~/esj/models/*" "~/esj/code/daps-ws/*" > /dev/null 2>&1 || true
# host-side GPU memory of the container (GB10: not readable inside it), ~/esj/runs/<run-id>/gpu_mem_host.csv
nohup bash "$(dirname "$0")/gpu_mem_host.sh" "$rid" > /dev/null 2>&1 < /dev/null &
# disk floor: DAPS_DISK_MIN_GB (default 50 GB; the ESJ 200 GB guard set aside by the operator, 2026-12-01)
exec python3 "$(dirname "$0")/spark_run_disk.py" --run-id "$rid" --margin-gb "$margin" --git-commit "$dc" -- bash -c \
  "export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/opt/esj/code/daps-ws/daps:/opt/esj/code/daps-ws/artifact/code DAPS_RUNS=/runs DAPS_GIT_COMMIT=$dc DAPS_TRAJVER_COMMIT=$tc; python /opt/esj/code/daps-ws/daps/tools/worker_smoke.py --run-id $rid $args"
