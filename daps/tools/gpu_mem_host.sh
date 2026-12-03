#!/bin/bash
# Host-side GPU memory of ONE research container on a DGX Spark (GB10 unified memory), for the memory-cap check
# (runbook 6.1). Inside a container nvidia-smi lists no processes (PID namespace) and memory.used is [N/A], so
# this runs on the host: every PERIOD seconds it sums `nvidia-smi --query-compute-apps used_memory` over the
# container's processes (`docker top`). It waits for the container to appear and stops when it is gone.
#   gpu_mem_host.sh <run-id> [period-s]      -> ~/esj/runs/<run-id>/gpu_mem_host.csv  (utc, used MiB, n processes)
# Started by daps_run.sh beside the run; reads nothing else and writes only that file.
set -u
rid=$1; period=${2:-0.5}; name="esj-$(echo "$rid" | tr 'A-Z' 'a-z')"; out=~/esj/runs/$rid/gpu_mem_host.csv
for _ in $(seq 1 600); do docker inspect "$name" >/dev/null 2>&1 && break; sleep 1; done
docker inspect "$name" >/dev/null 2>&1 || exit 0
mkdir -p "$(dirname "$out")"; echo "utc,used_mib,n_proc" > "$out"
while [ "$(docker inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" = true ]; do
  pids=$(docker top "$name" -eo pid 2>/dev/null | tail -n +2 | tr -d ' ' | paste -sd'|' -)
  read -r mib n < <(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader,nounits 2>/dev/null \
    | awk -F', *' -v p="^(${pids:-none})$" '$1 ~ p {s += $2; k++} END {print s + 0, k + 0}')
  echo "$(date -u +%FT%T.%3NZ),$mib,$n" >> "$out"
  sleep "$period"
done
