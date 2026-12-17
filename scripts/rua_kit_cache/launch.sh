#!/usr/bin/env bash
# Compatibility launcher with local camera stand materials. No network fallback
# for this directory. The simulated task, cameras, USD and scorer are unchanged.
set -euo pipefail
ulimit -c 0
: "${RUA_COMPAT_ROOT:?Need the isolated 6.0.1 installation}"
root=$(dirname "$(readlink -f "$0")")
export RUA_MATERIAL_MIRROR="$RUA_COMPAT_ROOT/materials"
export RUA_MATERIAL_PREFIX="https://omniverse-content-production.s3.us-west-2.amazonaws.com/Materials/2023_1/"
base="$RUA_COMPAT_ROOT/bin/python"
args=("$@")
for i in "${!args[@]}";do
    if [[ "${args[i]}" == --kit_args ]];then
        python3 -BS "$root/materials.py" --folder "$RUA_MATERIAL_MIRROR" >/dev/null
        args[i+1]+=" --ext-folder $root/exts --enable rua.materials"
        export HOME="$RUA_COMPAT_ROOT/offline-home"
        export XDG_CACHE_HOME="$HOME/.cache" XDG_CONFIG_HOME="$HOME/.config" XDG_DATA_HOME="$HOME/.local/share"
        mkdir -p "$XDG_CACHE_HOME" "$XDG_CONFIG_HOME" "$XDG_DATA_HOME"
    fi
done
exec "$base" "${args[@]}"
