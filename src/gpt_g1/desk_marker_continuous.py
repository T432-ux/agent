"""Locally checked continuous marker workflow with action-triggered recording."""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time
import uuid
from zoneinfo import ZoneInfo

import numpy as np

from .agent_client import ServiceClient
from .desk_marker import ROOT, MarkerPlanner, read, save
from .desk_marker_checks import checkpoint_gate, final_placement_gate
from .desk_marker_task import MarkerSession, emit


class ContinuousMarkerSession(MarkerSession):
    def __init__(self,client,run,record_dir):
        self.local_checks=[]
        self.recoveries=[]
        super().__init__(client,run,record_dir)

    def checkpoint(self,phase,reviewed=False):
        self.phase=phase
        try:
            first=self.snapshot(phase)
            if reviewed:
                result={'phase':phase,'assessment':'agent_review_of_current_images'}
            elif phase=='final':
                result=final_placement_gate(self.initial,first)
            else:
                checkpoint_gate(phase,first,self.planner)
                time.sleep(.10)
                second=self.snapshot(phase+'_verified')
                if first['images']['hand_left']['packet_identity']==second['images']['hand_left']['packet_identity']:
                    raise ValueError('Wrist camera did not advance across the local checkpoint')
                result=checkpoint_gate(phase,second,self.planner)
            self.local_checks.append(result)
            save(self.run/'local_visual_checks.json',self.local_checks)
            emit({'local_check_passed':phase,'assessment':result})
            return True
        except ValueError as exc:
            emit({'visual_review_required':phase,'reason':str(exc),'automatic_retry_allowed':False})
            save(self.run/'checkpoint.json',{'phase':phase,'visual_review_required':True,'reason':str(exc),
                 'images':{c:i['view_artifact'] for c,i in self.latest['images'].items()}})
            return False

    def run_batch(self,name,steps,timing='bounded_subdivision',side='left'):
        self.phase='executing'
        self.batch(name,steps,fast=True,timing=timing,side=side)

    @staticmethod
    def recoverable_return(result):
        return (result.get('status')=='failed' and result.get('error',{}).get('code')=='stale_feedback'
            and result.get('error',{}).get('message')=='Missing or stale arms feedback'
            and result.get('stop',{}).get('stop_confirmed') is True
            and result.get('last_completed_stage')=='1_gripper')

    def return_to_initial(self):
        q=self.planner.refresh(self.call('observe_scene')['state'])
        self.planner.plan_return(q)
        try:
            self.run_batch('release_return',self.planner.plans['return']['steps'],'scurve')
        except ValueError:
            failure=self.rows[-1]['result'] if self.rows else {}
            if self.recoveries or not self.recoverable_return(failure):raise
            # Only this known, confirmed STOP after a completed release permits
            # one recovery. Never retry a grasp or replay an unknown action.
            stable=[]
            for _ in range(7):
                state=self.call('observe_scene')['state']
                if state['motion']['message']['mode']!=0 or state['motion']['message']['error_code']!=0:
                    raise ValueError('Return recovery requires the expected fault-free STOP')
                if any(not 0<=state[k]['age_s']<.08 for k in ('arms','body','motion','left','waist')):
                    raise ValueError('Feedback has not stabilized after STOP')
                body=state['body']['message']
                if body['left_arm_estop'] or body['left_arm_error']!=0 or not body['left_arm_control']:
                    raise ValueError('Arm unavailable after STOP')
                if not 42<=state['left']['message']['end_state'][0]['position']<=47:
                    raise ValueError('Released gripper opening changed')
                stable.append(self.planner.refresh(state));time.sleep(.05)
            if np.max(np.ptp(stable,axis=0))>.002:raise ValueError('Arm is not stationary after STOP')
            route=self.planner.route([stable[-1],self.planner.q0],'return')
            self.recoveries.append({'failed_execution_id':failure['execution_id'],
                'reason':'stale_arms_feedback_after_release','stop_confirmed':True,'fresh_feedback_stable_s':.3,
                'new_current_state_return':route,'failed_sequence_replayed':False})
            save(self.run/'return_recovery.json',self.recoveries)
            self.run_batch('bounded_return_recovery',[{'kind':'resume_motion','timeout_s':4},*route['steps'],
                {'kind':'gripper','target_normalized':1.,'expected_raw':[119,121],'timeout_s':4}],'scurve')
        state=self.call('observe_scene')['state']
        origin=self.initial['observation']['state']['arms']['message']['position'][7:]
        actual=state['arms']['message']['position'][7:]
        if max(abs(a-b) for a,b in zip(origin,actual))>.002:
            self.run_batch('restore_right',[{'kind':'joint_path','waypoints_rad':[origin],'timeout_s':5}],side='right')
        self.phase='final'
        self.snapshot('final')
        self.recording=self.call('stop_video_recording')
        emit({'recording_stopped':not self.recording.get('shutdown_deferred',False),
              'duration_s':self.recording['duration_s'],
              'recording_complete':self.recording['recording_complete']})

    def drive(self,reviewed=False):
        entry=self.phase
        if self.phase=='initial':
            fresh=self.snapshot('start')
            self.planner=MarkerPlanner(fresh['observation'],fresh['images']['head'],scurve=True)
            self.planner.build()
            save(self.run/'localization.json',self.planner.report)
            save(self.run/'prepared_paths.json',self.planner.plans)
            emit({'prepared':True,'marker_delta_m':self.planner.report['marker_delta_m'],
                'planned_path_seconds':{n:round(p['duration_s'],2) for n,p in self.planner.plans.items()}})
            self.call('arm_video_recording',{'directory':str(self.record_dir.resolve()),'task':'subtask_01_marker_left_arm_continuous','fps':15})
            self.run_batch('approach',self.planner.plans['approach']['steps'],'scurve')
            self.phase='precontact'
        if self.phase=='precontact':
            if not self.checkpoint('precontact',reviewed and entry=='precontact'):return
            self.run_batch('grasp',self.planner.plans['grasp']['steps'])
            self.phase='held'
        if self.phase=='held':
            if not self.checkpoint('held',reviewed and entry=='held'):return
            q=self.planner.refresh(self.call('observe_scene')['state'])
            self.planner.plan_carry(q)
            self.run_batch('transport',self.planner.transport_steps())
            self.phase='prerelease'
        if self.phase=='prerelease':
            if not self.checkpoint('prerelease',reviewed and entry=='prerelease'):return
            self.return_to_initial()
        if self.phase=='final':
            # The videos have already stopped; final semantic assessment never
            # adds waiting time to the recorded manipulation.
            try:
                result=({'assessment':'agent_review_of_current_final_images'} if reviewed and entry=='final'
                        else final_placement_gate(self.initial,self.latest))
                self.local_checks.append(dict(result,phase='final'))
            except ValueError as exc:
                emit({'visual_review_required':'final','reason':str(exc)});return
            self.finish()
            self.phase='completed'

    def handle(self,command):
        if command.get('tool')=='refresh':
            self.snapshot(self.phase+'_refresh');return
        allowed=(command.get('tool')=='run' and self.phase=='initial') or (
            command.get('tool')=='continue' and self.phase in ('precontact','held','prerelease','final'))
        if not allowed or command.get('visual_ok') is not True:
            raise ValueError('Expected a current reviewed run/continue command at an idle visual checkpoint')
        if time.time()-self.latest['ended_unix']>60:raise ValueError('Refresh stale checkpoint first')
        self.decisions.append({'tool':command['tool'],'phase':self.phase,'at_unix':time.time()})
        try:self.drive(reviewed=command['tool']=='continue')
        except BaseException as exc:
            self.phase='fault'
            save(self.run/'checkpoint.json',{'phase':'fault','error':str(exc),'automatic_retry_allowed':False})
            raise

    def finish(self):
        super().finish()
        report=read(self.run/'task_result.json')
        report.update(local_visual_checks=self.local_checks,return_recoveries=self.recoveries,
            workflow='local_checkpoint_gates_with_continuous_local_execution',
            retiming='S-curve straight legs plus bounded subdivision for vertical contact paths',
            completed_without_fault=not self.recoveries)
        report['timing']['video_duration_s']=self.recording['duration_s']
        report['timing']['within_two_minutes_from_first_action']=self.recording['duration_s']<=120
        save(self.run/'task_result.json',report);save(self.record_dir/'task_result.json',report)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--execute',action='store_true')
    parser.add_argument('--auto-start',action='store_true',help='Start the user-authorized task after current-image planning, without a console wait')
    args=parser.parse_args()
    if not args.execute:parser.error('Use --execute for an authorized physical task')
    directory=ROOT/'data'/(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S')+'_subtask_01_marker_continuous_'+uuid.uuid4().hex[:6])
    run=directory/'execution';run.mkdir(parents=True,exist_ok=False)
    with ServiceClient(ROOT,run/'native',backend='g1-control') as client:
        session=ContinuousMarkerSession(client,run,directory)
        if args.auto_start:
            session.decisions.append({'tool':'authorized_automatic_start','at_unix':time.time()})
            try:session.drive()
            except Exception as exc:
                session.phase='fault'
                save(run/'checkpoint.json',{'phase':'fault','error':str(exc),'automatic_retry_allowed':False})
                emit({'error':str(exc),'phase':'fault'})
        while session.phase!='completed':
            line=sys.stdin.readline()
            if not line:break
            try:
                command=json.loads(line)
                if command.get('tool')=='close':break
                session.handle(command)
                if session.phase=='completed':break
            except Exception as exc:emit({'error':str(exc),'phase':session.phase})
    emit({'control_owner_closed':True})


if __name__=='__main__':main()
