"""Bounded arm command policy, shared by the workstation and robot bridge.

The official ROS JointcmdArm interface takes radians. No SDK degree conversion
belongs on this route. These bounds do not constitute collision planning.
"""
from __future__ import annotations

import math

MAX_STEP = .05
MAX_EXCURSION = .15
MAX_SPEED = .04
MAX_ACCELERATION = .08
MAX_TRACKING_ERROR = .08
GOAL_TOLERANCE = .002
STILL_VELOCITY = .02
FRESHNESS = .3


class ControlError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def payload(self):
        return {"code": self.code, "message": str(self)}


def require(condition, code, message):
    if not condition:
        raise ControlError(code, message)


def numeric(value, low, high, label):
    require(type(value) in (int, float) and math.isfinite(value) and low <= value <= high,
            "invalid_request", f"{label} must be finite and in [{low}, {high}]")
    return float(value)


def validate_steps(steps, mapping, initial, allowed_parts):
    require(isinstance(steps, list) and 1 <= len(steps) <= 16,
            "invalid_request", "Supply 1 to 16 bounded arm moves")
    require(isinstance(allowed_parts, list) and allowed_parts
            and all(p in ("left_arm", "right_arm") for p in allowed_parts)
            and len(allowed_parts) == len(set(allowed_parts)),
            "unsupported_scope", "Choose left_arm and/or right_arm")
    limits = {j['name']: j['limit'] for j in mapping['joints']}
    previous = dict(initial)
    result = []
    for step in steps:
        require(isinstance(step, dict) and set(step) == {'side', 'positions_rad', 'duration_s'},
                'invalid_request', 'A step requires side, positions_rad, duration_s')
        side = step['side']
        require(side in ('left', 'right') and side + '_arm' in allowed_parts,
                'unsupported_scope', 'Step is outside allowed_parts')
        values = step['positions_rad']
        require(isinstance(values, list) and len(values) == 7, 'invalid_request', 'Seven joint angles required')
        names = mapping['groups'][side + '_arm']
        values = [numeric(v, float(limits[n]['lower']), float(limits[n]['upper']), n)
                  for n, v in zip(names, values)]
        duration = numeric(step['duration_s'], .5, 15, 'duration_s')
        delta = max(abs(v - previous[n]) for n, v in zip(names, values))
        require(delta <= MAX_STEP + 1e-9, 'step_limit', f'Each move is limited to {MAX_STEP} rad')
        require(max(abs(v - initial[n]) for n, v in zip(names, values)) <= MAX_EXCURSION + 1e-9,
                'excursion_limit', 'Plan exceeds initial-pose excursion bound')
        # Quintic time scaling: maxima of s prime and |s double prime|.
        require(1.875 * delta / duration <= MAX_SPEED + 1e-9 and
                5.774 * delta / duration**2 <= MAX_ACCELERATION + 1e-9,
                'speed_limit', 'Increase duration to respect speed/acceleration bounds')
        previous.update(zip(names, values))
        result.append(dict(side=side, positions_rad=values, duration_s=duration))
    return result


def require_feedback(snapshot, *, movable=False, owned=False):
    require(snapshot.get('joint_age_s', math.inf) <= FRESHNESS and
            snapshot.get('state_age_s', math.inf) <= FRESHNESS,
            'stale_feedback', 'Joint or controller feedback is stale')
    positions, velocities = snapshot.get('positions', {}), snapshot.get('velocities', {})
    require(bool(positions) and set(positions) == set(velocities) and
            all(type(v) in (float, int) and math.isfinite(v) for v in [*positions.values(), *velocities.values()]),
            'invalid_feedback', 'Finite joint position and velocity feedback required')
    modes = snapshot.get('arm_state', [])
    require(len(modes) >= 4, 'invalid_feedback', 'Four controller group states required')
    if movable:
        require(all(m in (1, 2) for m in modes[:4]), 'controller_fault',
                f'Robot groups must already be in position/impedance mode; states={modes[:4]}')
        require(modes[:2] == [2, 2], 'controller_mode',
                'The installed official joint mux requires both arms in joint impedance state 2 (Apex mode 3)')
    if owned:
        require(snapshot.get('input_age_s', math.inf) <= FRESHNESS,
                'stale_ownership', 'Official control-source readback is stale')
        require(snapshot.get('input_mode') == 3, 'ownership_lost', 'Official input mux is no longer user=3')


def quintic(t):
    t = min(1., max(0., t))
    return t*t*t*(10 + t*(-15 + 6*t))
