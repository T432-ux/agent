"""Persistent, supervised marker task with current-image adaptation.

Run with --execute only for an authorized physical task. Normal free-space
paths are prepared locally; the console returns compact visual checkpoints.
"""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
import uuid
from zoneinfo import ZoneInfo

import numpy as np

from .agent_client import ServiceClient
from .desk_marker import ROOT, MarkerPlanner, read, save


def emit(value):
    print(json.dumps(value,ensure_ascii=False),flush=True)


class PreMotionReplan(ValueError):
    """A checked plan was rejected before any actuator command was sent."""


class MarkerSession:
    expected={'initial':'approach','precontact':'grasp','held':'place','prerelease':'release','final':'finish'}

    def __init__(self, client, run, record_dir=None):
        self.client,self.run=client,Path(run)
        self.record_dir=Path(record_dir) if record_dir else None
        self.recording=None
        self.started=time.time()
        self.phase='initial'
        self.rows=[]
        self.decisions=[]
        self.planner=None
        self.initial=None
        self.latest=None
        self.snapshot('initial')

    def call(self, tool, arguments=None):
        start=time.time()
        monotonic_start=time.monotonic()
        row={'tool':tool,'started_unix':start,'ok':False,'interrupted':True}
        try:
            result=self.client.call(tool,arguments or {})
            row={'tool':tool,'started_unix':start,'started_monotonic_s':monotonic_start,
                 'elapsed_s':time.monotonic()-monotonic_start,'ok':True}
            return result
        except Exception as exc:
            row={'tool':tool,'started_unix':start,'started_monotonic_s':monotonic_start,
                 'elapsed_s':time.monotonic()-monotonic_start,'ok':False,'error':str(exc)}
            raise
        finally:
            with (self.run/'rpc_timing.jsonl').open('a') as log:
                log.write(json.dumps(row)+'\n')

    def snapshot(self, name):
        start=time.time()
        result={'started_unix':start,'observation':self.call('observe_scene'),'poses':{},'images':{}}
        for side in ('left','right'):
            result['poses'][side]=self.call('get_arm_pose',{'side':side})
        for camera in ('head','hand_left','hand_right'):
            result['images'][camera]=self.call('get_camera_frame',{'camera':camera})
        result['ended_unix']=time.time()
        save(self.run/f'{name}.json',result)
        if name=='initial':
            self.initial=result
        self.latest=result
        grip=result['observation']['state']['left']['message']['end_state'][0]
        checkpoint={'phase':self.phase,'snapshot':str(self.run/f'{name}.json'),
                    'images':{k:v['view_artifact'] for k,v in result['images'].items()},
                    'left_gripper_raw':grip['position'],'left_gripper_status':grip['status'],
                    'elapsed_since_launch_s':round(time.time()-self.started,2)}
        save(self.run/'checkpoint.json',checkpoint)
        emit(checkpoint)
        return result

    def batch(self, name, steps, *, fast, side='left', timing=None, expected_start_joints=None):
        start=time.time()
        phase_start=time.monotonic()
        observation=self.call('observe_scene')
        if expected_start_joints is not None:
            from .g1_feedback import arm_positions
            if np.max(np.abs(np.asarray(arm_positions(observation['state'], side))-expected_start_joints)) > .002:
                raise PreMotionReplan('Arm moved after local geometric checking; replan from current joints')
        plan=self.call('prepare_skill',{'skill_id':f'g1.sequence.{side}.v1',
                        'observation_id':observation['observation_id'],'steps':steps,
                        'constraints':{'allowed_parts':[f'{side}_arm',f'{side}_gripper'],
                                       'trajectory_timing':timing or ('bounded_subdivision' if fast else 'conservative'),
                                       'plan_ttl_s':30}})
        prepared=time.monotonic()
        save(self.run/f'{name}_plan.json',plan)
        # Recording health is reported independently. Do not spend a perception
        # deadline on a video RPC or gate checked motion on encoder availability.
        task=self.call('start_skill',{'plan_id':plan['plan_id'],'request_id':'desk_'+uuid.uuid4().hex})
        dispatched=time.monotonic()
        emit({'executing':name,'execution_id':task['execution_id'],
              'planned_motion_s':round(sum(a['path']['duration_s'] for a in plan['actions'] if a['path']),2)})
        result=self.client.wait_task(task['execution_id'],timeout_s=180)
        completed=time.monotonic()
        episode=self.call('export_episode',{'execution_id':task['execution_id']})
        row={'name':name,'started_unix':start,'ended_unix':time.time(),'result':result,'episode':episode,
             'rpc_phases_s':{'observe_and_prepare':prepared-phase_start,'dispatch':dispatched-prepared,
                             'wait_for_execution':completed-dispatched,'export':time.monotonic()-completed}}
        self.rows.append(row)
        save(self.run/f'{name}_execution.json',row)
        from .desk_timing import summarize_batches
        save(self.run/'execution_timing.json', summarize_batches(self.rows))
        if result['status']!='completed':
            if result.get('command_count') == 0 and (result.get('error') or {}).get('code') in ('visual_target_expired', 'stale_plan'):
                raise PreMotionReplan(f'{name} rejected before actuation: {result["error"]}')
            raise ValueError(f'{name} failed: {result.get("error")}')
        emit({'completed':name,'elapsed_s':round(row['ended_unix']-start,2)})

    def check_command(self, command):
        if command.get('tool')!=self.expected.get(self.phase) or command.get('visual_ok') is not True:
            raise ValueError(f'Expected {self.expected.get(self.phase)} with a current positive visual review at {self.phase}')
        if time.time()-self.latest['ended_unix']>60:
            raise ValueError('Visual checkpoint is stale; refresh before acting')

    def handle(self, command):
        if command.get('tool')=='refresh':
            self.snapshot(f'{self.phase}_refresh')
            return
        self.check_command(command)
        tool=command['tool']
        self.decisions.append({'tool':tool,'at_unix':time.time()})
        before=self.phase
        self.phase='executing'
        try:
            if tool=='approach':
                fresh=self.snapshot('start')
                self.planner=MarkerPlanner(fresh['observation'],fresh['images']['head'])
                started=time.time()
                self.planner.build()
                save(self.run/'localization.json',self.planner.report)
                save(self.run/'prepared_paths.json',self.planner.plans)
                emit({'prepared':True,'planning_s':round(time.time()-started,3),
                      'marker_delta_m':self.planner.report['marker_delta_m'],
                      'marker_yaw_delta_deg':self.planner.report['marker_yaw_delta_deg'],
                      'planned_path_seconds':{k:round(v['duration_s'],2) for k,v in self.planner.plans.items()}})
                if self.record_dir:
                    self.call('arm_video_recording', {'directory':str(self.record_dir.resolve()),
                        'task':'subtask_01_marker_left_arm', 'fps':15})
                self.batch('approach',self.planner.plans['approach']['steps'],fast=True)
                self.phase='precontact';self.snapshot('precontact')
            elif tool=='grasp':
                self.planner.refresh(self.call('observe_scene')['state'])
                self.batch('grasp',self.planner.plans['grasp']['steps'],fast=False,
                           expected_start_joints=self.planner.plans['grasp'].get('checked_start_joints'))
                self.phase='held';self.snapshot('held')
                raw=self.latest['observation']['state']['left']['message']['end_state'][0]['position']
                if raw >= 119.7:
                    self.phase='empty_grasp'
                    save(self.run/'checkpoint.json',{'phase':self.phase,'automatic_retry_allowed':False,
                         'snapshot':str(self.run/'held.json'),'reason':'Closed to empty-gripper range; visual correction required'})
                    emit({'phase':self.phase,'automatic_retry_allowed':False})
            elif tool=='place':
                state=self.call('observe_scene')['state']
                if state['left']['message']['end_state'][0]['position']>=119.7:
                    raise ValueError('Gripper no longer reports contact; do not transfer')
                q=self.planner.refresh(state)
                self.planner.plan_carry(q)
                self.batch('transport',self.planner.transport_steps(),fast=True)
                self.phase='prerelease';self.snapshot('prerelease')
            elif tool=='release':
                q=self.planner.refresh(self.call('observe_scene')['state'])
                self.planner.plan_return(q)
                self.batch('release_return',self.planner.plans['return']['steps'],fast=True)
                state=self.call('observe_scene')['state']
                origin=self.initial['observation']['state']['arms']['message']['position'][7:]
                actual=state['arms']['message']['position'][7:]
                if max(abs(a-b) for a,b in zip(origin,actual))>.002:
                    self.batch('restore_right',[{'kind':'joint_path','waypoints_rad':[origin],'timeout_s':5}],fast=True,side='right')
                self.phase='final';self.snapshot('final')
                if self.record_dir:
                    self.recording=self.call('stop_video_recording')
                    emit({'recording_stopped':not self.recording.get('shutdown_deferred',False),
                          'recording_complete':self.recording['recording_complete'],
                          'record_dir':str(self.record_dir),'duration_s':self.recording['duration_s']})
            elif tool=='finish':
                self.finish()
                self.phase='completed'
        except BaseException as exc:
            self.phase='needs_replan' if isinstance(exc, PreMotionReplan) else 'fault'
            save(self.run/'checkpoint.json',{'phase':self.phase,'previous':before,'tool':tool,
                 'error':str(exc),'automatic_retry_allowed':False})
            raise

    def finish(self):
        initial=self.initial['observation']['state'];final=self.latest['observation']['state']
        errors=np.array(final['arms']['message']['position'])-np.array(initial['arms']['message']['position'])
        if max(abs(errors))>.005 or final['motion']['message']['error_code']!=0:
            raise ValueError('Final joints/controller do not match initialization')
        for side in ('left','right'):
            if abs(final[side]['message']['end_state'][0]['position']-initial[side]['message']['end_state'][0]['position'])>1:
                raise ValueError('Final gripper differs from initialization')
        end=self.latest['ended_unix'];elapsed=end-self.initial['started_unix']
        occupied=sum(r['ended_unix']-r['started_unix'] for r in self.rows)
        report={'status':'success','assessment':'agent_visual_observation','task':'desk_subtask_1_marker',
                'completed_at':datetime.now(timezone.utc).isoformat(),'target':'收纳架顶部笔筒左侧小格',
                'current_image_localization':self.planner.report,'left_arm':True,
                'placement_image':self.latest['images']['head']['view_artifact'],
                'restore_max_joint_error_rad':float(max(abs(errors))),
                'timing':{'initial_state_to_final_s':elapsed,'launch_to_final_s':end-self.started,
                          'motion_batch_occupancy_s':occupied,'outside_batches_s':elapsed-occupied,
                          'within_four_minutes_from_initial_state':elapsed<=240,
                          'includes_prior_implementation_work':False},
                'checkpoint_decisions':self.decisions,'execution_batches':len(self.rows),
                'normal_paths_use_local_continuous_execution':True,'global_motion_limits_changed':False,
                'retiming':'opt-in Bernstein subdivision, 2% time margin',
                'independent_placement_detector_verified':False,
                'human_intervention_count_source':'Requires the corresponding operator/session log'}
        save(self.run/'task_result.json',report)
        if self.record_dir:
            report['recording']=self.recording
            report['recording_directory']=str(self.record_dir)
            report['timing']['first_action_to_final_s']=end-self.recording['started_unix_s']
            save(self.run/'task_result.json',report)
            save(self.record_dir/'task_result.json',report)
        emit({'completed':True,'timing':report['timing'],'report':str(self.run/'task_result.json')})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path)
    parser.add_argument('--record',action='store_true',help='Save a new dated trial and three videos under workspace/data')
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    if not args.execute:
        parser.error('Use --execute for an authorized supervised physical task')
    record_dir=None
    if args.record:
        record_dir=ROOT/'data'/(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S')+'_subtask_01_marker_'+uuid.uuid4().hex[:6])
        record_dir.mkdir(parents=True,exist_ok=False)
        args.run_dir=record_dir/'execution'
    if args.run_dir is None:
        parser.error('Provide --run-dir or --record')
    args.run_dir.mkdir(parents=True,exist_ok=False)
    with ServiceClient(ROOT,args.run_dir/'native',backend='g1-control') as client:
        session=MarkerSession(client,args.run_dir,record_dir)
        for line in sys.stdin:
            try:
                command=json.loads(line)
                if command.get('tool')=='close':
                    break
                session.handle(command)
                if session.phase=='completed':
                    break
            except Exception as exc:
                emit({'error':str(exc),'phase':session.phase})
    emit({'control_owner_closed':True})


if __name__=='__main__':
    main()
