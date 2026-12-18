#!/usr/bin/env bash
# Local language/vision study only. The simulator and robot transports stay off.
set -euo pipefail
set -C
cd "$(dirname "$(realpath "$0")")/.."
if [[ $# -lt 2 || $# -gt 3 || ($1 != generate && $1 != resume) ]]; then
    echo "Usage: bash scripts/run_rua_timeline_probe.sh generate|resume NEW_SERVICE_ROOT [timeline|sighting|paired|location]" >&2
    exit 2
fi
mode=$1
study=${3:-timeline}
[[ $study == timeline || $study == sighting || $study == paired || $study == location ]] || exit 2
probe=scripts/probe_rua_$study.py
out=$(realpath -m "$2")
mkdir "$out"
policy="$PWD/.runtime/transfer/venv/bin/python"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 NUMEXPR_MAX_THREADS=4
export NO_PROXY=localhost,127.0.0.1 no_proxy=localhost,127.0.0.1
export GGML_CUDA_ENABLE_UNIFIED_MEMORY=0 RUA_SERVER="$out/service/server.json"
unset LLAMA_ARG_OVERRIDE_TENSOR
healthy() { curl --noproxy '*' -fs --max-time 3 http://127.0.0.1:18747/health | grep -q '"ok"'; }
if healthy; then echo "The local endpoint is already occupied" >&2; exit 2; fi
.venv/bin/python -B scripts/rua_transfer/serve_models.py --model 27b --out "$out/service" > "$out/service.log" 2>&1 &
server=$!
stop_timeline_service() {
    if kill -0 "$server" 2>/dev/null; then
        kill -TERM "$server"
        wait "$server" || true
    fi
}
trap stop_timeline_service EXIT
for _ in {1..160}; do
    if [[ -s $RUA_SERVER ]] && healthy; then break; fi
    kill -0 "$server"
    sleep 2
done
healthy
"$policy" -Bu "$probe" "--$mode" | tee "$out/probe.log"
"$policy" -Bu "$probe" > "$out/replay.log"
cmp "$out/probe.log" "$out/replay.log"
