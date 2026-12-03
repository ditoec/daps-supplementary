#!/bin/bash
# DAPS H2-extension pod controller (exploratory, after the freeze, DEV split). Runs ON a pod that gpu_pass.sh (PASS=h2)
# prepared, and is driven from outside with `exec-pod` (each call returns within 25 s: long jobs run in the background
# and are polled with `status`).
#
#   bash h2_pod.sh netinfo                     addresses of this pod (private network)
#   bash h2_pod.sh serve CAP IP                start a worker (memory cap CAP GB emulated on this card) on IP: 47130/47103
#   bash h2_pod.sh stop                        stop the worker
#   bash h2_pod.sh status                      worker READY file, GPU memory now, background jobs
#   bash h2_pod.sh profile CAP "W2 W4"         per-node profiles at that cap (own worker; stop `serve` first), merged
#                                              into $OUT/profiles-c<CAP>.json and put on the relay
#   bash h2_pod.sh links-serve IP              link-probe server on IP:47101
#   bash h2_pod.sh links-probe A B IP TARGET   probe TARGET (ip:47101) from this pod, labels A|B, into $OUT/links-$CARD.json
#   bash h2_pod.sh measure LABEL IP PEER       D-cal micro-benchmarks against the local worker and PEER's hand-off server
#   bash h2_pod.sh coord NAME GRID PROFILES LINKS REPS SEED   the testbed coordinator in the background (workers file
#                                              $W/workers.local.json, written from outside; never committed)
#   bash h2_pod.sh collect TAG                 pack the cell run folders (no raw/) and put them on the relay
#   bash h2_pod.sh get NAME DEST | put FILE NAME   relay helpers (name under h2/)
set -u
. /work/h2.env
OUT=$W/out; mkdir -p $OUT
D=$(date -u +%Y%m%d)
WS="$PY $DAPS_WS/daps/tools/worker_smoke.py"
log() { echo "$(date -u +%FT%TZ) [$CARD] $*" | tee -a $OUT/h2.log; }
rput() { curl -fsS --http1.1 --retry 5 -T "$1" "$RELAY/up/h2/$2" >/dev/null && log "put h2/$2"; }
rget() { curl -fsS --http1.1 --retry 5 -o "$2" "$RELAY/up/h2/$1"; }
bigput() {  # file name: 64 MB chunks (the relay proxy refuses large bodies)
  local d=/tmp/split.$$; rm -rf $d; mkdir -p $d; split -b 64m -d -a 4 "$1" $d/c.; : > $d/parts
  for c in $d/c.*; do local n="h2/$2.$(basename $c | cut -d. -f2)"
    curl -fsS --http1.1 --retry 8 --retry-all-errors -T $c "$RELAY/up/$n" >/dev/null || return 1
    echo "$(sha256sum $c | cut -c1-64) $n" >> $d/parts; done
  curl -fsS --http1.1 --retry 5 -T $d/parts "$RELAY/up/h2/$2.parts" >/dev/null; rm -rf $d; log "put h2/$2 (chunked)"; }
stop_worker() {
  if [ -f $W/serve.rid ]; then touch $DAPS_RUNS/$(cat $W/serve.rid)/STOP 2>/dev/null
    for i in $(seq 1 40); do pgrep -f "worker_smoke.py.*serve" >/dev/null || break; sleep 1; done
    pkill -f "worker_smoke.py.*serve" 2>/dev/null; sleep 2; pkill -f "ComfyUI/main.py" 2>/dev/null; rm -f $W/serve.rid; fi
}
cmd=${1:-}; shift || true
case "$cmd" in
  netinfo)
    echo "pod=${RUNPOD_POD_ID:-?} card=$CARD"; hostname -I; ip -o -4 addr show | awk '{print $2, $4}'
    getent hosts "${RUNPOD_POD_ID}.runpod.internal" 2>&1 || echo "no .runpod.internal name for this pod"
    nvidia-smi --query-gpu=name,memory.total,memory.used --format=csv,noheader ;;
  serve)
    cap=$1; ip=$2; stop_worker
    cn=$(echo $cap | tr -d .); rid=$D-h2ext-serve-c${cn}-$CARD-01; n=1
    while [ -d $DAPS_RUNS/$rid ]; do n=$((n+1)); rid=$D-h2ext-serve-c${cn}-$CARD-0$n; done
    echo $rid > $W/serve.rid
    nohup $WS --run-id $rid --cap-gb $cap --bind $ip --hours ${HOURS:-6} serve > $OUT/$rid.log 2>&1 < /dev/null &
    log "serve $rid cap=$cap bind=$ip started (pid $!)"; echo started $rid ;;
  stop) stop_worker; log "worker stopped"; echo stopped ;;
  status)
    [ -f $W/serve.rid ] && { rid=$(cat $W/serve.rid); echo "rid=$rid"; cat $DAPS_RUNS/$rid/READY 2>/dev/null || echo "not ready"; tail -3 $OUT/$rid.log; } || echo "no worker"
    nvidia-smi --query-gpu=memory.used,memory.total --format=csv,noheader
    pgrep -af "profile|testbed_run|linkprobe|dcal_probe" | grep -v pgrep | cut -c1-160 || true ;;
  profile)
    cap=$1; wfs=$2; stop_worker; cn=$(echo $cap | tr -d .)   # run names allow letters, digits and '-' only
    ( for w in $wfs; do lw=$(echo $w | tr A-Z a-z)
        rid=$D-h2ext-profwrap-$lw-c$cn-$CARD-01
        log "profile $w cap=$cap"
        $WS --run-id $rid --cap-gb $cap exec -- $PY -m daps.profile --worker '{WORKER}' --handoff '{HANDOFF}' \
            --workflow $w --device rtx4090 --cap $cap --name h2x-prof-$lw-c$cn-$CARD --cold 2 --warm 4 --power-ms 100 --wp wpD3 \
            > $OUT/$rid.log 2>&1; log "profile $w rc=$?"
      done
      dirs=$(ls -d $DAPS_RUNS/*-wpD3-h2x-prof-*-c$cn-$CARD-* 2>/dev/null | tr '\n' ' ')
      $PY $DAPS_WS/daps/tools/merge_profiles.py $dirs --model-sizes $DAPS_WS/daps/experiments/configs/wpD5/model_sizes.txt \
          --out $OUT/profiles-c$cap-$CARD.json > $OUT/merge-c$cap.log 2>&1; log "merge rc=$?"
      rput $OUT/profiles-c$cap-$CARD.json profiles-c$cap-$CARD.json
      echo done > $OUT/profile-c$cap.done ) > $OUT/profile-c$cap.log 2>&1 < /dev/null &
    echo "profile c$cap started: $wfs" ;;
  links-serve) nohup $PY $DAPS_WS/daps/tools/linkprobe.py serve --bind $1 --port 47101 > $OUT/links-serve.log 2>&1 < /dev/null &
    echo "linkprobe server started on $1:47101" ;;
  links-probe)
    ( $PY $DAPS_WS/daps/tools/linkprobe.py probe --a $1 --b $2 --target $4 --bind $3 --sizes-mb 1,50 --reps 10 \
        --out $OUT/links-$CARD.json > $OUT/links-probe-$2.log 2>&1; echo "rc=$?" >> $OUT/links-probe-$2.log ) < /dev/null > /dev/null 2>&1 &
    echo "probing $1|$2 -> $4" ;;
  measure)
    label=$1; ip=$2; peer=$3
    ( $PY $DAPS_WS/daps/tools/dcal_probe.py measure --worker http://$ip:47130 --own-handoff $ip:47103 --peer $peer \
        --label $label --n 20 --out $OUT/measure-$label.json > $OUT/measure-$label.log 2>&1; echo "rc=$?" >> $OUT/measure-$label.log
      rput $OUT/measure-$label.json measure-$label.json ) < /dev/null > /dev/null 2>&1 &
    echo "dcal measure $label started" ;;
  coord)
    name=$1; grid=$2; prof=$3; links=$4; reps=$5; seed=$6
    nohup $PY $DAPS_WS/daps/tools/testbed_run.py --grid $grid --workers $W/workers.local.json --profiles $prof \
        --verification $DAPS_WS/daps/docs/ops/2026-12-01-wpD3/verification_wpD3.json --links $links \
        --prompts $DAPS_WS/artifact/experiments/configs/prompts_dev.txt --reps $reps --wp wpD3 --shuffle-seed $seed \
        > $OUT/coord-$name.log 2>&1 < /dev/null &
    log "coordinator $name started (pid $!)"; echo started ;;
  collect)
    tag=$1; (cd $DAPS_RUNS && tar --exclude='raw' --exclude='*.safetensors' --exclude='*.png' -cf $OUT/h2-runs-$tag-$CARD.tar \
        $(ls -d *-wpD3-h2x-* *-h2ext-* 2>/dev/null) 2>/dev/null)
    bigput $OUT/h2-runs-$tag-$CARD.tar h2-runs-$tag-$CARD.tar; ls -la $OUT/h2-runs-$tag-$CARD.tar ;;
  get) rget "$1" "$2" && echo got "$1" ;;
  put) rput "$1" "$2" ;;
  *) sed -n 2,22p "$0"; exit 2 ;;
esac
