"""Sequential marker/eraser trial with one command and recording owner.

The existing task planners retain their motion and perception checks. Child
recording shutdown requests become metadata checkpoints; only this owner closes
the continuous three-camera recording. A failed first task never starts the next.
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
import traceback
from zoneinfo import ZoneInfo

import numpy as np

from .agent_client import ServiceClient
from .desk_marker import ROOT, save
from .desk_marker_adaptive import AdaptiveMarkerSession
from .desk_marker_fast import FastMarkerSession
from .desk_marker_checks import final_placement_gate
from .desk_marker_task import emit
from .desk_eraser_task import EraserSession, poses_from_observation
from .g1_kinematics import G1Kinematics


class SharedRecordingClient:
    """Explicit recorder scope for children; actuator calls pass through."""
    def __init__(self, client, directory):
        self.client, self.directory = client, Path(directory)
        self.armed = False
        self.closed = None

    def arm(self):
        if not self.armed:
            result = self.client.call('arm_video_recording', {
                'directory': str(self.directory),
                'task': 'subtask_01_marker_left_then_02_eraser_right', 'fps': 15})
            self.armed = True
            return result
        return self.client.call('video_recording_status')

    def call(self, name, arguments=None, **kwargs):
        if name == 'arm_video_recording':
            return self.arm()
        if name == 'stop_video_recording':
            return dict(self.client.call('video_recording_status'),
                        recording_owner='combined_trial', shutdown_deferred=True)
        return self.client.call(name, arguments, **kwargs)

    def wait_task(self, *args, **kwargs):
        return self.client.wait_task(*args, **kwargs)

    def close_recording(self):
        if self.armed and self.closed is None:
            self.closed = self.client.call('stop_video_recording')
        return self.closed


class PairSession:
    def __init__(self, client, directory, *, autonomous=False):
        self.client, self.directory = client, Path(directory)
        self.shared = SharedRecordingClient(client, directory)
        self.started = time.time()
        self.phase = 'initial'
        self.marker_done = None
        self.eraser = None
        self.autonomous = autonomous
        self.events = []
        self.k = G1Kinematics(ROOT/'assets/g1/model.urdf')
        marker_dir = self.directory/'subtask_01_marker'
        (marker_dir/'execution').mkdir(parents=True)
        marker_class=FastMarkerSession if autonomous else AdaptiveMarkerSession
        self.marker = marker_class(self.shared, marker_dir/'execution', marker_dir)
        self.initial_positions = self.k.positions_from_state(self.marker.initial['observation']['state'])
        self.preflight()

    def event(self, name, **fields):
        row = dict(name=name, unix=time.time(), **fields)
        self.events.append(row)
        save(self.directory/'events.json', self.events)
        emit(row)

    def preflight(self):
        packets = {}
        for camera in ('head','hand_left','hand_right'):
            packets[camera] = self.client.call('get_rgbd_frame', {'camera':camera})
        save(self.directory/'preflight_rgbd.json', packets)
        self.event('ready_for_scene_review', directory=str(self.directory),
                   images={c:p['rgb_artifact'] for c,p in packets.items()}, motion_sent=False)

    def prepare(self, roi):
        if self.phase != 'initial':
            raise ValueError('Prepare only before this combined trial starts')
        state = self.client.call('observe_scene')['state']
        motion = state['motion']['message']
        if motion['error_code'] or motion['mode'] not in (0,1):
            raise ValueError('Expected fault-free STOP or SERVO before planning')
        if motion['mode'] == 0:
            self.marker.batch('resume_before_depth_reference',
                              [{'kind':'resume_motion','timeout_s':4}], fast=True)
        if self.autonomous:
            eraser_dir=self.directory/'subtask_02_eraser'
            eraser_dir.mkdir(exist_ok=True)
            # All initial grasp/transfer/return planning happens before motion.
            # This owner and recorder remain in use through the final restore.
            self.eraser=EraserSession(self.shared,eraser_dir,round_number=6)
            self.event('eraser_prepared_before_marker_motion')
        self.marker.relative_height_enabled = True
        for attempt in range(3):
            try:
                self.marker.capture_pad_reference()
                break
            except ValueError as exc:
                if attempt==2 or 'pad' not in str(exc).lower():raise
                self.event('repeat_empty_pad_observation',reason=str(exc))
        self.marker.prepare_scene(roi)
        self.phase = 'marker'
        self.event('marker_prepared')

    def marker_action(self, command):
        if self.phase not in ('marker','marker_final_review'):
            raise ValueError('Marker action outside marker stage')
        if command['tool'] in ('pick','run'):
            self.shared.arm()
        self.marker.handle(command)

    def execute(self):
        if not self.autonomous or self.phase!='marker':
            raise ValueError('Autonomous execution requires a prepared marker scene')
        self.shared.arm()
        self.event('autonomous_execution_started')
        self.marker.run_autonomous()
        self.release_and_handoff()

    def release_and_handoff(self):
        if self.phase != 'marker' or self.marker.phase not in ('prerelease','final'):
            raise ValueError('Marker must be at reviewed release pose first')
        if self.marker.phase=='prerelease':
            self.marker.handle({'tool':'release','visual_ok':True})
        self.marker_done = self.marker.latest['ended_unix']
        self.phase = 'marker_final_review'
        self.event('marker_restored', ended_unix=self.marker_done)
        # Semantic ambiguity preserves ownership/recording and returns to the
        # agent; it must not silently advance to the eraser.
        assessment = final_placement_gate(self.marker.initial,self.marker.latest)
        self.handoff(dict(assessment, observed_compartment='top_left_small_cell',
                          target_definition='user_photo_02_step_01_pen'))

    def handoff(self, assessment):
        if self.phase != 'marker_final_review' or self.marker.phase not in ('final','completed'):
            raise ValueError('Do not advance before marker release and restoration')
        if self.marker.phase=='final':
            self.marker.write_result(True, target_assessment=assessment)
        current = self.client.call('observe_scene')
        positions = self.k.positions_from_state(current['state'])
        for name, old in self.initial_positions.items():
            if abs(positions[name]-old) > (.005 if name in (*self.k.names['left'],*self.k.names['right']) else .003):
                raise ValueError('Initialization changed before arm handoff: '+name)
        save(self.directory/'handoff_observation.json',current)
        self.phase = 'eraser_preparing'
        eraser_dir = self.directory/'subtask_02_eraser'
        eraser_dir.mkdir(exist_ok=True)
        if self.eraser is None:
            self.eraser = EraserSession(self.shared, eraser_dir, round_number=4)
        else:
            check=self.eraser.prepare_handoff()
            self.event('eraser_fresh_handoff_checked',**check)
        self.phase = 'eraser'
        self.event('eraser_prepared_from_post_marker_scene')
        self.eraser.execute()
        self.phase = 'final_review'
        self.shared.close_recording()
        self.report('awaiting_final_visual_assessment')

    def continue_eraser_before_motion(self):
        if (self.phase not in ('eraser','eraser_preparing') or self.eraser is None or
                self.eraser.phase!='initial' or self.eraser.rows or self.eraser.first_motion is not None):
            raise ValueError('Automatic restart is only available before any eraser action')
        self.eraser.prepare_handoff()
        self.phase='eraser'
        self.eraser.execute()
        self.phase='final_review'
        self.shared.close_recording()
        self.report('awaiting_final_visual_assessment')

    def report(self, status, error=None):
        final = getattr(self.eraser,'physical_final',self.eraser.latest) if self.eraser and self.eraser.phase=='final' else None
        report = dict(task='subtask_01_then_02', date=datetime.fromtimestamp(self.started,ZoneInfo('Asia/Shanghai')).isoformat(),
                      timezone='Asia/Shanghai', status=status, phase=self.phase,
                      started_unix=self.started, marker_restored_unix=self.marker_done,
                      recording=self.shared.closed, events=self.events, error=error,
                      upstream_model_calls=None, upstream_model_request_latency_s=None,
                      physical_contact_calibration_accepted=False,
                      order=['left_marker','right_eraser'], waist_commands_sent=0, head_commands_sent=0)
        if final:
            recording=self.shared.closed or {}
            first=recording.get('started_unix_s')
            report.update(final_restored_unix=final['ended_unix'],
                          first_action_to_final_s=final['ended_unix']-first if first else None,
                          initialization_to_final_s=final['ended_unix']-self.started,
                          marker_first_action_to_restore_s=self.marker_done-first if first else None,
                          handoff_to_eraser_dispatch_s=self.eraser.first_motion-self.marker_done,
                          eraser_dispatch_to_restore_s=final['ended_unix']-self.eraser.first_motion,
                          final_controller=final['observation']['state']['motion']['message'])
            from datetime import datetime as dt
            commands=[e for r in self.eraser.rows for e in r['episode']['events']
                      if e['kind']=='command_sent' and e['data'].get('action') not in ('resume_motion','stop_motion')]
            if commands:
                first_eraser=dt.fromisoformat(commands[0]['at']).timestamp()
                report.update(eraser_first_command_unix=first_eraser,
                    handoff_to_eraser_first_command_s=first_eraser-self.marker_done,
                    eraser_first_command_to_restore_s=final['ended_unix']-first_eraser)
            report.update(recording_complete=recording.get('recording_complete',False),
                          command_owner_sessions=1)
            positions=self.k.positions_from_state(final['observation']['state'])
            report['home_error_by_part_rad']={side:max(abs(positions[n]-self.initial_positions[n]) for n in self.k.names[side]) for side in ('left','right')}
            save(self.directory/'final.json',final)
        save(self.directory/'task_result.json',report)
        return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--autonomous',action='store_true')
    args=parser.parse_args()
    if not args.execute:parser.error('An authorized physical run requires --execute')
    directory=ROOT/'data'/datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S_subtasks_01_02_combined')
    directory.mkdir(parents=True,exist_ok=False)
    source=directory/'source';source.mkdir()
    manifest={}
    for path in (ROOT/'src/gpt_g1').glob('desk_*.py'):
        shutil.copy2(path,source/path.name)
        manifest[path.name]=hashlib.sha256(path.read_bytes()).hexdigest()
    save(source/'manifest.json',manifest)
    save(ROOT/'runs/g1_desk_pair_latest.json',{'directory':str(directory)})
    with ServiceClient(ROOT,directory/'native',backend='g1-control',rgbd=True,
                       depth_cameras=('head','hand_left','hand_right')) as client:
        session=PairSession(client,directory,autonomous=args.autonomous)
        try:
            for line in sys.stdin:
                command=json.loads(line)
                try:
                    kind=command['kind']
                    if kind=='close':break
                    if kind=='prepare':session.prepare(command['roi'])
                    elif kind=='execute':session.execute()
                    elif kind=='eraser_continue':
                        session.continue_eraser_before_motion()
                    elif kind=='marker':session.marker_action(command['command'])
                    elif kind=='raise_for_view':
                        dz=float(command['delta_z_m'])
                        if session.phase!='marker' or session.marker.phase not in ('precontact','needs_replan') or not .005<=dz<=.04:
                            raise ValueError('View recovery requires an empty precontact hand and a 5–40 mm raise')
                        if not 42<=session.marker.raw(session.marker.healthy_state())<=47:
                            raise ValueError('Open gripper state required for observation recovery')
                        session.marker.vertical('raised_observation_'+str(len(session.events)),dz)
                        session.marker.phase='precontact';session.marker.snapshot('raised_observation')
                    elif kind=='release_and_handoff':session.release_and_handoff()
                    elif kind=='handoff':session.handoff(command['assessment'])
                    elif kind=='snapshot':
                        session.marker.snapshot('agent_refresh') if session.phase in ('initial','marker','marker_final_review') else session.eraser.snapshot('agent_refresh','head')
                    elif kind=='finish':
                        if session.phase!='final_review' or 'both_objects_correct' not in command:
                            raise ValueError('Final visual assessment required')
                        final_state=session.client.call('observe_scene')['state']
                        positions=session.k.positions_from_state(final_state)
                        if final_state['motion']['message']['mode']!=0 or final_state['motion']['message']['error_code']:
                            raise ValueError('Final fault-free STOP required')
                        for name,old in session.initial_positions.items():
                            if abs(positions[name]-old)>(.005 if name in (*session.k.names['left'],*session.k.names['right']) else .003):
                                raise ValueError('Final initialization not restored: '+name)
                        session.eraser.recording=session.shared.closed
                        status='success' if command['both_objects_correct'] is True else 'completed_with_placement_deviation'
                        session.eraser.finish(status)
                        session.phase='completed';emit(session.report(status));break
                    else:raise ValueError('Unknown command')
                except Exception as exc:
                    session.event('agent_review_required',phase=session.phase,
                                  marker_phase=session.marker.phase,error=str(exc),traceback=traceback.format_exc())
                    session.report('needs_agent_review',error=str(exc))
        finally:
            if session.phase!='completed':
                # Preserve incomplete task state instead of claiming success.
                # Closing RPC transport alone is not a verified controller STOP.
                session.shared.close_recording()
                session.report('incomplete')
    emit({'control_owner_closed':True,'directory':str(directory)})


if __name__=='__main__':main()
