#!/usr/bin/env bash
# Reconstruct one registered stage-6 group in the existing isolated X5 installation.
# No arguments, or an unknown label, cannot start the model or simulator.
set -euo pipefail
set -C
# Parse the entire procedure before launching a long run. Updating this file
# on disk must never change which command runs after the simulator exits.
stage6_run() {
cd "$(dirname "$(realpath "$0")")/.."
if [[ $# != 3 || ( $1 != register && $1 != check && $1 != resume && $1 != simulate ) ]]; then
    echo "Usage: bash scripts/run_rua_stage6.sh register|check|simulate|resume BATCH NEW_OUTPUT_ROOT" >&2
    exit 2
fi
mode=$1
label=$2
task=swap_blocks
seed=1
count=10
earlier=10
mod=guarded
resident=0
folder=
sampler=
adapter=AgentGuarded
case "$label" in
    guarded-known-27b) export RUA_SUITE=known ;;
    guarded-fresh-27b) export RUA_SUITE=fresh; seed=0; count=11; earlier=1 ;;
    guarded-interrupt-27b) export RUA_SUITE=interrupt; count=6; earlier=6 ;;
    live-interrupt-27b) mod=live; adapter=AgentLive; export RUA_SUITE=live; count=6; earlier=6 ;;
    live-gpu-27b) mod=live_gpu; folder=live; adapter=AgentLive; export RUA_SUITE=live; count=6; earlier=6; resident=1 ;;
    steady-pair-27b) mod=steady; adapter=AgentSteady; export RUA_SUITE=known; count=2; earlier=2; resident=1 ;;
    steady-fresh-27b) mod=steady; adapter=AgentSteady; export RUA_SUITE=fresh; seed=0; count=11; earlier=1; resident=1 ;;
    forms-pickup-dev-27b) mod=forms; adapter=AgentForms; export RUA_SUITE=forms; task=general_pickup; seed=2; count=2; earlier=2; resident=1 ;;
    forms-stack-dev-27b) mod=forms; adapter=AgentForms; export RUA_SUITE=forms; task=stack_blocks; seed=2; count=3; earlier=3; resident=1 ;;
    forms-pickup-new-27b) mod=forms; adapter=AgentForms; export RUA_SUITE=forms; task=general_pickup; count=4; earlier=0; resident=1 ;;
    forms-stack-new-27b) mod=forms; adapter=AgentForms; export RUA_SUITE=forms; task=stack_blocks_random; count=3; earlier=0; resident=1 ;;
    rapid-frames-27b) mod=rapid; adapter=AgentRapid; export RUA_SUITE=rapid; count=6; earlier=6; resident=1 ;;
    peers-stack-27b) mod=peers; adapter=AgentPeers; export RUA_SUITE=peers; task=stack_blocks; seed=2; count=6; earlier=3; resident=1 ;;
    peers-random-27b) mod=peers; adapter=AgentPeers; export RUA_SUITE=peers; task=stack_blocks_random; seed=2; count=3; earlier=0; resident=1 ;;
    sense-stack-27b) mod=sense; adapter=AgentSense; export RUA_SUITE=sense; task=stack_blocks; seed=2; count=8; earlier=6; resident=1 ;;
    sense-clutter-27b) mod=sense; adapter=AgentSense; export RUA_SUITE=sense; task=stack_blocks_random; seed=1; count=5; earlier=3; resident=1 ;;
    sense-patterns-27b) mod=sense; adapter=AgentSense; export RUA_SUITE=sense; task=stack_blocks_random; seed=2; count=5; earlier=3; resident=1 ;;
    sense-pickup-27b) mod=sense; adapter=AgentSense; export RUA_SUITE=sense; task=general_pickup; seed=1; count=6; earlier=4; resident=1 ;;
    sense-words-27b) mod=sense; adapter=AgentSense; export RUA_SUITE=fresh; task=swap_blocks; seed=0; count=11; earlier=11; resident=1 ;;
    margins-patterns-27b) mod=margins; adapter=AgentMargins; export RUA_SUITE=margins; task=stack_blocks_random; seed=2; count=7; earlier=5; resident=1 ;;
    margins-first-27b) mod=margins; adapter=AgentMargins; export RUA_SUITE=margins; task=stack_blocks_random; seed=0; count=4; earlier=0; resident=1 ;;
    margins-pickup-27b) mod=margins; adapter=AgentMargins; export RUA_SUITE=margins; task=general_pickup; seed=1; count=8; earlier=6; resident=1 ;;
    restored-clutter-27b) mod=restored; adapter=AgentPrecontact; export RUA_SUITE=restored; task=stack_blocks_random; seed=0; count=10; earlier=7; resident=1 ;;
    precontact-clutter-27b) mod=precontact; adapter=AgentPrecontact; export RUA_SUITE=precontact; task=stack_blocks_random; seed=0; count=7; earlier=4; resident=1 ;;
    clarified-held-27b) mod=clarified; adapter=AgentClarified; export RUA_SUITE=clarified; task=swap_blocks; seed=2; count=30; earlier=20; resident=1 ;;
    crossing-held-27b) mod=crossing; adapter=AgentCrossing; export RUA_SUITE=crossing; task=swap_blocks; seed=2; count=20; earlier=10; resident=1 ;;
    transit-held-27b) mod=transit; adapter=AgentTransit; export RUA_SUITE=transit; task=swap_blocks; seed=1; count=7; earlier=7; resident=1 ;;
    revised-held-27b) mod=revised; adapter=AgentRevised; export RUA_SUITE=revised; seed=1; count=14; earlier=10; resident=1 ;;
    midcourse-held-27b) mod=midcourse; adapter=AgentMidcourse; export RUA_SUITE=midcourse; seed=1; count=7; earlier=7; resident=1 ;;
    *) echo "Unknown stage-6 group" >&2; exit 2 ;;
esac

base="$PWD/.runtime/robodojo-sim"
policy="$PWD/.runtime/transfer/venv/bin/python"
export RUA_COMPAT_ROOT="$base/compat" RUA_EVAL_ROOT="$base/RoboDojo"
sim="$RUA_COMPAT_ROOT/offline-bin/python"
export TORCH_EXTENSIONS_DIR="$RUA_COMPAT_ROOT/torch_ext"
export EVAL_ENV_TYPE=sim EVAL_NUM="$count" ROBODOJO_MAX_BASH_RETRIES=1
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 NUMEXPR_MAX_THREADS=4
export GGML_CUDA_ENABLE_UNIFIED_MEMORY=0
LLAMA_ARG_OVERRIDE_TENSOR=$(python3 -BS scripts/rua_kit_cache/placement.py --pattern 18)
export LLAMA_ARG_OVERRIDE_TENSOR
if ((resident)); then unset LLAMA_ARG_OVERRIDE_TENSOR; fi
export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
unset ROBODOJO_RUN_ID RUA_WS_PACKAGES
[[ ${OMNI_KIT_ACCEPT_EULA:-} == YES ]] || {
    echo "The local Isaac Sim installation requires prior license acceptance." >&2
    exit 2
}
mkdir -p -- "$3"
out=$(realpath "$3")
if [[ $mode == resume ]]; then
    prior=$out
    case "$label" in
        rapid-frames-27b|sense-words-27b|margins-patterns-27b) out="$prior/restart" ;;
        sense-stack-27b|sense-clutter-27b|sense-patterns-27b|sense-pickup-27b) out="$prior/resumed-$label" ;;
        *) echo "No supported recovery for this group" >&2; exit 2 ;;
    esac
    mkdir -p "$out"
    for name in "$label-protocol.json" "$task-$seed-$count.json"; do
        if [[ -e $out/$name ]]; then cmp "$prior/$name" "$out/$name"; else cp "$prior/$name" "$out/"; fi
    done
fi
export RUA_RUN="$out/$label" RUA_SERVER="$out/$label-service/server.json"
if [[ -e $RUA_RUN || -e $out/$label-service || -e $out/$label.log ]]; then
    echo "An earlier run exists. Choose a fresh output root." >&2
    exit 2
fi
manifest="$out/$task-$seed-$count.json"
if [[ ! -e $manifest ]]; then
    python3 -BS scripts/prepare_rua_stage5.py --source "$base/eval-complete" \
        --dest "$base/assets" --manifest "$manifest" --task "$task" --seed "$seed" --count "$count"
fi
proto="$out/$label-protocol.json"
registration=(python3 -BS "scripts/rua_$mod/protocol.py" --bench "$RUA_EVAL_ROOT" \
    --assets "$manifest" --model 27b --task "$task" --seed "$seed" --earlier "$earlier" \
    --count "$count" --policy-python "$policy" --sim-python "$sim" --out "$proto" --compat6)
if [[ ! -e $proto ]]; then
    "${registration[@]}"
fi
"${registration[@]}" --verify
if [[ $mode == register ]]; then return 0; fi
PYTHONPATH=scripts python3 -BS - "$proto" <<'PY'
from pathlib import Path
import sys
from rua_dojo.protocol import digest, read
protocol = digest(read(Path(sys.argv[1]))["protocol"])
if protocol not in Path("docs/agent-rua/stage6/PLAN.md").read_text():
    raise SystemExit("Protocol does not match the registered stage-6 experiment")
PY
[[ $mode == simulate || $mode == resume ]] || exit 0

# The historical control used the original incomplete material subset.
# Never silently score restored rendering under an old protocol.
if [[ $task == stack_blocks_random && $mod != restored && -e "$base/assets/Assets/Material/Templates/OmniUber_Automotive.mdl" ]]; then
    echo "Use a separate historical environment or register a new material condition." >&2
    exit 2
fi
health() { curl --noproxy '*' -fs --max-time 3 http://127.0.0.1:18747/health | grep -q '"ok"'; }
if health; then echo "A model server is already running." >&2; exit 2; fi
.venv/bin/python -B scripts/rua_transfer/serve_models.py --model 27b \
    --out "$out/$label-service" > "$out/$label-service.log" 2>&1 &
server=$!
cleanup_stage6() {
    if [[ -n ${sampler:-} ]]; then
        kill -TERM "$sampler" 2>/dev/null || true
        wait "$sampler" || true
    fi
    if kill -0 "$server" 2>/dev/null; then
        kill -TERM "$server"
        wait "$server" || true
    fi
}
trap cleanup_stage6 EXIT
for _ in {1..160}; do
    if [[ -s $RUA_SERVER ]] && health; then break; fi
    kill -0 "$server"
    sleep 2
done
health
if ((resident)); then
    python3 -BS scripts/rua_resident/setting.py "$RUA_SERVER" "$out/$label-placement.json"
    nvidia-smi --query-gpu=memory.total,memory.used,memory.free,utilization.gpu --format=csv,noheader,nounits -l 1 >"$out/$label-smi.csv" &
    sampler=$!
else
    python3 -BS scripts/rua_kit_cache/placement.py --server "$RUA_SERVER" \
    --protocol "$proto" --record "$out/$label-placement.json"
fi
invoke=(bash "scripts/rua_${folder:-$mod}/$adapter/eval.sh")
if [[ $mode == resume ]]; then
    if [[ $label == rapid-frames-27b || $label == sense-words-27b || $label == margins-patterns-27b ]]; then
        invoke=(python3 -BS scripts/resume_rua_stage6.py "$prior" "$label")
    else
        invoke=(python3 -BS scripts/resume_rua_native6.py "$prior" "$label")
    fi
fi
"${invoke[@]}" RoboDojo "$task" 27b arx_x5 joint "$seed" \
    0 0 "$policy" "$sim" > "$out/$label.log" 2>&1
cp "$proto" "$RUA_RUN/protocol.json"
"${registration[@]}" --verify
if [[ -e scripts/verify_rua_stage6.py ]]; then
    "$policy" -B -u scripts/verify_rua_stage6.py --local "$out" --bench "$RUA_EVAL_ROOT" \
        --inspect "$label" --replay | tee "$out/$label-review.log"
fi
exit 0
}
stage6_run "$@"
