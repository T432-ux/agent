"""Supervised left bread-to-box task using fresh object positions.

Run with the RPent Python environment. Images require explicit visual review at
each checkpoint; a gripper stall alone never establishes a successful grasp.
Full observations stay in run files, while stdout contains compact checkpoints.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

from .agent_trajectory import interpolate
from .g1_kinematics import G1Kinematics

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / 'runs/left_bread_green_box_20261029'


def read(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
    temporary.replace(path)


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def native_pixels(run, checkpoint, uv, pixel_space):
    if pixel_space == 'native':
        return uv
    if pixel_space != 'view' or len(uv) != 2:
        raise ValueError('Use native or view pixel coordinates')
    from PIL import Image
    frame = read(Path(run) / f'{checkpoint}_head.json')['result']
    with Image.open(frame['view_artifact']) as view:
        width, height = view.size
    return [round(float(uv[0])*frame['width']/width),
            round(float(uv[1])*frame['height']/height)]


def depth_point(depth, uv, intrinsic, base_camera):
    if len(uv) != 2 or any(type(x) is not int for x in uv):
        raise ValueError('Pixel coordinates must be two integers')
    u, v = uv
    if not (4 <= u < depth.shape[1] - 4 and 4 <= v < depth.shape[0] - 4):
        raise ValueError('Pixel outside the depth image')
    patch = depth[v-4:v+5, u-4:u+5]
    valid = patch[patch > 0]
    if valid.size < 65 or not np.isfinite(valid).all():
        raise ValueError('Insufficient valid depth at the selected point')
    z = float(np.median(valid)) / 1000
    if not .2 < z < 2 or np.ptp(np.percentile(valid, [10, 90])) > 35:
        raise ValueError('Depth patch is out of range or crosses a surface edge')
    k = intrinsic
    return (base_camera @ [(u-k['ppx'])*z/k['fx'], (v-k['ppy'])*z/k['fy'], z, 1])[:3]


def check_contact_clearance(k, positions, path, local, minimum_z, phase):
    """Sample the empirical contact point against the observed table height."""
    for t in np.linspace(0, path.duration_s, 151):
        values = dict(positions, **dict(zip(k.names['left'], path.sample(float(t)))))
        point = (k.forward(values)['arm_left_link7'] @ np.r_[local, 1])[:3]
        if point[2] <= minimum_z:
            raise ValueError(f'{phase} contact path fails the table clearance check')


def prepare_paths(run, bread_uv, box_uv):
    """Solve fresh object targets and check paths without a historical position radius."""
    run = Path(run)
    state = read(run / 'initial_state.json')['result']['state']
    previous_state = read(REFERENCE / 'initial_state.json')['result']['state']
    k = G1Kinematics(ROOT / 'assets/g1/model.urdf')
    positions = k.positions_from_state(state)
    previous = k.positions_from_state(previous_state)
    for name in positions:
        if name.startswith(('idx01_', 'idx02_', 'idx11_', 'idx12_')) and abs(positions[name]-previous[name]) > .002:
            raise ValueError('Head or waist changed; the reference camera transform cannot be reused')
    q0 = np.array([positions[n] for n in k.names['left']])
    if max(abs(q0 - [previous[n] for n in k.names['left']])) > .05:
        raise ValueError('Initial arm pose is outside the reference approach neighborhood')
    if not 119 <= state['left']['message']['end_state'][0]['position'] <= 121:
        raise ValueError('This repeat expects the recorded closed initial gripper state')
    depth = np.load(run / 'head_depth.npy', allow_pickle=False)
    intrinsic = read(ROOT / 'assets/g1/head_intrinsic_ours.json')['intrinsic']
    base_camera = np.array(read(REFERENCE / 'base_camera.json'))
    scene = read(REFERENCE / 'scene_points.json')
    bread = depth_point(depth, bread_uv, intrinsic, base_camera)
    box = depth_point(depth, box_uv, intrinsic, base_camera)
    delta = bread - scene['bread_top']['xyz']
    if np.linalg.norm(box - scene['box_floor']['xyz']) > .015:
        raise ValueError('Box has moved outside the reference placement neighborhood')
    target = np.array(read(REFERENCE / 'deep_pose.json')['result']['base_from_link'])
    target[:3, 3] += delta
    pre = target.copy()
    pre[2, 3] += .14
    seed = read(REFERENCE / 'aligned_pose.json')['result']['joint_positions_rad']
    qp = k.inverse(pre, positions, 'left', np.eye(4), seed=seed)
    qg = k.inverse(target, positions, 'left', np.eye(4), seed=qp)
    lifted = target.copy()
    lifted[2, 3] += .03
    ql = k.inverse(lifted, positions, 'left', np.eye(4), seed=qg)
    def path(points):
        return interpolate(np.asarray(points, dtype=float).tolist(), coordinate_unit='radian',
                           velocity=.1, acceleration=.15, jerk=.6)
    def wrist(q):
        return k.forward(dict(positions, **dict(zip(k.names['left'], q))))['arm_left_link7']
    approach = path([q0, qp])
    corners = np.array([[x, y, z, 1] for x in [-.06, .06]
                        for y in [-.06, .06] for z in [0, .22]]).T
    envelope_min = min(float((wrist(approach.sample(float(t))) @ corners)[2].min())
                       for t in np.linspace(0, approach.duration_s, 121))
    if envelope_min <= .515:
        raise ValueError('Approach tool envelope fails the recorded table clearance check')
    transfer = read(REFERENCE / 'transfer_selected.json')
    check_contact_clearance(k, positions, path([qp, qg]), transfer['object_local'],
                            scene['table_at_bread']['xyz'][2] + .005, 'Descent')
    qm, qt = transfer['waypoints']
    carry = path([ql, qm, qt])
    for t in np.linspace(0, carry.duration_s, 151):
        point = (wrist(carry.sample(float(t))) @ [*transfer['object_local'], 1])[:3]
        if point[0] >= .945 and point[2] <= .57:
            raise ValueError('Carry path fails the recorded box-rim clearance check')
    plans = {
        'approach_grasp': [
            {'kind': 'gripper', 'target_normalized': .15, 'expected_raw': [8, 11]},
            {'kind': 'joint_path', 'waypoints_rad': [qp.tolist()]},
            {'kind': 'joint_path', 'waypoints_rad': [qg.tolist()]}],
        'grasp_lift': [{'kind': 'gripper', 'target_normalized': 1.0},
                       {'kind': 'cartesian_delta', 'delta_xyz_m': [0, 0, .03]}],
        'carry_place': [
            {'kind': 'joint_path', 'waypoints_rad': [qm, qt], 'timeout_s': 5},
            {'kind': 'cartesian_delta', 'delta_xyz_m': [0, 0, -.02]},
            {'kind': 'gripper', 'target_normalized': .15, 'expected_raw': [8, 11]},
            {'kind': 'cartesian_delta', 'delta_xyz_m': [0, 0, .06]}],
        'return_initial': read(REFERENCE / 'return_steps.json')['steps'],
    }
    plans['return_initial'][0]['waypoints_rad'][-1] = q0.tolist()
    geometry = {'bread_uv': bread_uv, 'box_uv': box_uv, 'bread_xyz': bread.tolist(),
                'scene_delta': delta.tolist(), 'box_xyz': box.tolist(),
                'grasp_target': target.tolist(), 'approach_min_tool_envelope_z': envelope_min,
                'nominal_approach_and_descent_s': approach.duration_s + path([qp, qg]).duration_s,
                'nominal_transfer_s': carry.duration_s, 'motion_limits_changed': False}
    save(run / 'adapted_geometry.json', geometry)
    for name, steps in plans.items():
        save(run / f'{name}_steps.json', {'steps': steps})
    return plans, geometry


def prepare_retry_paths(run, bread_uv, extra_depth_m):
    """Replan one reviewed retry from fresh depth without a position radius."""
    run = Path(run)
    extra_depth_m = float(extra_depth_m)
    if not np.isfinite(extra_depth_m) or not 0 <= extra_depth_m <= .01:
        raise ValueError('Retry depth adjustment must be between 0 and 10 mm')
    entry = read(run / 'retry_scene_state.json')
    if time.time() - entry['started_unix'] > 90:
        raise ValueError('Retry observations are older than 90 seconds')
    k = G1Kinematics(ROOT / 'assets/g1/model.urdf')
    positions = k.positions_from_state(entry['result']['state'])
    initial = k.positions_from_state(read(run / 'initial_state.json')['result']['state'])
    for name in positions:
        if name.startswith(('idx01_', 'idx02_', 'idx11_', 'idx12_')) and abs(positions[name]-initial[name]) > .002:
            raise ValueError('Head or waist changed during retry')
    bread = depth_point(np.load(run / 'retry_depth/head_depth.npy', allow_pickle=False), bread_uv,
                        read(ROOT / 'assets/g1/head_intrinsic_ours.json')['intrinsic'],
                        np.array(read(REFERENCE / 'base_camera.json')))
    delta = bread - read(REFERENCE / 'scene_points.json')['bread_top']['xyz']
    target = np.array(read(REFERENCE / 'deep_pose.json')['result']['base_from_link'])
    target[:3, 3] += delta
    target[2, 3] -= extra_depth_m
    current = k.forward(positions)['arm_left_link7']
    align = target.copy()
    align[2, 3] = max(current[2, 3], target[2, 3] + .04, .65)
    q0 = [positions[n] for n in k.names['left']]
    qa = k.inverse(align, positions, 'left', np.eye(4), seed=q0)
    qg = k.inverse(target, positions, 'left', np.eye(4), seed=qa)
    lift = target.copy()
    lift[2, 3] += .03
    ql = k.inverse(lift, positions, 'left', np.eye(4), seed=qg)
    transfer = read(REFERENCE / 'transfer_selected.json')
    table_z = read(REFERENCE / 'scene_points.json')['table_at_bread']['xyz'][2]
    for points, minimum_z, phase in (([q0, qa.tolist()], table_z + .025, 'Retry alignment'),
                                     ([qa.tolist(), qg.tolist()], table_z + .005, 'Retry descent')):
        path = interpolate(points, coordinate_unit='radian', velocity=.1, acceleration=.15, jerk=.6)
        check_contact_clearance(k, positions, path, transfer['object_local'], minimum_z, phase)
    carry = interpolate([ql.tolist(), *transfer['waypoints']], coordinate_unit='radian',
                        velocity=.1, acceleration=.15, jerk=.6)
    for t in np.linspace(0, carry.duration_s, 151):
        frame = k.forward(dict(positions, **dict(zip(k.names['left'], carry.sample(float(t))))))['arm_left_link7']
        point = (frame @ [*transfer['object_local'], 1])[:3]
        if point[0] >= .945 and point[2] <= .57:
            raise ValueError('Retry carry path fails the box-rim clearance check')
    steps = [{'kind': 'joint_path', 'waypoints_rad': [qa.tolist()]},
             {'kind': 'joint_path', 'waypoints_rad': [qg.tolist()]}]
    save(run / 'retry_geometry.json', {'bread_xyz': bread.tolist(), 'bread_uv': bread_uv,
                                     'extra_depth_m': extra_depth_m, 'target': target.tolist()})
    save(run / 'retry_align_descend_steps.json', {'steps': steps})
    return steps


class Gate:
    expected = {'initial': 'approach', 'grasp': 'grasp', 'held': 'place',
                'placed': 'return', 'final': 'finish', 'retry_scene': 'retry_approach',
                'retry_grasp': 'grasp', 'retry_held': 'place'}

    def __init__(self):
        self.phase = 'initial'

    def check(self, command):
        if self.phase == 'held' and command.get('tool') == 'retry' and command.get('visual_ok') is False:
            return
        if command.get('tool') != self.expected.get(self.phase):
            raise ValueError(f'Command is not allowed at checkpoint {self.phase}')
        if command.get('visual_ok') is not True:
            raise ValueError('An explicit positive visual assessment is required')


class Session:
    def __init__(self, client, toolkit, run, started):
        self.client, self.toolkit, self.run = client, toolkit, Path(run)
        self.started = started
        self.gate = Gate()
        self.rows = []
        self.plans = None

    def record(self, identifier, tool, arguments, operation):
        start = time.time()
        result = operation()
        data = result.data if hasattr(result, 'data') else result
        row = {'call': {'id': identifier, 'tool': tool, 'arguments': arguments},
               'started_unix': start, 'elapsed_s': time.time()-start, 'result': data}
        self.rows.append(row)
        save(self.run / f'{identifier}.json', row)
        with (self.run / 'calls.jsonl').open('a') as log:
            log.write(json.dumps(row, ensure_ascii=False) + '\n')
        return data

    def call(self, identifier, tool, arguments=None):
        arguments = arguments or {}
        return self.record(identifier, tool, arguments,
                           lambda: self.toolkit.execute_tool(tool, arguments))

    def checkpoint(self, phase):
        self.gate.phase = phase
        images = {camera: self.call(f'{phase}_{camera}', 'get_camera_frame', {'camera': camera})['view_artifact']
                  for camera in ('head', 'hand_left')}
        state = self.call(f'{phase}_state', 'observe_scene')['state']
        message = {'checkpoint': phase, 'next': self.gate.expected[phase], 'images': images,
                   'gripper_raw': state['left']['message']['end_state'][0]['position'],
                   'gripper_status': state['left']['message']['end_state'][0]['status'],
                   'controller_error': state['motion']['message']['error_code'],
                   'elapsed_since_launch_s': round(time.time()-self.started, 3)}
        save(self.run / 'checkpoint.json', message)
        emit(message)

    def execute(self, name):
        def operation():
            observation = self.client.call('observe_scene')
            plan = self.client.call('prepare_skill', {
                'skill_id': 'g1.sequence.left.v1', 'observation_id': observation['observation_id'],
                'steps': self.plans[name], 'constraints': {'allowed_parts': ['left_arm', 'left_gripper']}},
                timeout_s=120)
            save(self.run / f'{name}_plan.json', plan)
            emit({'executing': name, 'planned_motion_s': round(sum(a['path']['duration_s'] for a in plan['actions'] if a['path']), 2)})
            return self.toolkit._execute_plan(plan)
        result = self.record(name, 'run_steps', {'steps_file': str(self.run / f'{name}_steps.json')}, operation)
        if result.get('task', {}).get('status') != 'completed':
            raise RuntimeError(f'Execution did not complete: {result.get("error", result)}')
        emit({'completed': name, 'elapsed_s': round(self.rows[-1]['elapsed_s'], 3),
              'command_count': result['command_count']})

    def handle(self, command):
        self.gate.check(command)
        tool = command['tool']
        checkpoint_before = self.gate.phase
        if tool == 'approach':
            initial = read(self.run / 'initial_state.json')
            if time.time()-initial['started_unix'] > 90:
                raise ValueError('Initial scene is older than 90 seconds; restart observations before moving')
            space = command.get('pixel_space', 'native')
            self.plans, geometry = prepare_paths(
                self.run, native_pixels(self.run, 'initial', command['bread_uv'], space),
                native_pixels(self.run, 'initial', command['box_uv'], space))
            emit({'prepared_all_paths': True, 'bread_delta_m': geometry['scene_delta'],
                  'approach_and_descent_s': geometry['nominal_approach_and_descent_s']})
        if tool == 'retry_approach':
            self.plans['retry_align_descend'] = prepare_retry_paths(
                self.run, native_pixels(self.run, 'retry_scene', command['bread_uv'],
                                        command.get('pixel_space', 'native')),
                command.get('extra_depth_m', 0))
            self.plans['retry_grasp_lift'] = self.plans['grasp_lift']
            save(self.run / 'retry_grasp_lift_steps.json', {'steps': self.plans['retry_grasp_lift']})
        # Once an action begins, ambiguous outcomes latch the workflow closed.
        self.gate.phase = 'executing'
        try:
            if tool == 'retry':
                self.plans['reopen_clear'] = [
                    {'kind': 'cartesian_delta', 'delta_xyz_m': [0, 0, .025]},
                    {'kind': 'gripper', 'target_normalized': .15, 'expected_raw': [8, 11]}]
                save(self.run / 'reopen_clear_steps.json', {'steps': self.plans['reopen_clear']})
                self.execute('reopen_clear')
                depth_dir = self.run / 'retry_depth'
                depth_dir.mkdir(exist_ok=False)
                self.record('retry_depth_capture', 'capture_depth', {}, lambda: capture_depth(depth_dir))
                self.checkpoint('retry_scene')
            elif tool == 'finish':
                self.finish()
                self.gate.phase = 'completed'
            else:
                name, phase = {'approach': ('approach_grasp', 'grasp'),
                               'grasp': ('grasp_lift', 'held'), 'place': ('carry_place', 'placed'),
                               'return': ('return_initial', 'final'),
                               'retry_approach': ('retry_align_descend', 'retry_grasp')}[tool]
                if checkpoint_before == 'retry_grasp':
                    name, phase = 'retry_grasp_lift', 'retry_held'
                self.execute(name)
                self.checkpoint(phase)
        except BaseException:
            self.gate.phase = 'fault'
            save(self.run / 'checkpoint.json', {'checkpoint': 'fault', 'failed_command': tool})
            raise

    def finish(self):
        by = {r['call']['id']: r for r in self.rows}
        initial = by['initial_state']['result']['state']
        final = by['final_state']['result']['state']
        error = np.array(final['arms']['message']['position']) - initial['arms']['message']['position']
        gripper = final['left']['message']['end_state'][0]['position']
        if max(abs(error[:7])) > .005 or abs(gripper-initial['left']['message']['end_state'][0]['position']) > 1:
            raise ValueError('Final arm or gripper state differs from this run initial state')
        actions = [r for r in self.rows if r['call']['tool'] == 'run_steps']
        required = {'approach_grasp', 'grasp_lift', 'carry_place', 'return_initial'}
        if (not required <= {r['call']['id'] for r in actions} or
                any(r['result']['task']['status'] != 'completed' for r in actions)):
            raise ValueError('Required action batches did not complete')
        end = by['final_state']['started_unix'] + by['final_state']['elapsed_s']
        executor = sum(r['elapsed_s'] for r in actions)
        report = {'status': 'completed', 'task': '左臂抓面包放入绿色盒子并恢复本轮初始状态',
                  'placement': {'visually_confirmed': True, 'assessment': 'agent_observation',
                                'independent_detector_verified': None,
                                'final_head': by['final_head']['result']['view_artifact']},
                  'restore': {'left_arm_max_error_rad': float(max(abs(error[:7]))),
                              'left_arm_max_error_deg': float(np.degrees(max(abs(error[:7])))),
                              'right_arm_max_error_rad': float(max(abs(error[7:]))),
                              'left_gripper_raw': gripper, 'controller_error': final['motion']['message']['error_code']},
                  'timing': {'execution_launch_unix': self.started, 'final_state_unix': end,
                             'launch_to_final_state_s': end-self.started,
                             'initial_state_to_final_state_s': end-by['initial_state']['started_unix'],
                             'executor_total_s': executor, 'outside_executor_from_launch_s': end-self.started-executor,
                             'target_upper_s': 420, 'within_7_minutes_from_launch': end-self.started <= 420},
                  'actions': [{'id': r['call']['id'], 'elapsed_s': r['elapsed_s'], 'status': r['result']['task']['status']} for r in actions],
                  'inter_batch_gaps': [{'after': a['call']['id'], 'before': b['call']['id'],
                                       'seconds': b['started_unix']-a['started_unix']-a['elapsed_s']}
                                      for a, b in zip(actions, actions[1:])],
                  'grasp_attempts': 2 if 'retry_grasp_lift' in by else 1,
                  'command_scope': ['left_arm', 'left_gripper'], 'motion_limits_changed': False}
        save(self.run / 'task_result.json', report)
        self.call('finish', 'finish', {'status': 'success', 'assessment': 'agent_observation',
                                      'summary': '面包已放入绿色盒子并松开，左臂和夹爪恢复本轮初始状态。'})
        emit({'finished': True, 'timing': report['timing'], 'restore': report['restore'],
              'report': str(self.run / 'task_result.json')})


def capture_depth(run):
    """Reuse the previously exercised read-only depth subscriber in its SDK environment."""
    script = (REFERENCE / 'capture_depth.py').read_text()
    (run / 'capture_depth.py').write_text(script)
    environment = dict(os.environ, PYTHONPATH=os.pathsep.join([str(ROOT / 'src'), str(ROOT / 'vendor/python')]),
                       PROTOCOL_BUFFERS_PYTHON_IMPLEMENTATION='python', OPENBLAS_NUM_THREADS='1')
    with (run / 'depth_capture.log').open('w') as log:
        subprocess.run([str(ROOT / '.venv/bin/python'), str(run / 'capture_depth.py')],
                       cwd=ROOT, env=environment, stdout=log, stderr=log, check=True, timeout=20)
    if read(run / 'depth_report.json')['streams']['head']['frames_seen'] < 2:
        raise ValueError('Head depth stream did not advance')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', type=Path, required=True)
    args = parser.parse_args()
    run = args.run_dir.resolve()
    if run.exists():
        raise ValueError('Use a new run directory; existing sessions cannot be replayed')
    started = time.time()
    run.mkdir(parents=True)
    save(run / 'launch.json', {'started_unix': started, 'started_at': datetime.now(timezone.utc).isoformat()})
    sys.path.insert(0, str(ROOT / 'integrations/RPent'))
    from .agent_client import ServiceClient
    from robots.g1.toolkit import G1Toolkit
    from rpent.dashboard.events import NullDashboardEventSink
    from rpent.memory import MemoryManager
    with ThreadPoolExecutor(max_workers=1) as pool:
        depth = pool.submit(capture_depth, run)
        client = ServiceClient(ROOT, run / 'native', backend='g1-control', python=ROOT / '.venv/bin/python', cameras=True)
        toolkit = None
        try:
            toolkit = G1Toolkit(client=client, output_dir=run / 'rpent',
                                dashboard_events=NullDashboardEventSink(), memory=MemoryManager(root=run / 'rpent_memory'))
            session = Session(client, toolkit, run, started)
            depth.result()
            (run / 'initial_head_depth.npy').write_bytes((run / 'head_depth.npy').read_bytes())
            session.checkpoint('initial')
            for line in sys.stdin:
                try:
                    command = json.loads(line)
                    if command.get('tool') == 'close':
                        break
                    session.handle(command)
                    if session.gate.phase == 'completed':
                        break
                except Exception as error:
                    emit({'error': str(error), 'checkpoint': session.gate.phase})
        finally:
            if toolkit is not None:
                toolkit.close()
            else:
                client.close()
            emit({'closed': True})


if __name__ == '__main__':
    main()
