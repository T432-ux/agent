"""Robot-side finite executor. ROS is injected so failure paths can be tested."""
from __future__ import annotations

import copy
import threading
import time
import uuid

from .control import (ControlError, require, require_feedback, validate_steps, quintic,
                      MAX_TRACKING_ERROR, GOAL_TOLERANCE, STILL_VELOCITY)


class BridgeCore:
    def __init__(self, io, mapping, *, watchdog_s=1.):
        self.io, self.mapping = io, mapping
        self.boot_id = uuid.uuid4().hex
        self.watchdog_s = watchdog_s
        self.lock = threading.RLock()
        self.tasks = {}
        self.active = None
        self.thread = None
        self.closed = False
        self.arm_names = mapping['groups']['left_arm'] + mapping['groups']['right_arm']

    def snapshot(self):
        value = self.io.read()
        return dict(value, boot_id=self.boot_id, active_request=self.active,
                    command_path='official ROS user mux', angle_unit='radian')

    def _boot(self, body):
        require(body.get('boot_id') == self.boot_id, 'bridge_restarted', 'Observation belongs to another bridge boot')

    def execute(self, body):
        self._boot(body)
        with self.lock:
            require(not self.closed, 'bridge_closed', 'Bridge is closing')
            rid = body.get('request_id')
            require(isinstance(rid, str) and 1 <= len(rid) <= 128, 'invalid_request', 'request_id required')
            if rid in self.tasks:
                require(self.tasks[rid]['request'] == body, 'idempotency_conflict', 'Request ID already used')
                return self._task(rid)
            require(self.active is None, 'busy', 'Another robot-side task owns the arm channel')
            require(len(self.tasks) < 1024, 'session_full', 'Restart an idle bridge to begin a new task session')
            current = self.io.read()
            require_feedback(current, movable=True)
            require(max(abs(v) for v in current['velocities'].values()) <= STILL_VELOCITY,
                    'robot_moving', 'Robot must be stationary before taking command ownership')
            initial = body.get('initial')
            require(isinstance(initial, dict) and set(initial) == set(current['positions']),
                    'invalid_request', 'Initial pose must contain all configured joints')
            require(all(type(v) in (int, float) for v in initial.values()), 'invalid_request', 'Invalid initial pose')
            require(all(abs(v - current['positions'][n]) <= .01 for n, v in initial.items()),
                    'stale_plan', 'Robot changed from the prepared initial pose')
            gripper = bool(body.get('steps')) and 'target_normalized' in body['steps'][0]
            if gripper:
                from .gripper import validate_gripper_steps
                steps = validate_gripper_steps(body.get('steps'), current, body.get('allowed_parts'))
                require(current.get('input_mode') == 0 and current.get('gripper_external_idle_s', 0) >= .5,
                        'gripper_owner_conflict', 'Gripper actions require idle arms and no recent competing commands')
                self.io.preflight_gripper()
            else:
                steps = validate_steps(body.get('steps'), self.mapping, current['positions'], body.get('allowed_parts'))
            self.io.preflight()
            self.tasks[rid] = dict(request=copy.deepcopy(body), status='running', task_verified=False,
                cancel=threading.Event(), last_contact=time.monotonic(), error=None,
                stop=None, steps_completed=0, samples_sent=0, goal_evidence=[], started_monotonic=time.monotonic())
            self.active = rid
            self.thread = threading.Thread(target=self._run, args=(rid, steps, current), daemon=True)
            self.thread.start()
            return self._task(rid)

    def _task(self, rid):
        require(rid in self.tasks, 'unknown_task', 'Unknown robot-side request')
        return dict(boot_id=self.boot_id, request_id=rid,
            **{k: copy.deepcopy(v) for k, v in self.tasks[rid].items()
               if k not in ('request', 'cancel', 'last_contact')})

    def task(self, body):
        self._boot(body)
        with self.lock:
            rid = body.get('request_id')
            result = self._task(rid)
            self.tasks[rid]['last_contact'] = time.monotonic()
            return result

    def stop(self, body):
        self._boot(body)
        with self.lock:
            rid = body.get('request_id')
            self._task(rid)
            self.tasks[rid]['cancel'].set()
            return self._task(rid)

    def _check(self, rid):
        with self.lock:
            task = self.tasks[rid]
            require(not task['cancel'].is_set(), 'cancelled', 'Task cancelled')
            require(time.monotonic() - task['last_contact'] <= self.watchdog_s,
                    'client_watchdog', 'Client heartbeat expired; no further trajectory progress')
        state = self.io.read()
        require_feedback(state, movable=True, owned=True)
        return state

    def _publish(self, rid, target):
        self.io.publish(target)
        with self.lock:
            self.tasks[rid]['samples_sent'] += 1

    def _run(self, rid, steps, initial):
        if 'target_normalized' in steps[0]:
            from .gripper import run_gripper
            return run_gripper(self, rid, steps, initial)
        # The official mux waits for a complete arm/head/body source before it
        # forwards anything. Nonselected groups always retain the captured pose.
        target = dict(initial['positions'])
        status, error, verified = 'failed', None, False
        ownership_requested = False
        try:
            # Official mux seeds current feedback on selection. Do not publish to
            # the driver's final channel or compete with QP/teleoperation.
            ownership_requested = True
            self.io.select_input(3)
            deadline = time.monotonic() + .8
            while self.io.read().get('input_mode') != 3:
                require(time.monotonic() < deadline, 'ownership_timeout', 'No user mux readback')
                time.sleep(.01)
            self._check(rid)
            for index, step in enumerate(steps):
                names = self.mapping['groups'][step['side'] + '_arm']
                start = dict(target)
                goal = dict(target)
                goal.update(zip(names, step['positions_rad']))
                began = time.monotonic()
                last_tick = began
                while True:
                    state = self._check(rid)
                    require(all(abs(state['positions'][n] - initial['positions'][n]) <= .01
                                for group in ('head', 'body') for n in self.mapping['groups'][group]),
                            'uncommanded_motion', 'Head/body moved during an arms-only task')
                    now = time.monotonic()
                    require(now - last_tick < .15, 'scheduler_stall', 'Robot-side command loop stalled')
                    last_tick = now
                    require(max(abs(state['positions'][n] - target[n]) for n in self.arm_names) <= MAX_TRACKING_ERROR,
                            'tracking_error', 'Arm diverged from the previous bounded command')
                    phase = min(1., (now - began) / step['duration_s'])
                    s = quintic(phase)
                    target = {n: start[n] + s * (goal[n] - start[n]) for n in start}
                    self._publish(rid, target)
                    if phase == 1.:
                        break
                    time.sleep(.02)
                # Acceptance requires fresh measured joints AND controller command
                # echo over a time window, not merely ROS publish success.
                deadline, settled_since = time.monotonic() + 2., None
                last_seq = None
                while True:
                    state = self._check(rid)
                    self._publish(rid, target)
                    new = state.get('sequence') != last_seq
                    last_seq = state.get('sequence')
                    if new and self._at_target(state, target):
                        settled_since = settled_since or time.monotonic()
                        if time.monotonic() - settled_since >= .25:
                            break
                    else:
                        settled_since = None
                    require(time.monotonic() < deadline, 'goal_timeout', 'No measured stable joint goal and command echo')
                    time.sleep(.02)
                with self.lock:
                    self.tasks[rid]['steps_completed'] = index + 1
                    self.tasks[rid]['goal_evidence'].append({'step': index,
                        'target_rad': dict(target), 'measured_rad': dict(state['positions']),
                        'max_error_rad': max(abs(state['positions'][n] - target[n]) for n in self.arm_names),
                        'max_velocity_rad_s': max(abs(v) for v in state['velocities'].values()),
                        'feedback_sequence': state['sequence'], 'echo_age_s': state['echo_age_s']})
            verified = True
            status = 'completed'
        except Exception as exc:
            error = exc.payload() if isinstance(exc, ControlError) else {'code': 'bridge_internal', 'message': type(exc).__name__}
            status = 'cancelled' if error['code'] == 'cancelled' else 'failed'
        finally:
            stop = self._hold_and_release(target) if ownership_requested else {
                'stop_confirmed': None, 'reason': 'No ownership request dispatched'}
            if not stop.get('stop_confirmed') and status == 'completed':
                status, error, verified = 'failed', {'code': 'stop_unconfirmed', 'message': 'Could not verify hold and idle mux'}, False
            with self.lock:
                self.tasks[rid].update(status=status, error=error, stop=stop,
                    task_verified=verified and status == 'completed', ended_monotonic=time.monotonic())
                self.active = None

    def _at_target(self, state, target):
        return (max(abs(state['positions'][n] - target[n]) for n in self.arm_names) <= GOAL_TOLERANCE
                and max(abs(v) for v in state['velocities'].values()) <= STILL_VELOCITY
                and state.get('echo_age_s', 1e9) <= .3
                and all(n in state.get('controller_command', {}) and
                        abs(state['controller_command'][n] - target[n]) <= .003 for n in self.arm_names))

    def _hold_and_release(self, last_target):
        result = {'stop_confirmed': False, 'method': 'bounded_hold_then_mux_idle', 'power_disabled': False}
        try:
            state = self.io.read()
            require_feedback(state, movable=True, owned=True)
            # Freeze at the last sent setpoint. Jumping to a new position on a
            # feedback fault or changing actuator mode would be unsafe.
            deadline, settled_since = time.monotonic() + 1.5, None
            while True:
                state = self.io.read()
                require_feedback(state, movable=True, owned=True)
                self.io.publish(last_target)
                if self._at_target(state, last_target):
                    settled_since = settled_since or time.monotonic()
                    if time.monotonic() - settled_since >= .25:
                        break
                else:
                    settled_since = None
                require(time.monotonic() < deadline, 'stop_timeout', 'No stable hold feedback')
                time.sleep(.02)
            self.io.select_input(0)
            deadline = time.monotonic() + .5
            while True:
                state = self.io.read()
                require_feedback(state)
                if state.get('input_mode') == 0:
                    result['stop_confirmed'] = max(abs(v) for v in state['velocities'].values()) <= STILL_VELOCITY
                    result['input_mode'] = 0
                    return result
                require(time.monotonic() < deadline, 'stop_timeout', 'No idle mux readback')
                time.sleep(.02)
        except Exception as exc:
            result['error'] = exc.payload() if isinstance(exc, ControlError) else {'code': 'stop_error', 'message': type(exc).__name__}
            # Do not override a source chosen by another operator. A stale state
            # cannot justify claiming a stop or disabling joint power.
            try:
                if self.io.read().get('input_mode') == 3:
                    self.io.select_input(0)
            except Exception:
                pass
            return result

    def close(self):
        with self.lock:
            self.closed = True
            if self.active:
                self.tasks[self.active]['cancel'].set()
        if self.thread:
            self.thread.join(5)
