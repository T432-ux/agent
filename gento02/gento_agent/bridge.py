"""Run inside the existing Humble container; startup is observation only."""
from __future__ import annotations

import argparse
import copy
import hmac
import json
from pathlib import Path
import signal
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .bridge_core import BridgeCore
from .control import ControlError, require


def preview_geometry(body, boot_id):
    """Run a finite computation in a subprocess which has no actuator interface."""
    import subprocess
    import sys
    require(isinstance(body, dict) and body.get('boot_id') == boot_id,
            'bridge_restarted', 'Observe the current bridge before planning')
    request = {k: v for k, v in body.items() if k != 'boot_id'}
    try:
        process = subprocess.run([sys.executable, '-B', '-m', 'gento_agent.geometry_worker'],
            input=json.dumps(request, allow_nan=False), text=True, capture_output=True, timeout=15)
        result = json.loads(process.stdout)
    except (subprocess.SubprocessError, ValueError) as exc:
        raise ControlError('geometry_failed', 'Official model computation unavailable') from exc
    require(process.returncode == 0, 'geometry_failed', result.get('error', process.stderr[-500:]))
    result['boot_id'] = boot_id
    return result


class RosIO:
    def __init__(self, mapping):
        import rclpy
        import os
        from rclpy.utilities import get_rmw_implementation_identifier
        require(os.environ.get('ROS_DOMAIN_ID') == '24' and
                get_rmw_implementation_identifier() == 'rmw_cyclonedds_cpp',
                'ros_environment', 'Launch via gento_agent.robot_bootstrap to inherit official driver DDS environment')
        from rclpy.node import Node
        from rclpy.qos import QoSProfile, ReliabilityPolicy, DurabilityPolicy
        from sensor_msgs.msg import JointState
        from std_msgs.msg import Int16MultiArray, Int32, Float32MultiArray, Int32MultiArray
        from rcl_interfaces.srv import GetParameters
        from marvin_msgs.msg import JointcmdArm, JointcmdBody, JointcmdHead
        from marvin_msgs.srv import Int
        self.rclpy, self.JointcmdArm, self.Int = rclpy, JointcmdArm, Int
        self.JointcmdBody, self.JointcmdHead = JointcmdBody, JointcmdHead
        self.mapping = mapping
        self.names = {n for names in mapping['groups'].values() for n in names}
        self.lock = threading.Lock()
        self.value = {'positions': {}, 'velocities': {}, 'arm_state': [], 'input_mode': -1,
                      'controller_command': {}, 'gripper_feedback': {}, 'sequence': 0}
        self.times = {}
        self.last_source_stamp = None
        self.samples_sent = 0
        self.gripper_samples_sent = 0
        self.input_requests = 0
        self.closed = threading.Event()
        self.writer_cv = threading.Condition()
        self.writer_responses = {}
        self.service_ready = False
        rclpy.init()
        self.node = Node('gento_agent_bridge', namespace='/tj')
        qos = QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT)
        latched = QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL)
        self.node.create_subscription(JointState, '/tj/joint_states', self._joints, qos)
        self.node.create_subscription(Int16MultiArray, '/tj/info/robot_state', self._states, qos)
        # Reuse the installed backend's control-state readback. High-rate joint
        # feedback and commands use the same CycloneDDS profile as the robot.
        self.pubs = {}
        for side, suffix in (('left', 'A'), ('right', 'B')):
            self.node.create_subscription(JointcmdArm, '/tj/info/controller_cmd_pos_' + suffix,
                lambda msg, s=side: self._echo(s, msg), qos)
            self.node.create_subscription(Float32MultiArray, '/tj/info/gripper_feedback_' + ('L' if side == 'left' else 'R'),
                lambda msg, s=side: self._gripper(s, msg), qos)
            self.node.create_subscription(Int32MultiArray, '/tj/info/gripper_feedback_' + ('L' if side == 'left' else 'R') + '_err',
                lambda msg, s=side: self._gripper_error(s, msg), qos)
        self.GetParameters = GetParameters
        self.gripper_params = self.node.create_client(GetParameters, '/tj/dm_gripper_motor_node/get_parameters')
        self.select_client = self.node.create_client(Int, '/tj/control/set_input')
        import subprocess
        import select
        self.writer = subprocess.Popen(['/var/log/apex/gento02-agent/gento_ros_writer'], stdin=subprocess.PIPE,
                                       stdout=subprocess.PIPE, text=True, bufsize=1)
        require(bool(select.select([self.writer.stdout], [], [], 3)[0]), 'writer_start_failed', 'Native writer did not start')
        require(self.writer.stdout.readline().strip() == 'WRITER_READY', 'writer_start_failed', 'Invalid native writer handshake')
        os.set_blocking(self.writer.stdin.fileno(), False)
        self.executor = rclpy.executors.SingleThreadedExecutor()
        self.executor.add_node(self.node)
        self.thread = threading.Thread(target=self.executor.spin, daemon=True)
        self.thread.start()
        self.status_thread = threading.Thread(target=self._read_writer, daemon=True)
        self.status_thread.start()

    def _read_writer(self):
        for line in self.writer.stdout:
            try:
                fields = line.split()
                if fields[0] == 'STATE':
                    with self.lock:
                        self.value['input_mode'] = int(fields[1])
                        self.service_ready = fields[2] == '1'
                        self.times['input'] = time.monotonic()
                elif fields[0] == 'INPUT_RESULT':
                    with self.writer_cv:
                        self.writer_responses[int(fields[1])] = (fields[2] == '1', int(fields[3]))
                        self.writer_cv.notify_all()
                elif fields[0] == 'GRIP_STATE':
                    with self.lock:
                        self.value['gripper_external_sequence'] = int(fields[1])
                        self.value['gripper_external_idle_s'] = float(fields[2])
            except (ValueError, IndexError):
                continue

    def _joints(self, msg):
        stamp = (msg.header.stamp.sec, msg.header.stamp.nanosec)
        if stamp == self.last_source_stamp:
            return
        age = (self.node.get_clock().now().nanoseconds - stamp[0] * 10**9 - stamp[1]) / 1e9
        if not 0 <= age <= .3:
            return
        self.last_source_stamp = stamp
        if len(msg.name) != len(msg.position) or len(msg.name) != len(msg.velocity) or len(set(msg.name)) != len(msg.name):
            return
        values, speeds = dict(zip(msg.name, msg.position)), dict(zip(msg.name, msg.velocity))
        if not self.names <= values.keys():
            return
        with self.lock:
            self.value.update(positions={n: float(values[n]) for n in self.names},
                              velocities={n: float(speeds[n]) for n in self.names}, source_stamp=list(stamp))
            self.value['sequence'] += 1
            self.times['joint'] = time.monotonic()

    def _states(self, msg):
        with self.lock:
            self.value['arm_state'] = list(msg.data)
            self.times['state'] = time.monotonic()

    def _echo(self, side, msg):
        with self.lock:
            self.value['controller_command'].update(zip(self.mapping['groups'][side + '_arm'], list(msg.positions)))
            self.times['echo_' + side] = time.monotonic()

    def _gripper(self, side, msg):
        with self.lock:
            row = self.value['gripper_feedback'].setdefault(side, {})
            row.update(raw=list(msg.data), fields=['motor_position_rad', 'motor_velocity_rad_s',
                'motor_torque_nm', 'mos_temperature_c', 'motor_temperature_c'], physical_width_verified=False)
            received = time.monotonic()
            row.update(feedback_sequence=row.get('feedback_sequence', 0) + 1, received_monotonic_s=received)
            self.times['gripper_' + side] = received

    def _gripper_error(self, side, msg):
        with self.lock:
            self.value['gripper_feedback'].setdefault(side, {})['error'] = list(msg.data)
            self.times['gripper_error_' + side] = time.monotonic()

    def read(self):
        with self.lock:
            now = time.monotonic()
            value = copy.deepcopy(self.value)
            value['joint_age_s'] = now - self.times.get('joint', now - 1e9)
            value['state_age_s'] = now - self.times.get('state', now - 1e9)
            value['input_age_s'] = now - self.times.get('input', now - 1e9)
            value['echo_age_s'] = max(now - self.times.get('echo_' + s, now - 1e9) for s in ('left', 'right'))
            for side, row in value['gripper_feedback'].items():
                row['age_s'] = now - self.times.get('gripper_' + side, now - 1e9)
                row['error_age_s'] = now - self.times.get('gripper_error_' + side, now - 1e9)
            value['transport_diagnostics'] = {'samples_sent': self.samples_sent,
                'gripper_samples_sent': self.gripper_samples_sent,
                'input_requests': self.input_requests, 'set_input_service_ready': self.service_ready,
                'rmw_implementation': 'rmw_cyclonedds_cpp', 'ros_domain_id': 24,
                'writer_alive': self.writer.poll() is None,
                'user_input_subscribers': {s: self.node.count_subscribers('/tj/control/user/joint_cmd_' + suffix)
                                           for s, suffix in [('left', 'A'), ('right', 'B')]}}
            return value

    def preflight(self):
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open('http://127.0.0.1:8080/api/v1/robot/status', timeout=.6) as response:
                status = json.load(response)['data']
        except Exception as exc:
            raise ControlError('preflight_unavailable', 'Official controller status unavailable') from exc
        require(status.get('control_ready') is True and status.get('control_error') is False,
                'controller_fault', status.get('control_error_message', 'Controller not ready'))
        require(status.get('motion_stationary') is True and
                not status.get('go_home_status', {}).get('active') and
                not status.get('playback_status', {}).get('is_playing'),
                'robot_busy', 'Official controller reports another motion or nonstationary robot')
        require(all(self.node.count_publishers('/tj/control/user/joint_cmd_' + suffix) == 1 for suffix in ('A', 'B')),
                'owner_conflict', 'Another publisher uses the official user arm input')

    def select_input(self, mode):
        self.input_requests += 1
        seq = self.input_requests
        self._writer_send('INPUT', f'{seq} {mode}')
        with self.writer_cv:
            require(self.writer_cv.wait_for(lambda: seq in self.writer_responses, 3.),
                    'service_timeout', 'Official C++ set_input outcome unknown')
            success, error_code = self.writer_responses.pop(seq)
        with self.lock:
            self.value['last_input_reply'] = {'requested': mode, 'success': success, 'error_code': error_code}
        require(success, 'input_rejected', f'Official set_input returned success=false, error_code={error_code}')

    def publish(self, positions):
        require(self.writer.poll() is None, 'writer_exited', 'Native ROS writer exited')
        self.samples_sent += 1
        names = [n for group in ('left_arm', 'right_arm', 'body', 'head') for n in self.mapping['groups'][group]]
        self._writer_send('TARGET', ' '.join(format(positions[n], '.17g') for n in names))

    def _writer_send(self, kind, payload):
        import os
        import select
        fd = self.writer.stdin.fileno()
        require(self.writer.poll() is None and bool(select.select([], [fd], [], .05)[1]),
                'writer_blocked', 'Native command pipe is unavailable')
        line = f'{kind} {time.monotonic():.9f} {payload}\n'.encode()
        require(len(line) < 4096 and os.write(fd, line) == len(line),
                'writer_blocked', 'Native command frame could not be written atomically')

    def publish_gripper(self, side, normalized):
        self._writer_send('GRIP', f'{0 if side == "left" else 1} {normalized:.17g}')
        self.gripper_samples_sent += 1

    def preflight_gripper(self):
        require(self.gripper_params.wait_for_service(timeout_sec=.5), 'gripper_config', 'Official gripper parameters unavailable')
        request = self.GetParameters.Request()
        request.names = ['left_command_inverted', 'right_command_inverted', 'Motor1_min_pos', 'Motor1_max_pos',
                         'Motor2_min_pos', 'Motor2_max_pos', 'kp', 'kd', 'vel_cmd', 'current_limit']
        future = self.gripper_params.call_async(request)
        deadline = time.monotonic()+1
        while not future.done() and time.monotonic() < deadline:
            time.sleep(.01)
        require(future.done() and future.exception() is None, 'gripper_config', 'Cannot confirm live gripper mapping')
        values = future.result().values
        actual = [v.bool_value if v.type == 1 else v.double_value if v.type == 3 else None for v in values]
        expected = [True, True, 0., 1.6, 0., 1.6, 3., .12, 0., 0.]
        require(actual == expected, 'gripper_config', 'Live gripper mapping/gains differ from the verified configuration')

    def close(self):
        self.closed.set()
        self.writer.stdin.close()
        try:
            self.writer.wait(2)
        except Exception:
            self.writer.terminate()
            self.writer.wait(2)
        self.status_thread.join(1)
        self.executor.shutdown(timeout_sec=2)
        self.thread.join(2)
        self.node.destroy_node()
        self.rclpy.shutdown()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=18765)
    parser.add_argument('--token-file', type=Path, required=True)
    parser.add_argument('--mapping', type=Path, required=True)
    args = parser.parse_args()
    token = args.token_file.read_text().strip()
    require(len(token) >= 32, 'invalid_token', 'A generated deployment token is required')
    mapping = json.loads(args.mapping.read_text())
    io = RosIO(mapping)
    core = BridgeCore(io, mapping)

    class Handler(BaseHTTPRequestHandler):
        def handle_request(self, write):
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + token):
                self.send_error(401)
                return
            try:
                if write:
                    length = int(self.headers.get('Content-Length', '0'))
                    require(0 < length <= 65536, 'invalid_request', 'Request exceeds size limit')
                    body = json.loads(self.rfile.read(length))
                    method = {'/execute': core.execute, '/task': core.task, '/stop': core.stop,
                              '/preview_geometry': lambda payload: preview_geometry(payload, core.boot_id)}.get(self.path)
                    require(method is not None, 'unknown_method', 'Unknown bridge route')
                    value = method(body)
                else:
                    require(self.path == '/snapshot', 'unknown_method', 'Unknown bridge route')
                    value = core.snapshot()
                result = {'ok': True, 'result': value}
            except Exception as exc:
                result = {'ok': False, 'error': exc.payload() if isinstance(exc, ControlError)
                          else {'code': 'invalid_request', 'message': str(exc)}}
            payload = json.dumps(result, allow_nan=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            self.handle_request(False)

        def do_POST(self):
            self.handle_request(True)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(('127.0.0.1', args.port), Handler)
    import os
    (args.token_file.parent / 'bridge.pid').write_text(str(os.getpid()))
    server.timeout = .2
    closed = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: closed.set())
    signal.signal(signal.SIGINT, lambda *_: closed.set())
    print(json.dumps({'bridge_ready': True, 'boot_id': core.boot_id, 'startup_motion_commands': 0}), flush=True)
    try:
        while not closed.is_set():
            server.handle_request()
    finally:
        core.close()
        server.server_close()
        io.close()


if __name__ == '__main__':
    main()
