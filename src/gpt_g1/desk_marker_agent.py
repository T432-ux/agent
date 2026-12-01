"""Persistent current-scene console: agent observes, replans and executes chunks."""
import argparse
from datetime import datetime
import json
import sys
import time
import uuid
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from .agent_client import ServiceClient
from .desk_marker import ROOT, read, save
from .desk_marker_scene import SceneMarkerPlanner
from .desk_marker_task import MarkerSession, PreMotionReplan, emit


class AgentMarkerSession(MarkerSession):
    def __init__(self, *args, rgbd_profile=None, **kwargs):
        self.object_roi = None
        self.replans = []
        self.rgbd_enabled = True
        self.rgbd_profile = rgbd_profile
        self.surface_samples = 0
        self.alignments = []
        self._kinematics = None
        super().__init__(*args, **kwargs)

    def kinematics(self):
        from .g1_kinematics import G1Kinematics
        if getattr(self, '_kinematics', None) is None:
            self._kinematics = G1Kinematics(ROOT/'assets/g1/model.urdf')
        return self._kinematics

    def read_surface(self, roi):
        from .desk_marker_rgbd import inspect_marker_rgbd, measure_marker_rgbd
        pair = self.call('get_rgbd_frame', {'camera': 'head'})
        started = time.monotonic()
        inspection = inspect_marker_rgbd(pair, roi)
        save(self.run/'rgbd_quality.json', inspection[0])
        observation = self.call('observe_scene')
        geometry = measure_marker_rgbd(pair, roi, self.rgbd_profile, now_s=time.monotonic(),
            kinematics=self.kinematics(), state=observation['state'], inspection=inspection)
        self.surface_samples = getattr(self, 'surface_samples', 0)+1
        save(self.run/f'rgbd_measurement_{self.surface_samples:03}.json',
             {'packet': pair, 'geometry': geometry, 'local_processing_s': time.monotonic()-started})
        return pair, observation, geometry

    def prepare_current(self, roi):
        if self.phase not in ('initial', 'planned', 'needs_replan', 'precontact'):
            raise ValueError('Object replanning requires an empty hand before contact')
        self.object_roi = roi
        from .g1_feedback import arm_positions
        home = arm_positions(self.initial['observation']['state'], 'left')
        started = time.time()
        self.planner = None
        try:
            rgbd_kwargs = {}
            if getattr(self, 'rgbd_enabled', False):
                self.rgbd_status = self.call('rgbd_status')
                save(self.run/'rgbd_status.json', self.rgbd_status)
                pair, observation, geometry = self.read_surface(roi)
                save(self.run/('rgbd_'+str(len(self.replans)+1)+'.json'), pair)
                fresh = {'observation': observation, 'images': {'head': pair}}
                save(self.run/'rgbd_geometry.json', geometry)
                rgbd_kwargs = {'rgbd_geometry': geometry, 'rgbd_profile': self.rgbd_profile}
            else:
                fresh = self.snapshot('scene_'+str(len(self.replans)+1))
            self.planner = SceneMarkerPlanner(fresh['observation'], fresh['images']['head'], roi=roi,
                home_joints=home, kinematics=self.kinematics(), **rgbd_kwargs)
            self.planner.build()
        except (ValueError, RuntimeError) as exc:
            self.phase = 'needs_replan'
            row = {'status': 'needs_replan', 'error': str(exc), 'elapsed_s': time.time()-started,
                'candidate_search': getattr(self.planner, 'report', {}).get('candidate_search', [])}
            self.replans.append(row); save(self.run/'agent_replans.json', self.replans)
            emit(dict(row, phase=self.phase, retry_motion=False))
            return False
        row = {'status': 'prepared', 'elapsed_s': time.time()-started, 'localization': self.planner.report}
        self.replans.append(row); save(self.run/'agent_replans.json', self.replans)
        save(self.run/'localization.json', self.planner.report)
        save(self.run/'prepared_paths.json', self.planner.plans)
        self.phase = 'planned'
        emit({'phase': self.phase, 'planning_s': row['elapsed_s'], 'marker': self.planner.report['marker_current'],
            'grasp_yaw_deg': self.planner.report['selected_grasp_yaw_deg'],
            'planned_s': {k: round(v['duration_s'], 2) for k, v in self.planner.plans.items()}})
        return True

    def tool_profile(self):
        tool = (self.rgbd_profile or {}).get('tool_calibration', {})
        if tool.get('validated_for_device') is not True or not tool.get('evidence'):
            raise ValueError('Alignment needs a verified wrist-to-contact transform')
        return tool

    def measure_alignment(self, *, require_open=True):
        from .desk_marker_rgbd import bounded_alignment_error
        from .desk_marker_servo import same_target
        tool = self.tool_profile()
        pair, observation, geometry = self.read_surface(self.object_roi)
        state = observation['state']
        if require_open and not 42 <= state['left']['message']['end_state'][0]['position'] <= 47:
            raise ValueError('Alignment requires the empty, open precontact gripper')
        positions = self.kinematics().positions_from_state(state)
        pose = self.kinematics().forward(positions)['arm_left_link7']
        if self.planner is not None and self.planner.report.get('uses_current_depth'):
            reference = self.planner.report['rgbd_geometry']
            # Small translations are corrected here; changed grasp orientation
            # must return to the full candidate search.
            same_target(dict(reference, observed_surface_center_m=geometry['observed_surface_center_m']), geometry)
        error = bounded_alignment_error(geometry, pose, tool['link_to_contact'],
            tool['surface_to_contact_m'], now_s=time.monotonic())
        rgb = pair['rgb']
        return {'geometry': geometry, 'error': error, 'state': state,
                'frame_identity': [rgb['packet_identity'][0], rgb['source_timestamp_raw']]}

    def align_precontact(self):
        from .desk_marker_servo import run_alignment
        if self.phase != 'precontact' or self.planner is None:
            raise ValueError('Automatic alignment is only permitted at precontact')
        try:
            self.tool_profile()
        except ValueError as exc:
            self.phase = 'needs_replan'
            emit({'phase': self.phase, 'error': str(exc), 'descent_dispatched': False})
            return None
        events = []
        def record(row):
            events.append(dict(row, at_monotonic_s=time.monotonic()))
        def prepare(observation, delta):
            plan = self.planner.alignment_plan(observation['state'], delta)
            plan['steps'][0]['start_not_after_s'] = observation['geometry']['captured_monotonic_s']+.35
            plan['checked_start_joints'] = self.planner.q(self.planner.positions).tolist()
            return plan
        def execute(plan):
            self.batch('alignment_'+str(len(self.rows)+1), plan['steps'], fast=True,
                       expected_start_joints=plan['checked_start_joints'])
        try:
            result = run_alignment(self.measure_alignment, prepare, execute, record=record)
        except PreMotionReplan as exc:
            result = {'status': 'needs_replan', 'reason': str(exc), 'observation': None,
                      'events_before_rejection': events.copy(), 'automatic_retry': False}
        except Exception as exc:
            self.phase = 'fault'
            save(self.run/'alignment_fault.json', {'error': str(exc), 'events': events, 'automatic_retry': False})
            raise
        summary = {k: v for k, v in result.items() if k != 'observation'}
        summary['events'] = events
        self.alignments.append(summary)
        save(self.run/'alignment_history.json', self.alignments)
        if result['status'] != 'aligned':
            self.phase = 'needs_replan'
            emit(dict(summary, phase=self.phase))
            return None
        return result['observation']

    def prepare_measured_grasp(self):
        from .desk_marker_servo import same_target
        observation = self.align_precontact()
        if observation is None:
            return False
        try:
            plan = self.planner.retarget_grasp(observation['geometry'], observation['state'], self.tool_profile())
            # Planning can outlive the camera freshness bound. Re-measure after
            # planning, compare the target, then bind dispatch to this new frame.
            current = self.measure_alignment()
            same_target(observation['geometry'], current['geometry'], position_tolerance_m=.0015)
            if current['error']['horizontal_error_m'] > .0015:
                raise ValueError('Gripper alignment changed before descent')
            plan['steps'][0]['start_not_after_s'] = current['geometry']['captured_monotonic_s']+.35
            save(self.run/'measured_grasp_plan.json', plan)
            return True
        except ValueError as exc:
            self.phase = 'needs_replan'
            emit({'phase': self.phase, 'error': str(exc), 'descent_dispatched': False})
            return False

    def handle(self, command):
        tool = command.get('tool')
        if tool == 'prepare_scene':
            return self.prepare_current(command['object_roi'])
        if tool == 'alignment_error':
            if self.phase not in ('initial', 'planned', 'precontact', 'needs_replan'):
                raise ValueError('Alignment measurement is only available before grasping')
            observation = self.measure_alignment(require_open=False)
            result = observation['error']
            save(self.run/'alignment_error.json', dict(result, rgbd_geometry=observation['geometry']))
            emit(result)
            return result
        if tool == 'align':
            if command.get('visual_ok') is not True:
                raise ValueError('Alignment requires agent review of the current precontact scene')
            return self.align_precontact() is not None
        if tool == 'grasp':
            self.check_command(command)
            if not self.prepare_measured_grasp():
                return False
        if tool == 'approach':
            if self.phase != 'planned' or command.get('visual_ok') is not True:
                raise ValueError('Approach needs an agent-reviewed current scene plan')
            if time.time()-self.latest['ended_unix'] > 60:
                self.phase = 'needs_replan'
                raise ValueError('Scene review expired; refresh and replan')
            # Reobserve and solve before issuing the first action, so a moved
            # object is never approached using an earlier cached joint target.
            if not self.prepare_current(self.object_roi):
                return
            self.decisions.append({'tool': tool, 'at_unix': time.time(), 'assessment': 'agent_current_scene_review'})
            recording = self.call('video_recording_status')
            if recording['state'] not in ('armed', 'recording'):
                self.call('arm_video_recording', {'directory': str(self.record_dir.resolve()),
                    'task': 'subtask_01_marker_left_arm_agent_replan', 'fps': 15})
            try:
                self.batch('approach', self.planner.plans['approach']['steps'], fast=True, timing='scurve')
            except Exception:
                self.phase = 'fault'
                raise
            self.phase = 'precontact'; self.snapshot('precontact')
            return
        # The parent keeps measured-grasp checks, fresh visual gates and the
        # existing controller handling; an actuator failure is never retried.
        return super().handle(command)

    def batch(self, name, steps, *, fast, side='left', timing=None, expected_start_joints=None):
        if timing is None:
            timing = 'scurve' if name in ('approach', 'carry', 'release_return') else 'bounded_subdivision'
        return super().batch(name, steps, fast=fast, side=side, timing=timing,
                             expected_start_joints=expected_start_joints)

    def finish(self):
        super().finish()
        report = read(self.run/'task_result.json')
        report.update(workflow='agent_current_scene_replanning_and_visual_chunk_review',
            agent_replans=self.replans, retiming='S-curve free-space paths; bounded vertical paths',
            measured_alignment_history=self.alignments,
            frozen_policy_evaluation=False, assessment='agent_visual_observation')
        if self.recording:
            report['recording'] = self.recording
            report['timing']['video_duration_s'] = self.recording['duration_s']
        save(self.run/'task_result.json', report)
        save(self.record_dir/'task_result.json', report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute', action='store_true')
    parser.add_argument('--rgbd-profile', type=Path, help='Verified camera, depth registration/scale and tool contact bundle')
    args = parser.parse_args()
    if not args.execute:
        parser.error('Use --execute for the authorized physical task')
    directory = ROOT/'data'/(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S')
        +'_subtask_01_marker_agent_'+uuid.uuid4().hex[:6])
    run = directory/'execution'; run.mkdir(parents=True, exist_ok=False)
    with ServiceClient(ROOT, run/'native', backend='g1-control', rgbd=True,
                       depth_cameras=('head', 'hand_left')) as client:
        session = AgentMarkerSession(client, run, directory,
                                     rgbd_profile=read(args.rgbd_profile) if args.rgbd_profile else None)
        for line in sys.stdin:
            try:
                command = json.loads(line)
                if command.get('tool') == 'close':
                    break
                with (run/'agent_commands.jsonl').open('a') as log:
                    log.write(json.dumps({'at_unix': time.time(), 'command': command})+'\n')
                session.handle(command)
                if session.phase == 'completed':
                    break
            except Exception as exc:
                emit({'error': str(exc), 'phase': session.phase})
    emit({'control_owner_closed': True})


if __name__ == '__main__':
    main()
