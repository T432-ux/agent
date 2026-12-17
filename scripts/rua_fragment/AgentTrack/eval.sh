#!/usr/bin/env bash
# Both clients are local. This adapter has no hardware transport.
set -euo pipefail
# All diagnostics for this local evaluation stay on the workstation.
ulimit -c 0
export OMNI_CRASHREPORTER_ENABLED=0 OMNI_CRASHREPORTER_SKIPOLDDUMPUPLOAD=1
export OMNI_CRASHREPORTER_URL="" OMNI_CRASHREPORTER_PRESERVEDUMP=0
if [[ $# -ne 10 || $1 != RoboDojo || $4 != arx_x5 || $5 != joint || $7 != 0 || $8 != 0 ]]; then
    echo "Expected RoboDojo TASK PROFILE arx_x5 joint SEED 0 0 POLICY_PYTHON SIM_PYTHON" >&2
    exit 2
fi
task=$2
profile=$3
seed=$6
policy_python=$9
sim_python=${10}
: "${RUA_EVAL_ROOT:?Provide the benchmark checkout}"
: "${RUA_RUN:?Provide a new result directory}"
project=$(cd "$(dirname "$(realpath "$0")")/../../.." && pwd)
bench=$(cd "$RUA_EVAL_ROOT" && pwd)
packages=${RUA_WS_PACKAGES:-$(dirname "$bench")/client}
kind=${EVAL_ENV_TYPE:-sim}
export RUA_DIALOGUE=${RUA_DIALOGUE:-correct} RUA_REACTION=${RUA_REACTION:-overlap} RUA_DISPLAY=${RUA_DISPLAY:-tiles}
[[ "$RUA_DIALOGUE" =~ ^(correct|interrupt)$ && "$RUA_REACTION" =~ ^(overlap)$ && "$RUA_DISPLAY" =~ ^(tiles|names|current)$ ]]
if [[ "$kind" == debug ]]; then
    [[ "$profile" == probe ]]
elif [[ "$kind" == sim ]]; then
    [[ "$profile" =~ ^(4b|27b|fast)$ && "$seed" =~ ^[0-2]$ ]]
    [[ -f "${RUA_SERVER:?Provide the local server provenance}" ]]
    [[ "${OMNI_KIT_ACCEPT_EULA:-}" == YES && -x "$sim_python" ]]
else
    echo "Only local debug and simulator evaluation are available" >&2
    exit 2
fi
mkdir "$RUA_RUN"
out=$(realpath "$RUA_RUN")
base="$bench:$bench/XPolicyLab"
client="$packages:$base:$project/scripts:$project/scripts/rua_stream:$project/scripts/rua_transfer:$project/src"
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
cd "$bench"
env -u RUA_DIALOGUE PYTHONPATH="$client" "$policy_python" -u -m XPolicyLab.policy.AgentTrack.loopback \
    --profile "$profile" --root "$out" > "$out/policy.log" 2>&1 &
pid=$!
cleanup_policy() {
    if kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid"
        wait "$pid" || true
    fi
}
trap cleanup_policy EXIT
for _ in {1..1200}; do
    if [[ -f "$out/bound.json" ]]; then break; fi
    if ! kill -0 "$pid" 2>/dev/null; then tail -32 "$out/policy.log"; exit 1; fi
    sleep 0.1
done
port=$("$policy_python" -BS -c 'import json,sys,urllib.parse; print(urllib.parse.urlsplit(json.load(open(sys.argv[1]))["url"]).port)' "$out/bound.json")
flags=(--task_name "$task" --env_cfg_type arx_x5 --policy_name AgentTrack --protocol ws --host 127.0.0.1 --port "$port")
if [[ "$kind" == debug ]]; then
    PYTHONPATH="$client" "$policy_python" -u XPolicyLab/utils/debug_env_client.py \
        --bench_name RoboDojo --action_type joint --eval_episode_num 2 "${flags[@]}"
else
    export PYTHONPATH="$base" PATH="$(dirname "$sim_python"):$PATH"
    export ROBODOJO_RUN_ID="${ROBODOJO_RUN_ID:-rua_$(date +%Y%m%d_%H%M%S)_$$}"
    printf '%s\n' "$ROBODOJO_RUN_ID" > "$out/run_id"
    bash scripts/eval_policy.sh --root_dir "$bench" "${flags[@]}" --seed "$seed" \
        --device_id 0 --additional_info "$profile" --eval_batch false
fi

# Wait for cancelled calls outside the episode so the late answer is auditable.
# This can never change the last action. The client has returned already.
shopt -s nullglob
for sent in "$out"/???/submitted.json; do
    answer="$(dirname "$sent")/reply.json"
    for _ in {1..600}; do
        if test -f "$answer"; then break; fi
        if ! kill -0 "$pid" 2>/dev/null; then exit 1; fi
        sleep 0.1
    done
    test -s "$answer"
done
