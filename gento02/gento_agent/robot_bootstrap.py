"""Inherit only ROS networking values from the running official driver.

docker exec doesn't inherit the entrypoint's exports. module-runtime.env is a
host symlink whose target isn't mounted inside this container. Read the driver's
actual environment, avoiding candidate configs and unrelated environment values.
"""
import json
import os
from pathlib import Path
import runpy

ALLOWED = ('RMW_IMPLEMENTATION', 'CYCLONEDDS_URI', 'ROS_DOMAIN_ID',
           'ROS_LOCALHOST_ONLY', 'APEX_CYCLONEDDS_INTERFACE')


def main():
    candidates = []
    for process in Path('/proc').iterdir():
        if not process.name.isdigit():
            continue
        try:
            command = (process / 'cmdline').read_bytes().split(b'\0')[0].decode()
            if command == '/opt/kernelmind/apex/install/marvin_ros_control/lib/marvin_ros_control/marvin_robot_node':
                candidates.append(process)
        except (FileNotFoundError, PermissionError, UnicodeError):
            continue
    if len(candidates) != 1:
        raise RuntimeError('Expected one official Gento robot driver')
    environment = {}
    for item in (candidates[0] / 'environ').read_bytes().split(b'\0'):
        if b'=' in item:
            key, value = item.split(b'=', 1)
            if key.decode() in ALLOWED:
                environment[key.decode()] = value.decode()
    if set(environment) != set(ALLOWED) or environment['ROS_DOMAIN_ID'] != '24' or environment['RMW_IMPLEMENTATION'] != 'rmw_cyclonedds_cpp':
        raise RuntimeError('Unexpected official robot DDS environment; review robot configuration')
    os.environ.update(environment)
    print(json.dumps({'official_driver_pid': int(candidates[0].name), 'ros_environment': environment}), flush=True)
    runpy.run_module('gento_agent.bridge', run_name='__main__')


if __name__ == '__main__':
    main()
