#!/usr/bin/env bash
# Run on the robot after stage_bridge.py. Only manages our temporary bridge.
set -euo pipefail
gento_stage=/home/user/.local/share/gento02-agent
gento_container=/dev/shm/gento02-agent
case "${1:-status}" in
  start)
    sudo docker exec apex-robot mkdir -p "$gento_container"
    if sudo docker exec apex-robot test -f "$gento_container/bridge.pid"; then
      if sudo docker exec apex-robot python3 -c 'import os,pathlib; os.kill(int(pathlib.Path("/dev/shm/gento02-agent/bridge.pid").read_text()),0)' 2>/dev/null; then
        echo 'Gento bridge is already running. Stop this bridge before replacing it.'
        exit 1
      fi
    fi
    tar -C "$gento_stage" -cf - gento_agent joint_mapping.json bridge-token native |
      sudo docker exec -i apex-robot tar -xf - -C "$gento_container"
    sudo docker exec apex-robot bash -lc 'set -e; source /opt/ros/humble/setup.bash; source /opt/kernelmind/apex/install/setup.bash; cmake -S /dev/shm/gento02-agent/native -B /dev/shm/gento02-native-build -DCMAKE_BUILD_TYPE=Release; cmake --build /dev/shm/gento02-native-build -j2'
    sudo docker exec -u 0 apex-robot sh -c 'mkdir -p /var/log/apex/gento02-agent; cp /dev/shm/gento02-native-build/gento_ros_writer /var/log/apex/gento02-agent/gento_ros_writer; chmod 755 /var/log/apex/gento02-agent/gento_ros_writer'
    sudo docker exec -d apex-robot bash -lc 'source /opt/ros/humble/setup.bash; source /opt/kernelmind/apex/install/setup.bash; cd /dev/shm/gento02-agent; exec python3 -B -u -m gento_agent.robot_bootstrap --mapping joint_mapping.json --token-file bridge-token > bridge.log 2>&1'
    echo 'Bridge launched. Check status before starting the agent.'
    ;;
  status)
    sudo docker exec apex-robot cat "$gento_container/bridge.log"
    ;;
  stop)
    sudo docker exec apex-robot python3 -c 'import os,pathlib,signal; p=int(pathlib.Path("/dev/shm/gento02-agent/bridge.pid").read_text()); cmd=pathlib.Path(f"/proc/{p}/cmdline").read_bytes(); assert b"gento_agent.robot_bootstrap" in cmd or b"gento_agent.bridge" in cmd, "PID no longer belongs to Gento bridge"; os.kill(p, signal.SIGTERM)'
    ;;
  *) echo 'Usage: robot_bridge.sh start|status|stop' >&2; exit 2 ;;
esac
