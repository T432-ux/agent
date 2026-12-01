#!/usr/bin/env bash
# Robot host: subscribe to the running native cameras without hardware changes.
set -euo pipefail
gento_stage=/home/user/.local/share/gento02-agent
case "${1:-status}" in
  start)
    if python3 -c 'import os,pathlib; p=pathlib.Path("/home/user/.local/share/gento02-agent/camera.pid"); pid=int(p.read_text()); assert b"gento_agent.camera_server" in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes(); os.kill(pid,0)' 2>/dev/null; then
      echo 'Gento camera reader is already running.'
      exit 0
    fi
    set +u
    source /opt/ros/jazzy/setup.bash
    source /etc/apex/module-runtime.env
    set -u
    cd "$gento_stage"
    nohup python3 -B -u -m gento_agent.camera_server --token-file bridge-token > camera.log 2>&1 < /dev/null &
    echo 'Gento camera reader launched.'
    ;;
  status)
    python3 - <<'PY'
import json
from pathlib import Path
import urllib.request
token = Path('/home/user/.local/share/gento02-agent/bridge-token').read_text().strip()
request = urllib.request.Request('http://127.0.0.1:18766/status', headers={'Authorization': 'Bearer ' + token})
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(request, timeout=3) as response:
        result = json.load(response)
except OSError as exc:
    print(json.dumps({'ok': False, 'error': str(exc)}))
    raise SystemExit(1)
print(json.dumps(result))
raise SystemExit(0 if result.get('ok') else 1)
PY
    ;;
  stop)
    python3 -c 'import os,pathlib,signal; pid=int(pathlib.Path("/home/user/.local/share/gento02-agent/camera.pid").read_text()); assert b"gento_agent.camera_server" in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes(), "PID changed"; os.kill(pid,signal.SIGTERM)'
    ;;
  *) echo 'Usage: robot_vision.sh start|status|stop' >&2; exit 2 ;;
esac
