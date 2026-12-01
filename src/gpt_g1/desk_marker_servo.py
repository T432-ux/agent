"""Bounded pre-grasp XY feedback loop; hardware IO belongs to checked callbacks."""
from dataclasses import dataclass
import math
import time

import numpy as np


@dataclass(frozen=True)
class AlignmentLimits:
    tolerance_m: float = .0015
    maximum_step_m: float = .005
    maximum_travel_m: float = .025
    maximum_initial_error_m: float = .025
    maximum_target_drift_m: float = .003
    maximum_axis_change_deg: float = 3.
    maximum_corrections: int = 6
    maximum_observations: int = 14
    maximum_seconds: float = 25.


def same_target(a, b, *, position_tolerance_m=.003, axis_tolerance_deg=3.):
    if not a.get('calibration_id') or a.get('calibration_id') != b.get('calibration_id'):
        raise ValueError('Calibration changed during alignment')
    centers = [np.asarray(g['observed_surface_center_m'], float) for g in (a, b)]
    if any(c.shape != (3,) or not np.isfinite(c).all() for c in centers):
        raise ValueError('Invalid measured marker center')
    if np.linalg.norm(centers[0]-centers[1]) > position_tolerance_m:
        raise ValueError('Object moved during alignment; generate a new scene plan')
    x, y = np.asarray(a['object_axis_m'], float), np.asarray(b['object_axis_m'], float)
    if x.shape != (3,) or y.shape != (3,) or not np.isfinite([x, y]).all() or min(np.linalg.norm(x), np.linalg.norm(y)) < .99:
        raise ValueError('Invalid measured marker axis')
    cosine = abs(float(x@y/(np.linalg.norm(x)*np.linalg.norm(y))))
    if cosine < math.cos(math.radians(axis_tolerance_deg)):
        raise ValueError('Object orientation changed; regenerate grasp orientation')


def run_alignment(measure, prepare, execute, *, limits=None, clock=time.monotonic,
                  wait=time.sleep, record=lambda row: None):
    """Resample uncertain perception; never retry an actuator exception.

    Two distinct fresh frames must confirm convergence. Corrections preserve Z;
    every movement is separately checked and followed by a new measurement.
    """
    limits = limits or AlignmentLimits()
    if not (0 < limits.tolerance_m <= .002 and 0 < limits.maximum_step_m <= .005
            and 0 < limits.maximum_travel_m <= .03 and 0 < limits.maximum_initial_error_m <= .03
            and 0 < limits.maximum_target_drift_m <= .003 and 0 < limits.maximum_axis_change_deg <= 3.
            and type(limits.maximum_corrections) is int and type(limits.maximum_observations) is int
            and 1 <= limits.maximum_corrections <= 6 and 2 <= limits.maximum_observations <= 20
            and 0 < limits.maximum_seconds <= 30):
        raise ValueError('Alignment limits exceed the bounded correction envelope')
    start = clock()
    anchor = None
    seen = set()
    corrections = confirmations = failures = stalled = 0
    travel = 0.
    before_move_error = None
    last = None

    def result(status, reason=None):
        return {'status': status, 'reason': reason, 'corrections': corrections,
                'commanded_travel_m': travel, 'elapsed_s': clock()-start,
                'final_horizontal_error_m': last['error']['horizontal_error_m'] if last else None,
                'observation': last, 'local_model_requests': 0}

    for index in range(limits.maximum_observations):
        if clock()-start > limits.maximum_seconds:
            return result('needs_replan', 'alignment_time_budget')
        try:
            observation = measure()
            geometry, error = observation['geometry'], observation['error']
            if (geometry.get('metric_position_available') is not True or geometry.get('source') != 'current_rgbd'
                    or geometry.get('spatial_registration_verified') is not True or not geometry.get('calibration_id')):
                raise ValueError('Current measured metric geometry required')
            if not 0 <= clock()-geometry['captured_monotonic_s'] <= .35:
                raise ValueError('Alignment observation expired')
            identity = tuple(observation['frame_identity'])
            if not identity or identity in seen:
                raise ValueError('Need a new source frame, not repeated image data')
            seen.add(identity)
            vector = np.asarray(error['position_error_m'], float)
            if vector.shape != (3,) or not np.isfinite(vector).all() or not -.12 <= vector[2] <= -.03:
                raise ValueError('XY alignment requires the open gripper 3–12 cm above contact')
            horizontal = float(np.linalg.norm(vector[:2]))
            if not np.isclose(horizontal, error['horizontal_error_m'], atol=1e-9):
                raise ValueError('Inconsistent alignment error')
            if anchor is None:
                anchor = geometry
                if horizontal > limits.maximum_initial_error_m:
                    return result('needs_replan', 'outside_local_correction_envelope')
            same_target(anchor, geometry, position_tolerance_m=limits.maximum_target_drift_m,
                        axis_tolerance_deg=limits.maximum_axis_change_deg)
        except ValueError as exc:
            failures += 1; confirmations = 0
            record({'event': 'reobserve', 'observation': index, 'reason': str(exc)})
            if failures >= 3:
                return result('needs_replan', str(exc))
            wait(.04)
            continue
        failures = 0
        last = observation
        record({'event': 'measured', 'observation': index, 'horizontal_error_m': horizontal,
                'frame_identity': list(identity)})
        if before_move_error is not None:
            if horizontal > before_move_error+.001:
                return result('needs_replan', 'correction_diverged')
            stalled = stalled+1 if before_move_error-horizontal < .00025 else 0
            before_move_error = None
            if stalled >= 2:
                return result('needs_replan', 'correction_did_not_converge')
        if horizontal <= limits.tolerance_m:
            confirmations += 1
            if confirmations >= 2:
                return result('aligned')
            wait(.04)
            continue
        confirmations = 0
        if corrections >= limits.maximum_corrections:
            return result('needs_replan', 'correction_count_budget')
        delta = np.r_[vector[:2], 0.]
        delta *= min(1., limits.maximum_step_m/horizontal)
        distance = float(np.linalg.norm(delta))
        if travel+distance > limits.maximum_travel_m+1e-9:
            return result('needs_replan', 'correction_travel_budget')
        try:
            plan = prepare(observation, delta)
        except ValueError as exc:
            return result('needs_replan', str(exc))
        if clock()-start > limits.maximum_seconds:
            return result('needs_replan', 'alignment_time_budget')
        if not 0 <= clock()-geometry['captured_monotonic_s'] <= .35:
            record({'event': 'plan_expired_before_dispatch'})
            continue
        # Deliberately outside the perception exception handler.
        execute(plan)
        corrections += 1; travel += distance; before_move_error = horizontal
        record({'event': 'correction_completed', 'delta_xyz_m': delta.tolist(), 'corrections': corrections})
    return result('needs_replan', 'observation_count_budget')
