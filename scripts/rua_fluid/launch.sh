#!/usr/bin/env bash
# Optional, process-local argument compatibility. All nonempty values are preserved
# or rejected. Chain to the same camera cache and the same private runtime.
set -euo pipefail
root=$(dirname "$(readlink -f "$0")")
args=("$@")
for i in "${!args[@]}"; do
    if [[ "${args[i]}" == --kit_args ]]; then
        args[i+1]+=" --ext-folder $root/exts --enable rua.pbd"
    fi
done
exec "$RUA_COMPAT_ROOT/offline-bin/python" "${args[@]}"
