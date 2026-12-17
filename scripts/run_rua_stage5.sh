#!/usr/bin/env bash
# Reconstruct one registered stage-5 group in the existing isolated X5 installation.
# No arguments, or an unknown label, cannot start the model or simulator.
set -euo pipefail
set -C
# Parse the entire procedure before launching a long run. Updating this file
# on disk must never change which command runs after the simulator exits.
stage5_run() {
cd "$(dirname "$(realpath "$0")")/.."
if [[ $# != 3 || ( $1 != check && $1 != simulate ) ]]; then
    echo "Usage: bash scripts/run_rua_stage5.sh check|simulate BATCH NEW_OUTPUT_ROOT" >&2
    exit 2
fi
mode=$1
label=$2
task=swap_blocks
seed=1
count=10
earlier=10
case "$label" in
    readback-swap-27b) mod=readback; adapter=AgentReadback; seed=0 ;;
    uncover-dev-27b) mod=uncover; adapter=AgentUncover; seed=0 ;;
    compose-dev-27b) mod=compose; adapter=AgentCompose; seed=0 ;;
    compose-new-27b) mod=compose; adapter=AgentCompose; earlier=0 ;;
    requests-27b) mod=requests; adapter=AgentRequests ;;
    anchor-known-27b) mod=anchor; adapter=AgentAnchor ;;
    turns-known-27b) mod=turns; adapter=AgentTurns ;;
    turns-new-27b) mod=turns; adapter=AgentTurns; seed=2 ;;
    turns-requests-27b) mod=turns_intervention; adapter=AgentTurnsRequests ;;
    button-veto-27b) mod=button_veto; adapter=AgentButtonVeto ;;
    upright-27b) mod=upright; adapter=AgentUpright; count=7; earlier=7 ;;
    reentry-27b) mod=reentry; adapter=AgentReentry; count=6; earlier=6 ;;
    recall-27b) mod=recall; adapter=AgentRecall; count=6; earlier=6 ;;
    turns-general-pickup-27b|turns-press-by-number-27b|turns-stack-blocks-27b)
        mod=turns
        adapter=AgentTurns
        task=${label#turns-}
        task=${task%-27b}
        task=${task//-/_}
        seed=2
        count=3 ;;
    *) echo "Unknown stage-5 group" >&2; exit 2 ;;
esac
if [[ $seed == 0 ]]; then
    count=1
    earlier=1
elif [[ $seed == 2 ]]; then
    earlier=0
fi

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
export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
unset ROBODOJO_RUN_ID RUA_WS_PACKAGES
[[ ${OMNI_KIT_ACCEPT_EULA:-} == YES ]] || {
    echo "The local Isaac Sim installation requires prior license acceptance." >&2
    exit 2
}
mkdir -p -- "$3"
out=$(realpath "$3")
export RUA_RUN="$out/$label" RUA_SERVER="$out/$label-service/server.json"
if [[ -e $RUA_RUN || -e $out/$label-service || -e $out/$label.log ]]; then
    echo "An earlier run exists. Choose a fresh output root." >&2
    exit 2
fi
manifest="$out/$task-$seed-$count.json"
if [[ $seed == 0 ]]; then
    manifest="$PWD/docs/agent-rua/dojo/range/assets.json"
elif [[ ! -e $manifest ]]; then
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
PYTHONPATH=scripts python3 -BS - "$proto" <<'PY'
from pathlib import Path
import sys
from rua_dojo.protocol import digest, read
protocol = digest(read(Path(sys.argv[1]))["protocol"])
if protocol not in Path("docs/agent-rua/stage5/PLAN.md").read_text():
    raise SystemExit("Protocol does not match the registered stage-5 experiment")
PY
[[ $mode == simulate ]] || exit 0

health() { curl --noproxy '*' -fs --max-time 3 http://127.0.0.1:18747/health | grep -q '"ok"'; }
if health; then echo "A model server is already running." >&2; exit 2; fi
.venv/bin/python -B scripts/rua_transfer/serve_models.py --model 27b \
    --out "$out/$label-service" > "$out/$label-service.log" 2>&1 &
server=$!
cleanup_stage5() {
    if kill -0 "$server" 2>/dev/null; then
        kill -TERM "$server"
        wait "$server" || true
    fi
}
trap cleanup_stage5 EXIT
for _ in {1..160}; do
    if [[ -s $RUA_SERVER ]] && health; then break; fi
    kill -0 "$server"
    sleep 2
done
health
python3 -BS scripts/rua_kit_cache/placement.py --server "$RUA_SERVER" \
    --protocol "$proto" --record "$out/$label-placement.json"
bash "scripts/rua_$mod/$adapter/eval.sh" RoboDojo "$task" 27b arx_x5 joint "$seed" \
    0 0 "$policy" "$sim" > "$out/$label.log" 2>&1
cp "$proto" "$RUA_RUN/protocol.json"
"${registration[@]}" --verify
verifier=$mod
if [[ $mod == reentry ]]; then verifier=pending; fi
"$policy" -B -u "scripts/verify_rua_$verifier.py" --local "$out" --bench "$RUA_EVAL_ROOT" \
    --inspect "$label" --replay | tee "$out/$label-review.log"
}
stage5_run "$@"
