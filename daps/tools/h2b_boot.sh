#!/bin/bash
# H2b pod start script (runbook 8.4): the pass runs WITHOUT any command sent into a pod. Given to the pod in the env
# as BOOT_B64 and started by the pod's command `echo $BOOT_B64 | base64 -d > /boot.sh && exec bash /boot.sh`.
#
# Env set at creation: ROLE lead|worker, LABEL p1..p4, RELAY https://<lead>-8000.proxy.runpod.net/<token>,
# RELAY_TOKEN (lead only), RELAYPY_B64 (lead only: relay_local.py), CARD, CAP_GB, LIFETIME_MIN, H2B_RAM_GB,
# MODELS_SKIP, H2B_SHAPE.
#   lead:   serves the relay on 0.0.0.0:8000 (token path); waits for daps-ws.tgz and gpu_pass.sh, which the operator
#           PUTs through the proxy; then like a worker, and in addition runs tools/h2b_lead.py (pilot, go/no-go,
#           addendum, grid, confirmatory block) once all workers have reported their addresses.
#   worker: fetches the code from the relay, sets up through gpu_pass.sh (PASS=h2), starts one worker on its private
#           address (tools/h2b_pod.sh serve-one), reports h2b/addr-<LABEL>, reports its model loads every 20 s, and
#           on h2b/DONE packs its run folders, puts them on the relay and removes itself (gpu_pass.sh finish).
set -u
W=${H2B_W:-/work}; mkdir -p $W/out $W/relay
exec > >(tee -a $W/out/boot.log) 2>&1
log() { echo "$(date -u +%FT%TZ) [$LABEL] $*"; }
# relay: a separate relay pod (RELAY set for every pod, as the extension did) or, without RELAY, on the lead itself
RL=${RELAY:-}; HOSTRELAY=0; [ "$ROLE" = lead ] && [ -z "$RL" ] && { RL=http://127.0.0.1:8000/$RELAY_TOKEN; HOSTRELAY=1; }
rput() { curl -fsS --http1.1 --retry 8 --retry-all-errors -T "$1" "$RL/up/h2b/$2" >/dev/null; }
rhas() { curl -fsS --http1.1 -o /dev/null "$RL/up/$1" 2>/dev/null; }
log "boot role=$ROLE card=$CARD cap=$CAP_GB ram=${H2B_RAM_GB:-0} lifetime=${LIFETIME_MIN:-?}"

if [ "$HOSTRELAY" = 1 ]; then
  echo "$RELAYPY_B64" | base64 -d > $W/relay_local.py
  nohup python3 $W/relay_local.py --dir $W/relay --port 8000 --bind 0.0.0.0 --token "$RELAY_TOKEN" > $W/out/relay.log 2>&1 < /dev/null &
  sleep 2; log "relay up on :8000"
fi
# the code and the pass script (the operator PUTs them; workers may start before the proxy answers: retry)
t0=$(date +%s)
until rhas daps-ws.tgz && rhas gpu_pass.sh; do
  [ $(( $(date +%s) - t0 )) -gt 2400 ] && { log "no code after 40 min"; sleep infinity; }
  sleep 10
done
curl -fsS --http1.1 --retry 8 --retry-all-errors -o $W/gpu_pass.sh "$RL/up/gpu_pass.sh"
log "code available; starting gpu_pass.sh (PASS=h2)"
# with global networking, name resolution is not ready in the first seconds after a (re)start (extension incident)
for i in $(seq 1 60); do getent hosts astral.sh >/dev/null 2>&1 && getent hosts huggingface.co >/dev/null 2>&1 && break; sleep 5; done
log "dns: $(getent hosts astral.sh >/dev/null 2>&1 && echo ok || echo 'NOT ok after 5 min')"
H2B_T0=$(date +%s)
( export RELAY=$RL PASS=h2 ROLE=h2b PUTDIR=$LABEL; nohup bash $W/gpu_pass.sh > $W/out/gpu_pass.out 2>&1 < /dev/null & )
# heartbeat: the last lines of the pass and boot logs on the relay every 30 s (the only window into a pod)
( while true; do { date -u +%FT%TZ; tail -3 $W/out/gpu.log 2>/dev/null; tail -2 $W/out/boot.log; } > $W/out/hb-$LABEL
    rput $W/out/hb-$LABEL hb-$LABEL || true; sleep 30; done ) < /dev/null > /dev/null 2>&1 &
shiplogs() { for f in gpu.log setup_env.log gpu_pass.out boot.log models.txt; do [ -f $W/out/$f ] && rput $W/out/$f $LABEL-$f; done; }
until [ -f $W/h2.env ]; do
  grep -q "finishing" $W/out/gpu.log 2>/dev/null && { log "gpu_pass.sh failed: $(tail -2 $W/out/gpu.log)"; shiplogs; touch $W/out/FAILED; rput $W/out/FAILED FAILED-$LABEL; sleep infinity; }
  sleep 10
done
. $W/h2.env
log "environment ready"
# the global-network address <pod-id>.runpod.internal; the 172.x container bridge is local to each pod and repeats
# across pods (two workers reported 172.20.0.2). Fallback: a 10.x address.
IP=$(getent hosts "${RUNPOD_POD_ID:-x}.runpod.internal" 2>/dev/null | awk '{print $1}' | head -1)
[ -n "$IP" ] || IP=$(hostname -I | tr ' ' '\n' | grep -E '^10\.' | head -1)
log "addresses: $(hostname -I) -> using ${IP:-none}"
[ -n "$IP" ] || { log "no private address"; rput $W/out/boot.log boot-$LABEL.log; sleep infinity; }
P="bash $DAPS_WS/daps/tools/h2b_pod.sh"
RAMLIM=0; [ "${H2B_RAM_GB:-0}" != 0 ] && $P ramprobe | grep -q "RAM limit: AVAILABLE" && RAMLIM=$H2B_RAM_GB
$P ramprobe > $W/out/ramprobe-$LABEL.txt 2>&1; rput $W/out/ramprobe-$LABEL.txt ramprobe-$LABEL.txt
HOURS=6 $P serve-one $CAP_GB $RAMLIM ${H2B_SHAPE:-home100m40ms} $IP
rid=$(cat $W/w0.rid)
for i in $(seq 1 90); do [ -f $DAPS_RUNS/$rid/READY ] && break; sleep 10; done
[ -f $DAPS_RUNS/$rid/READY ] || { log "worker not ready"; rput $W/out/$rid.log worker-$LABEL.log; sleep infinity; }
echo "$IP $RAMLIM $rid" > $W/out/addr-$LABEL; rput $W/out/addr-$LABEL addr-$LABEL
log "worker $rid ready on $IP (RAM limit ${RAMLIM} GB)"

# reachability: TCP to every peer's proxy, hand-off and shaper ports (the extension pinged and probed every pair before
# any run; the first H2b attempt did not, and its lead could not reach the workers)
t1=$(date +%s); peers=""
for lb in ${H2B_LABELS:-p1 p2 p3 p4}; do
  [ "$lb" = "$LABEL" ] && continue
  until rhas h2b/addr-$lb; do [ $(( $(date +%s) - t1 )) -gt 1500 ] && break; sleep 10; done
  peers="$peers $lb:$(curl -fsS --http1.1 "$RL/up/h2b/addr-$lb" 2>/dev/null | awk '{print $1}')"
done
fails=""
for pp in $peers; do
  lb=${pp%%:*}; ip=${pp#*:}
  [ -n "$ip" ] || { fails="$fails $lb:no-address"; continue; }
  for port in 47130 47103 47110; do
    ok=0; for t in 1 2 3; do timeout 5 bash -c "exec 3<>/dev/tcp/$ip/$port" 2>/dev/null && { ok=1; break; }; sleep 3; done
    [ $ok = 1 ] || fails="$fails $lb:$ip:$port"
  done
done
echo "${fails:-ok}" | sed 's/^ //' > $W/out/reach-$LABEL; rput $W/out/reach-$LABEL reach-$LABEL
log "reachability: $(cat $W/out/reach-$LABEL)"

if [ "$ROLE" = lead ]; then
  if [ "$HOSTRELAY" = 1 ]; then RARG="--relay-dir $W/relay"; else RARG="--relay-url $RL"; fi
  H2B_T0=$H2B_T0 nohup $PY $DAPS_WS/daps/tools/h2b_lead.py $RARG --out $W/out > $W/out/lead.log 2>&1 < /dev/null &
fi
# report model loads every 20 s until the lead says DONE
WL=$DAPS_RUNS/$rid/logs/worker_W.log
until rhas h2b/DONE; do
  n1=$(grep -c 'Requested to load' $WL 2>/dev/null); n2=$(grep -c -E 'loaded completely|loaded partially' $WL 2>/dev/null)
  printf '%s %s %s\n' "$(date +%s)" "${n1:-0}" "${n2:-0}" > $W/out/loads-$LABEL
  rput $W/out/loads-$LABEL loads-$LABEL || true
  sleep 20
done
log "DONE seen: packing"
$P stop-all > /dev/null
(cd $DAPS_RUNS && tar --exclude='raw' --exclude='*.safetensors' --exclude='*.png' --exclude='images' \
    -czf $W/out/runs-$LABEL.tgz $(ls -d *-wpD7-* 2>/dev/null))
rput $W/out/runs-$LABEL.tgz runs-$LABEL.tgz; rput $W/out/boot.log boot-$LABEL.log
if [ "$HOSTRELAY" = 1 ]; then
  # keep the relay up until the operator has fetched everything (h2b/FETCHED) or 40 min have passed
  for i in $(seq 1 240); do rhas h2b/FETCHED && break; sleep 10; done
fi
log "finishing"
export RELAY=$RL PUTDIR=$LABEL; bash $W/gpu_pass.sh finish "DONE (h2b $LABEL)"
