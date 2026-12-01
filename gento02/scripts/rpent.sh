#!/usr/bin/env bash
set -euo pipefail
gento_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
export GENTO_BRIDGE_TOKEN_FILE="${GENTO_BRIDGE_TOKEN_FILE:-$gento_root/.runtime/bridge-token}"
export PYTHONDONTWRITEBYTECODE=1
cd "$gento_root/../integrations/RPent"
exec "$gento_root/../.venv-rpent/bin/python" -B -m rpent.cli.main --robot gento "$@"
