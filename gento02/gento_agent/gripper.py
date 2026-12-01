"""Finite DM gripper motor targets using the installed official mapping."""
import math
import time
from collections import deque

from .control import ControlError, numeric, require, require_feedback, quintic


def require_gripper(state, side):
    row = state.get('gripper_feedback', {}).get(side, {})
    raw = row.get('raw', [])
    require(len(raw) == 5 and all(math.isfinite(v) for v in raw),
            'gripper_feedback', 'Expected official position/velocity/torque/temperature fields')
    require(row.get('age_s', 1e9) <= .3 and row.get('error_age_s', 1e9) <= .3,
            'gripper_stale', 'Gripper or error feedback is stale')
    require(row.get('error') != [0], 'gripper_disabled', 'DM status 0 means disabled; use the official gripper enable/reset procedure first')
    require(row.get('error') == [1], 'gripper_fault', 'Gripper reports a motor fault (normal enabled status is 1)')
    require(-.08 <= raw[0] <= 1.68 and abs(raw[2]) <= .3 and max(raw[3:]) < 65,
            'gripper_load', 'Gripper position, load or temperature exceeds the bounded test range')
    return raw


def validate_gripper_steps(steps, state, allowed_parts):
    require(isinstance(steps, list) and 1 <= len(steps) <= 8,
            'invalid_request', 'Supply 1 to 8 bounded gripper steps')
    require(isinstance(allowed_parts, list) and allowed_parts
            and len(set(allowed_parts)) == len(allowed_parts)
            and all(p in ('left_gripper', 'right_gripper') for p in allowed_parts),
            'unsupported_scope', 'Gripper sequences contain only gripper parts')
    previous = {}
    result = []
    for step in steps:
        required = {'side', 'target_normalized', 'duration_s'}
        require(isinstance(step, dict) and required <= set(step) and not set(step) - required - {'completion'},
                'invalid_request', 'A gripper step requires side, target_normalized, duration_s and optional completion')
        completion = step.get('completion', 'target')
        require(completion in ('target', 'settled'), 'invalid_request', 'completion must be target or settled')
        side = step['side']
        require(side in ('left', 'right') and side + '_gripper' in allowed_parts,
                'unsupported_scope', 'Gripper step is outside allowed_parts')
        if side not in previous:
            previous[side] = require_gripper(state, side)[0]
        value = numeric(step['target_normalized'], 0, 1, 'target_normalized')
        duration = numeric(step['duration_s'], .5, 15, 'duration_s')
        motor = 1.6*(1-value)
        delta = abs(motor-previous[side])
        require(delta <= .15, 'gripper_step_limit', 'Each gripper action changes motor target by at most 0.15 rad')
        require(1.875*delta/duration <= .12 and 5.774*delta/duration**2 <= .3,
                'gripper_speed_limit', 'Increase duration for the gripper speed/acceleration bounds')
        previous[side] = motor
        result.append(dict(side=side, target_normalized=value, duration_s=duration, completion=completion))
    return result


class SettlingWindow:
    """Require distinct post-command callbacks spanning time, not repeated cache reads."""
    def __init__(self, after):
        self.after = after
        self.last_sequence = -1
        self.samples = deque()

    def add(self, row, *, at_target=True):
        seq, received = row.get('feedback_sequence'), row.get('received_monotonic_s')
        require(type(seq) is int and type(received) in (int, float) and math.isfinite(received),
                'gripper_feedback_sequence', 'Advancing gripper callback sequence and receipt time required')
        if seq == self.last_sequence or received <= self.after:
            return None
        require(seq > self.last_sequence, 'gripper_feedback_sequence', 'Gripper callback sequence went backwards')
        self.last_sequence = seq
        if not at_target or abs(row['raw'][1]) > .03:
            self.samples.clear()
            return None
        if self.samples and received <= self.samples[-1][0]:
            raise ControlError('gripper_feedback_sequence', 'Gripper receipt time did not advance')
        self.samples.append((received, row['raw'][0], seq))
        while self.samples and received - self.samples[0][0] > .5:
            self.samples.popleft()
        positions = [sample[1] for sample in self.samples]
        if len(self.samples) >= 3 and received - self.samples[0][0] >= .3 and max(positions) - min(positions) <= .005:
            return {'observed_stationary_s': received - self.samples[0][0],
                    'position_span_rad': max(positions) - min(positions), 'distinct_feedback_samples': len(self.samples),
                    'first_feedback_sequence': self.samples[0][2], 'last_feedback_sequence': seq,
                    'sequence_scope': 'bridge receipt counter; official Float32MultiArray has no source header'}
        return None


def run_gripper(core, rid, steps, initial):
    """Run under the same robot-side task owner as the arm executor."""
    targets = {}
    status, error, verified = 'failed', None, False
    external_seq = initial['gripper_external_sequence']

    def check(*, cancellation=True):
        if cancellation:
            with core.lock:
                task = core.tasks[rid]
                require(not task['cancel'].is_set(), 'cancelled', 'Gripper task cancelled')
                require(time.monotonic()-task['last_contact'] <= core.watchdog_s,
                        'client_watchdog', 'Client heartbeat expired')
        state = core.io.read()
        require_feedback(state, movable=True)
        require(state.get('input_age_s', 1e9) <= .3 and state.get('input_mode') == 0,
                'ownership_lost', 'Arm input must remain idle during a gripper-only action')
        require(state.get('gripper_external_sequence') == external_seq,
                'gripper_owner_conflict', 'Another publisher commanded a gripper')
        require(max(abs(v-initial['positions'][n]) for n,v in state['positions'].items()) <= .01,
                'uncommanded_motion', 'An arm, head or body moved during the gripper task')
        return state

    try:
        for index, step in enumerate(steps):
            side = step['side']
            state = check()
            # A prior settled response may differ from its target. Recheck the
            # next segment's speed and excursion against actual feedback.
            validate_gripper_steps([step], state, [side + '_gripper'])
            before_motor = require_gripper(state, side)[0]
            start = min(1.6, max(0., before_motor))
            goal = 1.6*(1-step['target_normalized'])
            began = tick = time.monotonic()
            while True:
                state = check()
                raw = require_gripper(state, side)
                now = time.monotonic()
                require(now-tick < .15, 'scheduler_stall', 'Gripper command loop stalled')
                tick = now
                phase = min(1., (now-began)/step['duration_s'])
                target = start + quintic(phase)*(goal-start)
                require(abs(raw[0]-target) <= .15, 'gripper_tracking_error', 'Gripper did not follow the bounded target')
                targets[side] = target
                core.io.publish_gripper(side, 1-target/1.6)
                with core.lock:
                    core.tasks[rid]['samples_sent'] += 1
                if phase == 1:
                    break
                time.sleep(.02)
            ended_command = time.monotonic()
            deadline = ended_command + 2
            stable = SettlingWindow(ended_command)
            completion = step.get('completion', 'target')
            while True:
                state = check()
                raw = require_gripper(state, side)
                evidence = stable.add(state['gripper_feedback'][side], at_target=completion == 'settled' or abs(raw[0]-goal) <= .05)
                if evidence:
                    break
                require(time.monotonic() < deadline,
                        'gripper_goal_timeout' if completion == 'target' else 'gripper_response_timeout',
                        'No advancing stable feedback satisfying the selected completion mode')
                time.sleep(.02)
            with core.lock:
                core.tasks[rid]['steps_completed'] = index+1
                core.tasks[rid]['goal_evidence'].append({'step': index, 'side': side,
                    'target_normalized': step['target_normalized'], 'target_motor_rad': goal,
                    'feedback': state['gripper_feedback'][side], 'contact_verified': False,
                    'completion': completion, 'feedback_settled': True, 'settling': evidence,
                    'before_motor_rad': before_motor, 'command_start_motor_rad': start,
                    'response_changed': abs(raw[0]-before_motor) > .002,
                    'motor_error_rad': abs(raw[0]-goal), 'motor_goal_within_tolerance': abs(raw[0]-goal) <= .05,
                    'motor_goal_tolerance_rad': .05, 'tolerance_source': 'Gento agent acceptance policy',
                    'target_position_verified': completion == 'target', 'physical_closed_verified': False})
        status, verified = 'completed', True
    except Exception as exc:
        error = exc.payload() if isinstance(exc, ControlError) else {'code': 'gripper_internal', 'message': type(exc).__name__}
        status = 'cancelled' if error['code'] == 'cancelled' else 'failed'
    finally:
        stop = {'stop_confirmed': False, 'method': 'retain_last_official_gripper_target', 'power_disabled': False}
        try:
            stop_started = time.monotonic()
            deadline = stop_started + 1.5
            windows = {side: SettlingWindow(stop_started) for side in targets}
            require(bool(windows), 'no_gripper_command', 'No gripper target was dispatched')
            while True:
                state = check(cancellation=False)
                evidence = {}
                for side, window in windows.items():
                    require_gripper(state, side)
                    evidence[side] = window.add(state['gripper_feedback'][side])
                if all(evidence.values()):
                    stop.update(stop_confirmed=True, settling=evidence, target_arrival_required=False)
                    break
                require(time.monotonic() < deadline, 'gripper_stop_timeout', 'Gripper stationary hold unconfirmed')
                time.sleep(.02)
        except Exception as exc:
            stop['error'] = exc.payload() if isinstance(exc, ControlError) else {'code': 'stop_error', 'message': str(exc)}
        if not stop['stop_confirmed'] and status == 'completed':
            status, verified = 'failed', False
            error = {'code': 'gripper_stop_unconfirmed', 'message': 'Gripper completion has no confirmed stop'}
        with core.lock:
            core.tasks[rid].update(status=status, error=error, stop=stop, task_verified=verified,
                                   ended_monotonic=time.monotonic())
            core.active = None
