#!/bin/bash
# DAPS H2b pod controller (runbook 8.4): ONE pod with N GPUs, one worker per GPU, driven over SSH with
# `runpod_ctl.py exec POD -- bash /work/h2b_pod.sh <command>`. Every call returns within seconds: long jobs run in
# the background and are followed with `status`.
#
#   bash h2b_pod.sh boot                       loopback relay + gpu_pass.sh (PASS=h2) in the background; the code
#                                              bundle and gpu_pass.sh must be in /work/relay first (runpod_ctl put)
#   bash h2b_pod.sh status                     setup progress, workers, GPU memory, background jobs
#   bash h2b_pod.sh ramprobe                   host RAM, swap, cgroup v2 memory control, model read speed from disk
#   bash h2b_pod.sh serve-all CAP RAMGB SHAPE  one worker per GPU: GPU i on 127.0.0.(11+i), ComfyUI on 47141+i,
#                                              memory cap CAP GB (emulated), host RAM RAMGB GB per worker (0 = no
#                                              limit; needs cgroup v2 memory control), inbound shaper SHAPE
#                                              (e.g. home100m40ms); writes $W/workers.local.json
#   bash h2b_pod.sh serve-one CAP RAMGB SHAPE IP  one pod per worker (global networking): GPU 0 on private IP
#   bash h2b_pod.sh netinfo                    private address, GPU, RAM
#   bash h2b_pod.sh stop-all
#   bash h2b_pod.sh profile CAP "W2 W4"        per-node profiles on GPU 0 at that cap (workers stopped first)
#   bash h2b_pod.sh coord NAME GRID PROFILES PROMPTS SEED [FREEZE]   testbed coordinator in the background
#   bash h2b_pod.sh reloads RUNDIR             model loads per request from the workers' ComfyUI logs (go/no-go)
#   bash h2b_pod.sh collect TAG                pack the wpD7 run folders (no raw/, no images) into $OUT
set -u
[ "${1:-}" = boot ] || . /work/h2.env
W=${W:-/work}; OUT=$W/out; mkdir -p $OUT
D=$(date -u +%Y%m%d)
log() { echo "$(date -u +%FT%TZ) [h2b] $*" | tee -a $OUT/h2b.log; }
ngpu() { nvidia-smi --query-gpu=index --format=csv,noheader | wc -l; }
CG=/sys/fs/cgroup
cg_ready() {  # cgroup v2 with the memory controller delegable to children of the container's cgroup
  [ -f $CG/cgroup.controllers ] && grep -qw memory $CG/cgroup.controllers || return 1
  grep -qw memory $CG/cgroup.subtree_control 2>/dev/null && return 0
  mkdir -p $CG/init 2>/dev/null || return 1
  for p in $(cat $CG/cgroup.procs 2>/dev/null); do echo $p > $CG/init/cgroup.procs 2>/dev/null; done
  echo +memory > $CG/cgroup.subtree_control 2>/dev/null
}
cmd=${1:-}; shift || true
case "$cmd" in
  boot)
    mkdir -p $W/relay $OUT
    [ -f $W/relay/daps-ws.tgz ] && [ -f $W/relay/gpu_pass.sh ] || { echo "put daps-ws.tgz and gpu_pass.sh in $W/relay first"; exit 1; }
    pgrep -f relay_local.py >/dev/null || nohup python3 $W/relay_local.py --dir $W/relay --port 8000 > $OUT/relay.log 2>&1 < /dev/null &
    sleep 1
    # gpu_pass.sh: environment, models, then /work/h2.env and wait; its LIFETIME_MIN guard removes the pod
    ( export RELAY=http://127.0.0.1:8000 PASS=h2 CARD=${CARD:-rtx3090} CAP_GB=${CAP_GB:-12} ROLE=h2b
      nohup bash $W/relay/gpu_pass.sh > $OUT/gpu_pass.out 2>&1 < /dev/null & )
    log "boot: relay on 127.0.0.1:8000, gpu_pass.sh started (PASS=h2, LIFETIME_MIN=${LIFETIME_MIN:-?})"; echo booted ;;
  status)
    cat $W/out/READY.txt 2>/dev/null || { echo "setting up:"; tail -4 $W/out/gpu.log 2>/dev/null; }
    for f in $W/w*.rid; do [ -f "$f" ] || continue; r=$(cat $f); printf '%s %s\n' "$(basename $f .rid)" "$( [ -f $DAPS_RUNS/$r/READY ] && echo ready || echo starting)"; done
    nvidia-smi --query-gpu=index,memory.used,memory.total,utilization.gpu --format=csv,noheader
    free -g | head -2
    pgrep -af "profile|testbed_run" | grep -v pgrep | cut -c1-150 || true ;;
  ramprobe)
    echo "host RAM:"; free -g | head -3
    echo "cgroup v2 controllers: $(cat $CG/cgroup.controllers 2>/dev/null || echo none)"
    echo "container memory.max: $(cat $CG/memory.max 2>/dev/null || echo n/a)"
    if cg_ready; then echo "per-worker RAM limit: AVAILABLE (memory controller delegated)"; else echo "per-worker RAM limit: NOT available"; fi
    f=/models/checkpoints/sd_xl_refiner_1.0.safetensors
    [ -f $f ] && { echo "model read from disk (O_DIRECT, 2 GB):"; dd if=$f of=/dev/null bs=16M count=128 iflag=direct 2>&1 | tail -1; } ;;
  serve-all)
    cap=$1; ram=$2; shape=$3; n=$(ngpu)
    bash $0 stop-all >/dev/null
    limit=0; if [ "$ram" != 0 ]; then cg_ready && limit=1 || { echo "RAM limit requested but cgroup memory control is not available"; exit 3; }; fi
    py="import json; w=[]"
    for i in $(seq 0 $((n-1))); do
      ip=127.0.0.$((11+i)); rid=$D-wpD7-h2b-serve-g$i-01; k=1
      while [ -d $DAPS_RUNS/$rid ]; do k=$((k+1)); rid=$D-wpD7-h2b-serve-g$i-0$k; done
      echo $rid > $W/w$i.rid
      pre=""; if [ $limit = 1 ]; then mkdir -p $CG/h2b-w$i; echo "${ram}G" > $CG/h2b-w$i/memory.max; pre="echo \$\$ > $CG/h2b-w$i/cgroup.procs;"; fi
      nohup bash -c "$pre exec env CUDA_VISIBLE_DEVICES=$i $PY $DAPS_WS/daps/tools/worker_smoke.py --run-id $rid --cap-gb $cap \
          --bind $ip --comfy-port $((47141+i)) --shape $shape --hours ${HOURS:-6} serve" > $OUT/$rid.log 2>&1 < /dev/null &
      py="$py; w.append({'id': 'g$i', 'owner': 'o$i', 'device': '${CARD}', 'mem_cap_gb': $cap, 'url': 'http://$ip:47130', 'handoff': '$ip:47103', 'shaped': {'$shape': '$ip:47110'}})"
      log "serve g$i: $rid cap=$cap ram=${ram}G (limit=$limit) bind=$ip shape=$shape"
    done
    $PY -c "$py; json.dump({'workers': w, 'verifier': {'id': 'vfy', 'owner': 'ov', 'device': 'spark'}}, open('$W/workers.local.json', 'w'), indent=1)"
    echo "started $n workers (RAM limit: $limit)" ;;
  serve-one)
    # one pod per worker (global networking): GPU 0 on this pod's private address IP
    cap=$1; ram=$2; shape=$3; ip=$4
    bash $0 stop-all >/dev/null
    limit=0; if [ "$ram" != 0 ]; then cg_ready && limit=1 || { echo "RAM limit requested but cgroup memory control is not available"; exit 3; }; fi
    rid=$D-wpD7-h2b-serve-$CARD-01; k=1
    while [ -d $DAPS_RUNS/$rid ]; do k=$((k+1)); rid=$D-wpD7-h2b-serve-$CARD-0$k; done
    echo $rid > $W/w0.rid
    pre=""; if [ $limit = 1 ]; then mkdir -p $CG/h2b-w0; echo "${ram}G" > $CG/h2b-w0/memory.max; pre="echo \$\$ > $CG/h2b-w0/cgroup.procs;"; fi
    nohup bash -c "$pre exec env CUDA_VISIBLE_DEVICES=0 $PY $DAPS_WS/daps/tools/worker_smoke.py --run-id $rid --cap-gb $cap         --bind $ip --shape $shape --hours ${HOURS:-6} serve" > $OUT/$rid.log 2>&1 < /dev/null &
    log "serve-one: $rid cap=$cap ram=${ram}G (limit=$limit) bind=$ip shape=$shape"; echo "started $rid (RAM limit: $limit)" ;;
  netinfo)
    echo "pod=${RUNPOD_POD_ID:-?}"; hostname -I; nvidia-smi --query-gpu=name,memory.total --format=csv,noheader; free -g | head -2 ;;
  stop-all)
    for f in $W/w*.rid; do [ -f "$f" ] && touch $DAPS_RUNS/$(cat $f)/STOP 2>/dev/null; done
    for t in $(seq 1 20); do pgrep -f "worker_smoke.py.*serve" >/dev/null || break; sleep 1; done
    pkill -f "worker_smoke.py.*serve" 2>/dev/null; sleep 2; pkill -f "ComfyUI/main.py" 2>/dev/null
    for d in $CG/h2b-w*; do [ -d $d ] && rmdir $d 2>/dev/null; done
    rm -f $W/w*.rid; echo stopped ;;
  profile)
    cap=$1; wfs=$2; bash $0 stop-all >/dev/null; cn=$(echo $cap | tr -d .)
    ( for w in $wfs; do lw=$(echo $w | tr A-Z a-z); rid=$D-wpD7-h2b-profwrap-$lw-c$cn-01
        log "profile $w cap=$cap"
        CUDA_VISIBLE_DEVICES=0 $PY $DAPS_WS/daps/tools/worker_smoke.py --run-id $rid --cap-gb $cap exec -- $PY -m daps.profile \
            --worker '{WORKER}' --handoff '{HANDOFF}' --workflow $w --device $CARD --cap $cap --name h2b-prof-$lw-c$cn \
            --cold 2 --warm 4 --power-ms 100 --wp wpD7 > $OUT/$rid.log 2>&1; log "profile $w rc=$?"
      done
      dirs=$(ls -d $DAPS_RUNS/*-wpD7-h2b-prof-*-c$cn-* 2>/dev/null | tr '\n' ' ')
      $PY $DAPS_WS/daps/tools/merge_profiles.py $dirs --model-sizes $DAPS_WS/daps/experiments/configs/wpD5/model_sizes.txt \
          --out $OUT/profiles-c$cap.json > $OUT/merge-c$cap.log 2>&1; log "merge rc=$?"
      echo done > $OUT/profile-c$cap.done ) > $OUT/profile-c$cap.log 2>&1 < /dev/null &
    echo "profile c$cap started: $wfs" ;;
  coord)
    name=$1; grid=$2; prof=$3; prompts=$4; seed=$5; fr=${6:-}
    nohup $PY $DAPS_WS/daps/tools/testbed_run.py --grid $grid --workers $W/workers.local.json --profiles $prof \
        --verification $DAPS_WS/daps/docs/ops/2026-12-01-wpD3/verification_wpD3.json --prompts $prompts --wp wpD7 \
        --shuffle-seed $seed ${fr:+--freeze $fr} > $OUT/coord-$name.log 2>&1 < /dev/null &
    log "coordinator $name started (pid $!)"; echo started ;;
  reloads)
    # ComfyUI logs "loaded completely" / "Requested to load" when a model is (re)loaded onto the GPU
    for f in $DAPS_RUNS/*-wpD7-h2b-serve-g*/logs/worker_W.log; do
      printf '%s requested_to_load=%s loaded=%s\n' "$(basename $(dirname $(dirname $f)))" \
        "$(grep -c 'Requested to load' $f)" "$(grep -c -E 'loaded completely|loaded partially' $f)"; done ;;
  collect)
    tag=$1; (cd $DAPS_RUNS && tar --exclude='raw' --exclude='*.safetensors' --exclude='*.png' --exclude='images' \
        -cf $OUT/h2b-runs-$tag.tar $(ls -d *-wpD7-* 2>/dev/null)); ls -la $OUT/h2b-runs-$tag.tar ;;
  *) sed -n 2,22p "$0"; exit 2 ;;
esac
