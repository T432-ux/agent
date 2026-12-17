#!/usr/bin/env bash
set -euo pipefail
exec bash "$(dirname "$(realpath "$0")")/../launch.sh" AgentUncover "$@"
