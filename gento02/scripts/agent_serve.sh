#!/usr/bin/env bash
set -euo pipefail
gento_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
export GENTO_BRIDGE_TOKEN_FILE="${GENTO_BRIDGE_TOKEN_FILE:-$gento_root/.runtime/bridge-token}"
export PYTHONPATH="$gento_root/../src${PYTHONPATH:+:$PYTHONPATH}"
export PYTHONDONTWRITEBYTECODE=1
exec "$gento_root/../.venv/bin/python" -B -m gpt_g1 agent-serve \
  --backend "${GENTO_BACKEND:-gento-readonly}" --data-dir "$gento_root/runs/agent" "$@"
