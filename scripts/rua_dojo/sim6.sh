#!/usr/bin/env bash
# Local compatibility experiment only. Keep the pinned lab, evaluator and score
# functions. Use the standalone 6.0.1 Python experience for RTX rendering.
set -euo pipefail
ulimit -c 0
: "${RUA_EVAL_ROOT:?Missing checkout}"
: "${RUA_COMPAT_ROOT:?Missing local copy of the standalone runtime}"
: "${OMNI_KIT_ACCEPT_EULA:?License acceptance must be explicit}"
test "$OMNI_KIT_ACCEPT_EULA" = YES
app="$RUA_COMPAT_ROOT/isaac"
[[ "$(head -c 6 "$app/VERSION")" == 6.0.1- ]]
export OMNI_CRASHREPORTER_ENABLED=0 OMNI_CRASHREPORTER_SKIPOLDDUMPUPLOAD=1
export OMNI_CRASHREPORTER_URL="" OMNI_CRASHREPORTER_PRESERVEDUMP=0
export PYTHONDONTWRITEBYTECODE=1 PYTHONNOUSERSITE=1
lab="$RUA_EVAL_ROOT/third_party/IsaacLab"
adapter="$(dirname "$(readlink -f "$0")")"
libs="$adapter/compat6:$RUA_COMPAT_ROOT/runtime:$RUA_EVAL_ROOT/third_party/curobo"
libs="$libs:$RUA_COMPAT_ROOT/legacy/source/isaaclab"
for package in isaaclab_assets isaaclab_contrib isaaclab_tasks isaaclab_rl isaaclab_mimic; do
    libs="$libs:$lab/source/$package"
done
export PYTHONPATH="$libs:$RUA_EVAL_ROOT:$RUA_EVAL_ROOT/XPolicyLab"
args=("$@")
for i in "${!args[@]}"; do
    if [[ "${args[i]}" == --kit_args ]]; then
        args[i+1]+=" --/telemetry/enableAnonymousAppName=false --/telemetry/enableAnonymousData=false"
        args[i+1]+=" --/crashreporter/enabled=false --/crashreporter/skipOldDumpUpload=true --/app/uploadDumpsOnStartup=false"
    fi
done
for arg in "$@"; do
    if [[ "$arg" == src/eval_client/main.py ]]; then
        args+=(--experience "$app/apps/isaacsim.exp.base.python.kit")
        break
    fi
done
cd "$RUA_EVAL_ROOT"
exec "$app/python.sh" "${args[@]}"
