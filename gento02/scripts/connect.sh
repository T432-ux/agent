#!/usr/bin/env bash
# Project-owned SSH tunnel; no passwords or private keys are stored here.
set -euo pipefail
gento_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
mkdir -p "$gento_root/.runtime"
chmod 700 "$gento_root/.runtime"
gento_socket="$gento_root/.runtime/ssh-control"
gento_ssh=(ssh -S "$gento_socket" -o StrictHostKeyChecking=yes
  -o "UserKnownHostsFile=$gento_root/config/ssh_known_hosts" -o ConnectTimeout=8)
case "${1:-status}" in
  tunnel)
    if "${gento_ssh[@]}" -O check user@10.252.54.98 2>/dev/null; then
      echo 'Gento SSH tunnel is running.'
      "${gento_ssh[@]}" -O forward -L 127.0.0.1:18766:127.0.0.1:18766 user@10.252.54.98
    else
      "${gento_ssh[@]}" -M -fN -o ControlPersist=yes -o ExitOnForwardFailure=yes \
        -o ServerAliveInterval=10 -o ServerAliveCountMax=3 \
        -L 127.0.0.1:18765:127.0.0.1:18765 \
        -L 127.0.0.1:18766:127.0.0.1:18766 user@10.252.54.98
    fi
    ;;
  stage)
    "${gento_ssh[@]}" -O check user@10.252.54.98
    python3 "$gento_root/scripts/stage_bridge.py" --control-path "$gento_socket"
    ;;
  start|stop)
    "${gento_ssh[@]}" -O check user@10.252.54.98
    "${gento_ssh[@]}" -t user@10.252.54.98 \
      "bash /home/user/.local/share/gento02-agent/robot_bridge.sh $1"
    ;;
  status)
    "${gento_ssh[@]}" -O check user@10.252.54.98
    exec "$gento_root/../.venv/bin/python" -B "$gento_root/scripts/check_control_link.py"
    ;;
  vision-start|vision-stop|vision-status)
    "${gento_ssh[@]}" -O check user@10.252.54.98
    "${gento_ssh[@]}" user@10.252.54.98 \
      "bash /home/user/.local/share/gento02-agent/robot_vision.sh ${1#vision-}"
    ;;
  disconnect)
    "${gento_ssh[@]}" -O exit user@10.252.54.98
    ;;
  *) echo 'Usage: connect.sh tunnel|stage|start|status|stop|vision-start|vision-status|vision-stop|disconnect' >&2; exit 2 ;;
esac
