#!/usr/bin/env bash
set -euo pipefail
exec bash "$(dirname "$(realpath "$0")")/../../rua_turns/launch.sh" AgentTurnsRequests "$@"
