#!/bin/bash
# DAPS RunPod pass (runbook 6.2): one consumer GeForce card per pod, all work in one session.
# Runs as the pod's start command. Environment set at pod creation:
#   CARD      label, e.g. rtx4090            ROLE   ref (makes the W2/W4/W5 committed inputs) | follower
#   RELAY     https://<relay>-8000.proxy.runpod.net/<token>   (code, inputs, reference outputs, results)
#   CAP_GB    worker memory cap (the card's memory minus a margin)
#   LIFETIME_MIN  hard stop: after this many minutes the pod uploads what it has and removes itself (default 105)
# Steps: code from the relay; the ESJ locked environment (env/setup_env.sh main); models straight from
# Hugging Face / GitHub with sha256 checks; then
#   1. ROLE=ref: honest-variation inputs for W2 (30), W4 (8 prompts: 8192² outputs), W5 (20) on calibration
#      prompts; uploaded to the relay for the other devices;
#   2. replay of the committed W1 inputs (made on Spark-4) and, when present, of W2/W4/W5;
#   3. per-node profiles of W1..W5 with nvidia-smi power every 100 ms (2 cold + WARM=4 warm repetitions);
#   4. cross-generation comparison on the pod: W1 against Spark-4's outputs, W2/W4/W5 against the
#      RTX 4090's (tools/hv_pair.py), so only small JSON leaves the cloud;
#   5. results (run metadata, profiles, comparisons; no tensors) packed and PUT to the relay, then the pod
#      removes itself (runpodctl). Logs: /work/out/gpu.log, also PUT to the relay.
set -u
W=/work; OUT=$W/out; mkdir -p $OUT $W/runs $W/models
exec > >(tee -a $OUT/gpu.log) 2>&1
log() { echo "$(date -u +%FT%TZ) [$CARD] $*"; }
put() { putbig "$1" "${PUTDIR:-$CARD}/$2" && log "put $2"; }
get() {  # a file under up/, or a chunked one (<name>.parts lists its 64 MB chunks and their sha256)
  if curl -fsS --retry 5 -o /tmp/parts.$$ "$RELAY/up/$1.parts" 2>/dev/null; then
    : > "$2"
    while read -r sha part; do
      curl -fsS --http1.1 --retry 8 --retry-all-errors -o /tmp/chunk.$$ "$RELAY/up/$part" || return 1
      [ "$(sha256sum /tmp/chunk.$$ | cut -c1-64)" = "$sha" ] || { log "chunk $part sha256 mismatch"; return 1; }
      cat /tmp/chunk.$$ >> "$2"
    done < /tmp/parts.$$
    rm -f /tmp/chunk.$$ /tmp/parts.$$
  else
    curl -fsS --retry 5 -o "$2" "$RELAY/up/$1"
  fi
}
putbig() {  # local-file remote-name: the RunPod proxy refuses large request bodies (413), so 64 MB chunks
  local d=/tmp/split.$$; rm -rf $d; mkdir -p $d; split -b 64m -d -a 4 "$1" $d/c.
  : > $d/parts
  for c in $d/c.*; do
    local n="$2.$(basename $c | cut -d. -f2)"
    local ok=0; for t in 1 2 3 4 5 6 7 8 9 10; do curl -fsS --http1.1 -T $c "$RELAY/up/$n" >/dev/null && { ok=1; break; }; sleep 15; done
    [ $ok = 1 ] || return 1
    echo "$(sha256sum $c | cut -c1-64) $n" >> $d/parts
  done
  curl -fsS --http1.1 --retry 5 -T $d/parts "$RELAY/up/$2.parts" >/dev/null; rm -rf $d
}
finish() {
  log "finishing: $1"
  echo "$1" > $OUT/STATUS
  (cd $W/runs && tar --exclude='*/raw' --exclude='*.safetensors' --exclude='*.png' --exclude='*/images' -cf $OUT/runs-meta.tar .) || true
  cp -f $OUT/STATUS $OUT/STATUS.txt
  for f in runs-meta.tar gpu.log STATUS.txt nvidia-smi-q.txt pod.json; do [ -f $OUT/$f ] && put $OUT/$f $f; done
  for f in $OUT/*.pair.json; do [ -f "$f" ] && put "$f" "$(basename $f)"; done
  [ -n "${KEEP_POD_MIN:-}" ] && { log "keeping the pod ${KEEP_POD_MIN} min so its logs can be collected"; sleep $(( KEEP_POD_MIN * 60 )); }
  log "removing pod $RUNPOD_POD_ID"
  runpodctl remove pod "$RUNPOD_POD_ID" 2>&1 \
    || curl -fsS -X DELETE "https://rest.runpod.io/v1/pods/$RUNPOD_POD_ID" -H "Authorization: Bearer ${RUNPOD_API_KEY:-}" 2>&1 \
    || runpodctl stop pod "$RUNPOD_POD_ID" 2>&1
  sleep infinity
}
# `gpu_pass.sh finish [STATUS]`: only the finish step (an outside deadline guard; RUNPOD_* from the pod env)
[ "${1:-}" = finish ] && finish "${2:-TIMEOUT (guard)}"
log "start; host $(hostname)"
T_START=$(date +%s)
nvidia-smi -q > $OUT/nvidia-smi-q.txt 2>&1
cat > $OUT/pod.json <<EOF
{"provider": "runpod", "pod_id": "${RUNPOD_POD_ID:-}", "data_center": "${RUNPOD_DC_ID:-}", "card": "$CARD",
 "cloud_type": "${POD_CLOUD:-}", "hourly_rate_usd": ${POD_HOURLY_USD:-null}, "role": "$ROLE",
 "gpu_name": "$(nvidia-smi --query-gpu=name --format=csv,noheader | head -1)",
 "gpu_uuid": "$(nvidia-smi --query-gpu=uuid --format=csv,noheader | head -1)",
 "driver": "$(nvidia-smi --query-gpu=driver_version --format=csv,noheader | head -1)", "start_utc": "$(date -u +%FT%TZ)"}
EOF
command -v git >/dev/null && command -v curl >/dev/null || (apt-get update -qq && apt-get install -y -qq git curl >/dev/null)

# hard deadline, whatever happens: upload what exists, then remove the pod
( sleep $(( ${LIFETIME_MIN:-105} * 60 )); log "LIFETIME reached"; finish "TIMEOUT after ${LIFETIME_MIN:-105} min" ) &

# ---- code
get daps-ws.tgz /tmp/ws.tgz || finish "FAILED code"
mkdir -p $W/daps-ws && tar -xzf /tmp/ws.tgz -C $W/daps-ws || finish "FAILED code"
read -r DC TC < $W/daps-ws/DEPLOYED_COMMITS
log "code $DC"

# ---- environment (the study's locked stack: Python 3.12.13, torch 2.14.1+cu130, ComfyUI 8b25bbc)
export ESJ_HOME=$W/esj TRAJVER_COMFYUI=$W/esj/ComfyUI
bash $W/daps-ws/artifact/code/env/setup_env.sh main > $OUT/setup_env.log 2>&1 || finish "FAILED setup_env"
PY=$W/esj/venv-main/bin/python
$PY -c "import torch,sys; sys.exit(0 if torch.cuda.is_available() else 1)" || finish "FAILED cuda not usable"
log "env ok: $($PY -c 'import torch;print(torch.__version__, torch.cuda.get_device_name(0))')"

# ---- models (straight from the source, sha256 checked)
M=$W/models; ln -sfn $M /models
dl() {  # dir file url sha
  mkdir -p $M/$1; local f=$M/$1/$2
  [ -f $f ] || curl -fsSL --retry 8 -C - -o $f.part "$3" && mv -f $f.part $f 2>/dev/null
  [ "$(sha256sum $f | cut -c1-64)" = "$4" ] && echo ok || echo "MISMATCH $1/$2"
}
HF=https://huggingface.co
declare -a MODELS=(
 "checkpoints sd_xl_base_1.0.safetensors $HF/stabilityai/stable-diffusion-xl-base-1.0/resolve/main/sd_xl_base_1.0.safetensors 31e35c80fc4829d14f90153f4c74cd59c90b779f6afe05a74cd6120b893f7e5b"
 "checkpoints sd_xl_refiner_1.0.safetensors $HF/stabilityai/stable-diffusion-xl-refiner-1.0/resolve/main/sd_xl_refiner_1.0.safetensors 7440042bbdc8a24813002c09b6b69b64dc90fded4472613437b7f55f9b7d9c5f"
 "controlnet controlnet-canny-sdxl-1.0.fp16.safetensors $HF/diffusers/controlnet-canny-sdxl-1.0/resolve/main/diffusion_pytorch_model.fp16.safetensors b2e7d3921058a442cc80430d1ec8847f42599c705e2451c95e77cf4dcf8d6c25"
 "vae sdxl_vae.safetensors $HF/stabilityai/sdxl-vae/resolve/main/sdxl_vae.safetensors 63aeecb90ff7bc1c115395962d3e803571385b61938377bc7089b36e81e92e2e"
 "upscale_models RealESRGAN_x4plus.pth https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth 4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"
 "vae_approx taesdxl_decoder.pth https://github.com/madebyollin/taesd/raw/main/taesdxl_decoder.pth a3956b8a7a763f251c7357aad6375dacdb6d971121c73e97a3069fc33a94fe1e"
 "vae_approx taesdxl_encoder.pth https://github.com/madebyollin/taesd/raw/main/taesdxl_encoder.pth a5648de089aba6b641e505c0f132b2dc7ff70ab6070c31be5e624e807e711c5e"
 "text_encoders clip_l.safetensors $HF/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors 660c6f5b1abae9dc498ac2d21e1347d2abdb0cf6c0c0c8576cd796491d9a6cdd"
 "text_encoders t5xxl_fp16.safetensors $HF/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp16.safetensors 6e480b09fae049a72d2a8c5fbccb8d3e92febeb233bbe9dfe7256958a9167635"
 "vae ae.safetensors $HF/unsloth/FLUX.1-schnell/resolve/main/ae.safetensors afc8e28272cd15db3919bacdb6918ce9c1ed22e96cb12c4d5ed0fba823529e38"
 "diffusion_models flux1-schnell.safetensors $HF/unsloth/FLUX.1-schnell/resolve/main/flux1-schnell.safetensors 9403429e0052277ac2a87ad800adece5481eecefd9ed334e1f348723621d2a0a")
t0=$(date +%s)
rm -f $OUT/models.txt; DLP=()   # wait on the downloads only: a bare `wait` also waits for the deadline subshell
for m in "${MODELS[@]}"; do set -- $m; [ -n "${MODELS_SKIP:-}" ] && [[ $2 =~ $MODELS_SKIP ]] && { echo "$2 skipped" >> $OUT/models.txt; continue; }; ( r=$(dl $1 $2 $3 $4); echo "$2 $r" >> $OUT/models.txt ) & DLP+=($!); done; wait "${DLP[@]}"
log "models in $(( $(date +%s)-t0 ))s: $(grep -c ' ok' $OUT/models.txt)/${#MODELS[@]} ok"
grep -q MISMATCH $OUT/models.txt && finish "FAILED model sha256"

# ---- worker runs
export DAPS_WS=$W/daps-ws DAPS_RUNS=$W/runs PYTHONPATH=$W/daps-ws/daps:$W/daps-ws/artifact/code \
       PYTHONDONTWRITEBYTECODE=1 DAPS_GIT_COMMIT=$DC DAPS_TRAJVER_COMMIT=$TC
WS="$PY $W/daps-ws/daps/tools/worker_smoke.py"
CAL=$W/daps-ws/artifact/experiments/configs/prompts_cal.txt
D=$(date -u +%Y%m%d)
run() { local rid=$1; shift; log "run $rid"; $WS --run-id $rid --cap-gb $CAP_GB "$@" > $OUT/$rid.log 2>&1; log "end $rid rc=$?"; }
hvrun() {  # workflow inputs-run-id
  run $D-wpD2-hvwrap-run-$1-$CARD-01 exec -- $PY -m daps.hv run --worker '{WORKER}' --handoff '{HANDOFF}' \
      --inputs-run $2 --device $CARD --name hv-$1-$CARD
}
newest() { ls -d $W/runs/*-wpD2-$1-* 2>/dev/null | grep -v -e hvwrap -e kswrap | tail -1; }

make_inputs() {  # reference device: committed inputs for W2, W4 (10 prompts: 8192² outputs), W5
  for w in W2 W4 W5; do
    lw=$(echo $w | tr A-Z a-z); n=${N_W2:-30}; [ $w = W4 ] && n=${N_W4:-8}; [ $w = W5 ] && n=${N_W5:-20}
    run $D-wpD2-hvwrap-inputs-$lw-$CARD-01 exec -- $PY -m daps.hv inputs --worker '{WORKER}' --handoff '{HANDOFF}' \
        --workflow $w --prompts $CAL --limit $n --name hv-inputs-$lw-$CARD --device $CARD
    d=$(newest hv-inputs-$lw-$CARD)
    if [ -n "$d" ] && [ -f $d/summary.json ]; then
      (cd $W/runs && tar -cf $OUT/hv-inputs-$lw.tar $(basename $d)) && putbig $OUT/hv-inputs-$lw.tar hv-inputs-$lw.tar \
        && echo "$(basename $d)" > $OUT/hv-inputs-$lw.id && curl -fsS -T $OUT/hv-inputs-$lw.id "$RELAY/up/hv-inputs-$lw.id" >/dev/null && log "inputs $lw uploaded"
      rm -f $OUT/hv-inputs-$lw.tar
    else log "inputs $lw FAILED"; echo FAILED > $OUT/hv-inputs-$lw.id; curl -fsS -T $OUT/hv-inputs-$lw.id "$RELAY/up/hv-inputs-$lw.id" >/dev/null; fi
  done
}
replay_new() {  # W2/W4/W5 replays (a follower waits for the reference inputs, at most $1 min)
  for lw in w2 w4 w5; do
    for i in $(seq 1 $1); do get hv-inputs-$lw.id /tmp/$lw.id 2>/dev/null && break; sleep 60; done
    [ -s /tmp/$lw.id ] || { log "no inputs for $lw"; continue; }
    id=$(cat /tmp/$lw.id); [ "$id" = FAILED ] && { log "reference inputs for $lw failed; skipped"; continue; }
    [ -d $W/runs/$id ] || { get hv-inputs-$lw.tar /tmp/in-$lw.tar && tar -xf /tmp/in-$lw.tar -C $W/runs && rm -f /tmp/in-$lw.tar; }
    hvrun $lw $id
  done
}
upload_refs() {  # reference device: its W2/W4/W5 outputs, for the followers' comparisons
  for lw in w2 w4 w5; do
    d=$(newest hv-$lw-$CARD); [ -n "$d" ] && [ -f $d/summary.json ] || { echo FAILED > $OUT/hv-ref-$lw.id; curl -fsS -T $OUT/hv-ref-$lw.id "$RELAY/up/hv-ref-$lw.id" >/dev/null; continue; }
    (cd $W/runs && tar -cf $OUT/hv-ref-$lw.tar $(basename $d)) && putbig $OUT/hv-ref-$lw.tar hv-ref-$lw.tar \
      && echo "$(basename $d)" > $OUT/hv-ref-$lw.id && curl -fsS -T $OUT/hv-ref-$lw.id "$RELAY/up/hv-ref-$lw.id" >/dev/null && log "reference $lw uploaded"
    rm -f $OUT/hv-ref-$lw.tar
  done
}
replay_w1() { get hv-inputs-w1.tar /tmp/in-w1.tar && tar -xf /tmp/in-w1.tar -C $W/runs && hvrun w1 20261130-wpD2-hv-inputs-w1-spark4-01; }
profiles() {  # 2 cold + 8 warm per unit, power every 100 ms
  for w in W1 W2 W3 W4 W5; do
    lw=$(echo $w | tr A-Z a-z)
    run $D-wpD2-profwrap-$lw-$CARD-01 exec -- $PY -m daps.profile --worker '{WORKER}' --handoff '{HANDOFF}' \
        --workflow $w --device $CARD --cap $CAP_GB --name prof-$lw-$CARD --cold 2 --warm ${WARM:-4} --power-ms 100
  done
}
pair() {  # label refdir otherdir out
  $PY $W/daps-ws/daps/tools/hv_pair.py "$2" "$3" --label-a "$1" --label-b $CARD > $OUT/$4.pair.json 2> $OUT/$4.pair.err && log "pair $4 ok"
}
compare_w1() {
  mkdir -p $W/ref
  for i in $(seq 1 30); do get hv-ref-w1-spark4.tar /tmp/ref-w1.tar && break; sleep 60; done
  [ -s /tmp/ref-w1.tar ] && tar -xf /tmp/ref-w1.tar -C $W/ref && rm -f /tmp/ref-w1.tar \
    && pair spark4 $W/ref/20261130-wpD2-hv-w1-spark4-01 "$(newest hv-w1-$CARD)" w1-spark4-vs-$CARD
}
compare_new() {
  mkdir -p $W/ref
  for lw in w2 w4 w5; do
    for i in $(seq 1 60); do get hv-ref-$lw.id /tmp/ref-$lw.id 2>/dev/null && break; sleep 60; done
    [ -s /tmp/ref-$lw.id ] || continue
    [ "$(cat /tmp/ref-$lw.id)" = FAILED ] && continue
    get hv-ref-$lw.tar /tmp/ref-$lw.tar && tar -xf /tmp/ref-$lw.tar -C $W/ref && rm -f /tmp/ref-$lw.tar \
      && pair rtx4090 $W/ref/$(cat /tmp/ref-$lw.id) "$(newest hv-$lw-$CARD)" $lw-rtx4090-vs-$CARD
    rm -rf $W/ref/$(cat /tmp/ref-$lw.id)
  done
}
# ---- pass 2 (PASS=2, 2026-12-01): W3 inputs on the RTX 4090; W3/W4/W5 against the RTX 4090 and W2/W4 against the
# GB10 (Spark-4's committed inputs and outputs, staged on the relay as hv-sparkin-*/hv-sparkref-*); after each pair
# the tensors of that replay are deleted, so the 8192² W4 outputs never pile up (pass 1 filled an 80 GB disk).
one_inputs() {  # W n: committed inputs on this (reference) card, uploaded as hv-inputs-<w>
  local w=$1 lw; lw=$(echo $1 | tr A-Z a-z)
  run $D-wpD2-hvwrap-inputs-$lw-$CARD-01 exec -- $PY -m daps.hv inputs --worker '{WORKER}' --handoff '{HANDOFF}' \
      --workflow $w --prompts $CAL --limit $2 --name hv-inputs-$lw-$CARD --device $CARD
  local d; d=$(newest hv-inputs-$lw-$CARD)
  if [ -n "$d" ] && [ -f $d/summary.json ]; then
    (cd $W/runs && tar -cf $OUT/x.tar $(basename $d)) && putbig $OUT/x.tar hv-inputs-$lw.tar \
      && basename $d > $OUT/x.id && curl -fsS -T $OUT/x.id "$RELAY/up/hv-inputs-$lw.id" >/dev/null && log "inputs $lw uploaded"
  else log "inputs $lw FAILED"; echo FAILED > $OUT/x.id; curl -fsS -T $OUT/x.id "$RELAY/up/hv-inputs-$lw.id" >/dev/null; fi
  rm -f $OUT/x.tar
}
one_ref() {  # lw: replay this card's own inputs and upload the outputs as hv-ref-<lw>
  local id; id=$(basename "$(newest hv-inputs-$1-$CARD)"); hvrun $1 $id
  local d; d=$(newest hv-$1-$CARD)
  if [ -n "$d" ] && [ -f $d/summary.json ]; then
    (cd $W/runs && tar -cf $OUT/x.tar $(basename $d)) && putbig $OUT/x.tar hv-ref-$1.tar \
      && basename $d > $OUT/x.id && curl -fsS -T $OUT/x.id "$RELAY/up/hv-ref-$1.id" >/dev/null && log "reference $1 uploaded"
  else echo FAILED > $OUT/x.id; curl -fsS -T $OUT/x.id "$RELAY/up/hv-ref-$1.id" >/dev/null; fi
  rm -f $OUT/x.tar
}
xpair() {  # lw src(rtx|spark) wait-min: replay the source's inputs here, compare with the source's outputs, clean up
  local lw=$1 inkey refkey label tag
  if [ $2 = spark ]; then inkey=hv-sparkin-$lw; refkey=hv-sparkref-$lw; label=spark4; tag=${lw}g
  else inkey=hv-inputs-$lw; refkey=hv-ref-$lw; label=rtx4090; tag=$lw; fi
  rm -f /tmp/in.id /tmp/ref.id
  for i in $(seq 1 $3); do get $refkey.id /tmp/ref.id 2>/dev/null && get $inkey.id /tmp/in.id 2>/dev/null && break; sleep 60; done
  [ -s /tmp/in.id ] && [ -s /tmp/ref.id ] || { log "no $2 inputs/reference for $lw"; return; }
  local id ref; id=$(cat /tmp/in.id); ref=$(cat /tmp/ref.id)
  [ "$id" = FAILED ] || [ "$ref" = FAILED ] && { log "$2 $lw reference failed; skipped"; return; }
  [ -d $W/runs/$id ] || { get $inkey.tar /tmp/in.tar && tar -xf /tmp/in.tar -C $W/runs; rm -f /tmp/in.tar; }
  hvrun $tag $id
  mkdir -p $W/ref; get $refkey.tar /tmp/ref.tar && tar -xf /tmp/ref.tar -C $W/ref; rm -f /tmp/ref.tar
  pair $label $W/ref/$ref "$(newest hv-$tag-$CARD)" $lw-$label-vs-$CARD
  rm -rf "$W/ref/$ref" "$W/runs/$D-wpD2-hvwrap-run-$tag-$CARD-01/raw"
  find "$(newest hv-$tag-$CARD)" \( -name '*.safetensors' -o -name '*.png' \) -delete 2>/dev/null
  log "disk after $lw/$2: $(df -h / | tail -1 | awk '{print $4}') free"
}
# ---- pass 3 (PASS=3, gap E4, exploratory, after the freeze): the plain KSampler units only (W2 refiner stage, W4
# high-resolution pass, W5 FLUX sampler), DEV split (never test/confirm). ROLE=ref (RTX 4090) makes the committed
# inputs and its own outputs (relay keys hv-ksin-<w>, hv-ksref-<w>); followers replay them and compare on the pod
# (ks-<w>-rtx4090-vs-<card>.pair.json). Spark-4 replays the same inputs later (runbook snippet in
# docs/ops/2026-12-01-gaps/runpod_e4_e5_plan.md). Tensors are small (latents and conditioning).
DEVP=$W/daps-ws/artifact/experiments/configs/prompts_dev.txt
ks_inputs() {  # W n
  local w=$1 lw; lw=$(echo $1 | tr A-Z a-z)
  run $D-wpD2-kswrap-inputs-$lw-$CARD-01 exec -- $PY -m daps.hv inputs --worker '{WORKER}' --handoff '{HANDOFF}' \
      --workflow $w --prompts $DEVP --limit $2 --samplers plain --name ks-inputs-$lw-$CARD --device $CARD
  local d; d=$(newest ks-inputs-$lw-$CARD)
  if [ -n "$d" ] && [ -f $d/summary.json ]; then
    local id; id=$(basename $d)
    run $D-wpD2-kswrap-run-$lw-$CARD-01 exec -- $PY -m daps.hv run --worker '{WORKER}' --handoff '{HANDOFF}' \
        --inputs-run $id --device $CARD --name ks-$lw-$CARD
    local o; o=$(newest ks-$lw-$CARD)
    (cd $W/runs && tar -cf $OUT/x.tar $id) && putbig $OUT/x.tar hv-ksin-$lw.tar \
      && echo $id > $OUT/x.id && curl -fsS -T $OUT/x.id "$RELAY/up/hv-ksin-$lw.id" >/dev/null
    if [ -n "$o" ] && [ -f $o/summary.json ]; then
      (cd $W/runs && tar -cf $OUT/x.tar $(basename $o)) && putbig $OUT/x.tar hv-ksref-$lw.tar \
        && basename $o > $OUT/x.id && curl -fsS -T $OUT/x.id "$RELAY/up/hv-ksref-$lw.id" >/dev/null && log "ks $lw uploaded"
    else echo FAILED > $OUT/x.id; curl -fsS -T $OUT/x.id "$RELAY/up/hv-ksref-$lw.id" >/dev/null; fi
  else log "ks inputs $lw FAILED"; echo FAILED > $OUT/x.id
    for k in hv-ksin-$lw hv-ksref-$lw; do curl -fsS -T $OUT/x.id "$RELAY/up/$k.id" >/dev/null; done; fi
  rm -f $OUT/x.tar
}
ks_pair() {  # lw wait-min: replay the reference card's (REF_CARD, default rtx4090) committed inputs here and compare
  local lw=$1; rm -f /tmp/in.id /tmp/ref.id
  for i in $(seq 1 $2); do get hv-ksref-$lw.id /tmp/ref.id 2>/dev/null && get hv-ksin-$lw.id /tmp/in.id 2>/dev/null && break; sleep 60; done
  [ -s /tmp/in.id ] && [ -s /tmp/ref.id ] || { log "no ks inputs/reference for $lw"; return; }
  local id ref; id=$(cat /tmp/in.id); ref=$(cat /tmp/ref.id)
  [ "$id" = FAILED ] || [ "$ref" = FAILED ] && { log "ks $lw reference failed; skipped"; return; }
  [ -d $W/runs/$id ] || { get hv-ksin-$lw.tar /tmp/in.tar && tar -xf /tmp/in.tar -C $W/runs; rm -f /tmp/in.tar; }
  run $D-wpD2-kswrap-run-$lw-$CARD-01 exec -- $PY -m daps.hv run --worker '{WORKER}' --handoff '{HANDOFF}' \
      --inputs-run $id --device $CARD --name ks-$lw-$CARD
  mkdir -p $W/ref; get hv-ksref-$lw.tar /tmp/ref.tar && tar -xf /tmp/ref.tar -C $W/ref; rm -f /tmp/ref.tar
  pair ${REF_CARD:-rtx4090} $W/ref/$ref "$(newest ks-$lw-$CARD)" ks-$lw-${REF_CARD:-rtx4090}-vs-$CARD
}
if [ "${PASS:-1}" = 3 ] || [ "${PASS:-1}" = 3w ]; then
  if [ "$ROLE" = ref ]; then
    ks_inputs W2 ${N_W2:-20}; ks_inputs W4 ${N_W4:-10}; ks_inputs W5 ${N_W5:-20}
  else
    ks_pair w2 ${WAIT_MIN:-75}; ks_pair w4 30; ks_pair w5 30
  fi
  for f in $OUT/*.pair.json; do [ -f "$f" ] && put "$f" "$(basename $f)"; done
  [ "$PASS" = 3w ] || finish "DONE (pass 3, E4 plain KSampler)"
  rm -rf $W/ref $W/runs/*/outputs 2>/dev/null; log "E4 done; serving as a testbed worker (E5)"
fi
# ---- worker mode (PASS=worker, or PASS=3w after pass 3; gap E5, exploratory): this pod serves as a DAPS testbed
# worker next to the Sparks. The coordinator (testbed_run.py on a Spark) connects out to the pod; the pod never
# connects to the Sparks (its hand-offs to them are relayed by the coordinator).
#   WORKER_TOKEN  random per run (>= 32 hex), set at pod creation; written to a mode-600 file, then unset
#   E5_TRANSPORT  https (default, recommended): pod ports exposed as HTTP (47130/http allowlist proxy, 47103/http
#                 hand-off server), reached as https://<pod>-<port>.proxy.runpod.net/t/<token>; TLS ends at RunPod,
#                 hand-offs go in chunks below the proxy's per-request limits, and the link probe uses the hand-off
#                 server's /probe paths (behind the token). No other port is open.
#                 tcp (fallback only if the proxy fails): 47130/tcp, 47103/tcp, plain HTTP; the link probe uses the same
#                 token-gated /probe paths (linkprobe.py probe-http --target http://<ip>:<port>). Every port needs the token.
# Operator decision 2026-12-01 ("Yes, HTTPS + token"): a departure from runbook §0 rule 4, rented pods only, ~3 h, dev split.
# Every request must carry /t/<token>. Serves until the lifetime guard fires (finish: upload logs, remove the pod).
if [ "${PASS:-1}" = worker ] || [ "${PASS:-1}" = 3w ]; then
  [ ${#WORKER_TOKEN} -ge 32 ] || finish "FAILED no WORKER_TOKEN"
  umask 077; mkdir -p $W/secret; printf %s "$WORKER_TOKEN" > $W/secret/token; chmod 600 $W/secret/token; unset WORKER_TOKEN
  umask 022
  IP=$(hostname -I | tr ' ' '\n' | grep -E '^(10|172|192\.168)\.' | head -1)
  [ -n "$IP" ] || finish "FAILED no private container address"
  echo "ready ${E5_TRANSPORT:-https} $(date -u +%FT%TZ)" > $OUT/READY.txt; put $OUT/READY.txt READY.txt
  log "serving (${E5_TRANSPORT:-https}) on the container address, ports 47130/47103 (token)"
  H=$(python3 -c "print(max(0.2, (${LIFETIME_MIN:-105} - ${SERVE_MARGIN_MIN:-8} - ($(date +%s) - $T_START) / 60) / 60))")
  $WS --run-id $D-wpD3-e5serve-$CARD-01 --cap-gb $CAP_GB --bind $IP --hours $H \
      --token-file $W/secret/token serve > $OUT/e5serve.log 2>&1
  log "worker ended rc=$?"
  finish "DONE (worker)"
fi
# ---- H2 extension (PASS=h2, 2026-12-02, exploratory, after the freeze, DEV split): the pod sets up the environment and
# the models, writes /work/h2.env and then WAITS: everything else (worker with an emulated memory cap, profiles, link
# probes, the coordinator, uploads) is driven from outside with `exec-pod ... bash tools/h2_pod.sh <command>`.
# Pods are created with global networking in one data center; no port is published (nothing is reachable from the
# internet): workers, the coordinator and the probes use the pods' private addresses only. The lifetime guard above
# uploads logs and removes the pod at LIFETIME_MIN whatever happens.
if [ "${PASS:-1}" = h2 ]; then
  umask 077
  cat > $W/h2.env <<EOF
export W=$W PY=$PY CARD=$CARD RELAY=$RELAY DAPS_WS=$DAPS_WS DAPS_RUNS=$DAPS_RUNS PYTHONPATH=$PYTHONPATH
export PYTHONDONTWRITEBYTECODE=1 DAPS_GIT_COMMIT=$DC DAPS_TRAJVER_COMMIT=$TC ESJ_HOME=$ESJ_HOME TRAJVER_COMFYUI=$TRAJVER_COMFYUI
export RUNPOD_POD_ID=${RUNPOD_POD_ID:-} DAPS_INTERNAL_CIDRS=${DAPS_INTERNAL_CIDRS:-100.64.0.0/10}
export DAPS_DCAL_PARAMS=$W/dcal_params.json
EOF
  chmod 600 $W/h2.env; umask 022
  echo "ready h2 $(date -u +%FT%TZ)" > $OUT/READY.txt; put $OUT/READY.txt READY.txt
  log "h2: environment ready in $(( $(date +%s)-T_START ))s; waiting for commands (exec-pod: bash $DAPS_WS/daps/tools/h2_pod.sh <command>)"
  while true; do sleep 30; done
fi
if [ "${PASS:-1}" = 2 ]; then
  if [ "$ROLE" = ref ]; then
    one_inputs W3 ${N_W3:-20}; one_ref w3; xpair w2 spark 90; xpair w4 spark 120
  else
    xpair w4 rtx 5; xpair w5 rtx 5; xpair w2 spark 90; xpair w4 spark 120; xpair w3 rtx 90
  fi
  finish "DONE (pass 2)"
fi
if [ "$ROLE" = ref ]; then
  make_inputs; replay_new 1; upload_refs; replay_w1; compare_w1; profiles
else
  replay_w1; compare_w1; profiles; replay_new 90; compare_new
fi
finish "DONE"
