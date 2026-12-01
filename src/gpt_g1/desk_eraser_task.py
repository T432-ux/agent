"""One persistent command owner; autonomous local visual checks between chunks."""
from datetime import datetime
import hashlib
import json
from pathlib import Path
import sys
import time
import uuid
from zoneinfo import ZoneInfo

import numpy as np

from .agent_client import ServiceClient
from .desk_eraser import ROOT, REFERENCE, EraserPlanner, arrays, locate, read, save
from .g1_kinematics import G1Kinematics


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


class PreMotionReplan(ValueError):
    """Fresh state changed before prepare/start; no action has been sent."""


def poses_from_observation(observation, kinematics):
    positions=kinematics.positions_from_state(observation['state'])
    frames=kinematics.forward(positions)
    return {side:{'side':side,'frame':'base_link','controlled_link':f'arm_{side}_link7',
                  'base_from_link':frames[f'arm_{side}_link7'].tolist(),
                  'joint_positions_rad':[positions[n] for n in kinematics.names[side]],
                  'length_unit':'meter','joint_unit':'radian','pose_kind':'URDF_link_pose',
                  'observation_id':observation['observation_id']} for side in ('left','right')}


class EraserSession:
    def __init__(self, client, directory, initial_reference=None, resume_held=False, round_number=3):
        self.client, self.directory = client, Path(directory)
        self.round_number=round_number
        self.kinematics=G1Kinematics(ROOT/'assets/g1/model.urdf')
        self.ex = self.directory/'execution'; self.ex.mkdir(exist_ok=True)
        self.rows = []; self.phase = 'initial'; self.recording = None; self.video_armed=False
        self.started = time.time(); self.first_motion = None; self.held = False
        self.initial = self.snapshot('initial', 'head') if initial_reference is None else read(initial_reference)
        self.planner = EraserPlanner(self.initial)
        self.home_q = self.planner.home_q.copy()
        self.home_positions = dict(self.planner.positions)
        if np.max(abs(self.home_q-np.array(self.planner.old_home['poses']['right']['joint_positions_rad']))) > .01:
            raise ValueError('Current right arm is not the user-restored initialization')
        self.approach = self.computed('prepare_approach',self.planner.approach)
        save(self.ex/'approach_prepared.json', self.approach)
        # Prepare downstream route topology before any action; measured start
        # and held object are checked again at execution time.
        nominal = self.planner.approach_goal.copy(); nominal[2, 3] += .025
        nominal_q = self.planner.k.inverse(nominal, self.planner.positions, 'right', np.eye(4), seed=self.approach['steps'][0]['waypoints_rad'][-1])
        transfer = self.computed('prepare_transfer',self.planner.transfer,nominal_q)
        returning = self.computed('prepare_return',self.planner.returning,transfer['steps'][0]['waypoints_rad'][-1])
        self.prepared_return=returning
        save(self.ex/'transfer_prepared.json', transfer); save(self.ex/'return_prepared.json', returning)
        emit({'ready':True,'directory':str(self.directory),'no_motion_sent':True,
              'prepared_motion_seconds':{'approach':self.approach['checks']['duration_s'],
                                         'transfer':transfer['checks']['duration_s'],
                                         'return':returning['checks']['duration_s']},
              'source':self.planner.source,'shelf_depth_match_p80_m':self.planner.shelf_match_p80})
        if initial_reference is not None:
            self.phase = 'resume_held' if resume_held else 'resume_grasp'
            save(self.ex/'initial.json',self.initial)
            save(self.directory/'continuation.json',{'initial_reference':str(initial_reference),'reason':'resume from stopped oblique hover after settling check'})

    def call(self, name, arguments=None):
        start = time.monotonic()
        try:
            result = self.client.call(name, arguments or {})
            row = {'tool':name,'started_monotonic_s':start,'duration_s':time.monotonic()-start,'ok':True}
            return result
        except Exception as exc:
            row = {'tool':name,'started_monotonic_s':start,'duration_s':time.monotonic()-start,'ok':False,'error':str(exc)}
            raise
        finally:
            with (self.ex/'rpc_timing.jsonl').open('a') as log:
                log.write(json.dumps(row)+'\n')

    def snapshot(self, name, camera='hand_right'):
        result = {'started_unix':time.time(),'observation':self.call('observe_scene'),'poses':{},'rgbd':{}}
        # FK and joint angles belong to the same state sample, eliminating
        # the mismatch between three independent observation/pose RPCs.
        result['poses']=poses_from_observation(result['observation'],self.kinematics)
        if camera:
            result['rgbd'][camera] = self.call('get_rgbd_frame', {'camera':camera})
        result['ended_unix'] = time.time()
        save(self.ex/(name+'.json'), result)
        self.latest = result
        return result

    def computed(self, name, function, *args, **kwargs):
        start=time.monotonic()
        try:
            return function(*args,**kwargs)
        finally:
            with (self.ex/'compute_timing.jsonl').open('a') as log:
                log.write(json.dumps({'name':name,'start_monotonic_s':start,'end_monotonic_s':time.monotonic(),
                                      'duration_s':time.monotonic()-start})+'\n')

    def arm_recording(self):
        if not self.video_armed:
            self.call('arm_video_recording',{'directory':str(self.directory),
                      'task':f'subtask_02_eraser_right_round{self.round_number}','fps':15})
            self.video_armed=True

    def refresh_positions(self, snapshot):
        p = self.planner.k.positions_from_state(snapshot['observation']['state'])
        for n, value in self.home_positions.items():
            if n not in (*self.planner.k.names['right'], *self.planner.k.names['left']) and abs(p[n]-value) > .003:
                raise ValueError('Fixed waist/head reference changed')
        self.planner.positions = p
        return np.array(snapshot['poses']['right']['joint_positions_rad'])

    def batch(self, name, steps, q0=None):
        before = self.call('observe_scene')
        actual = self.planner.k.positions_from_state(before['state'])
        if q0 is not None and np.max(abs(np.array([actual[n] for n in self.planner.k.names['right']])-q0)) > .002:
            raise PreMotionReplan('Arm changed after path check')
        if not all(step['kind'] == 'stop_motion' for step in steps):
            for n in self.planner.positions:
                if n not in self.planner.k.names['right'] and abs(actual[n]-self.planner.positions[n]) > .003:
                    raise ValueError('Fixed scene changed after path check')
        start = time.time()
        plan = self.call('prepare_skill', {'skill_id':'g1.sequence.right.v1','observation_id':before['observation_id'],
                          'steps':steps,'constraints':{'allowed_parts':['right_arm','right_gripper'],
                          'trajectory_timing':'scurve','plan_ttl_s':30}})
        save(self.ex/(name+'_plan.json'), plan)
        task = self.call('start_skill', {'plan_id':plan['plan_id'],'request_id':'eraser2_'+uuid.uuid4().hex})
        emit({'executing':name,'planned_motion_s':sum(a['path']['duration_s'] for a in plan['actions'] if a['path'])})
        status = self.client.wait_task(task['execution_id'], timeout_s=180)
        episode = self.call('export_episode', {'execution_id':task['execution_id']})
        row = {'label':name,'started_unix':start,'ended_unix':time.time(),'status':status,'episode':episode}
        self.rows.append(row); save(self.ex/(name+'_execution.json'), row)
        emit({'completed':name,'status':status['status'],'elapsed_s':row['ended_unix']-start})
        if status['status'] != 'completed':
            raise ValueError(f'{name}: {status.get("error")}')

    def measured(self, name, *, held=False, prior=None):
        failure = None
        for i in range(3):
            try:
                snap = self.snapshot(name+f'_{i}')
                loc = locate(snap, 'hand_right', held=held, prior=prior, live=True)
                save(self.ex/(name+f'_{i}_measurement.json'), loc)
                return snap, loc
            except (ValueError, KeyError) as exc:
                failure = str(exc)
        raise ValueError('Three current visual measurements failed: '+str(failure))

    def wait_still(self):
        start=time.monotonic();consistent=0
        previous = self.planner.k.positions_from_state(self.call('observe_scene')['state'])
        for _ in range(12):
            time.sleep(.15)
            current = self.planner.k.positions_from_state(self.call('observe_scene')['state'])
            stable=max(abs(current[n]-previous[n]) for n in (*self.planner.k.names['right'],*self.planner.k.names['left'])) < .0004
            consistent=consistent+1 if stable else 0
            if consistent>=2:
                elapsed=time.monotonic()-start
                with (self.ex/'compute_timing.jsonl').open('a') as log:
                    log.write(json.dumps({'name':'wait_still','start_monotonic_s':start,'duration_s':elapsed})+'\n')
                return elapsed
            previous=current
        raise ValueError('Arm did not settle before geometric measurement')

    def measure_start(self, name):
        """Bounded read-only retries; no actuator call is made in this loop."""
        for attempt in range(3):
            snap=self.snapshot(f'{name}_{attempt}', 'head')
            try:
                loc=locate(snap,'head',live=True,prior=self.planner.source['center_base_m'])
                save(self.ex/f'{name}_{attempt}_measurement.json',loc)
                return snap,loc
            except ValueError:
                if attempt==2:raise

    def prepare_handoff(self):
        """Reuse prepared topology only after checking the post-marker scene."""
        if self.phase!='initial' or self.rows or self.first_motion is not None:
            raise ValueError('Handoff preparation requires no prior eraser dispatch')
        start=time.monotonic()
        snap,loc=self.measure_start('handoff')
        q=self.refresh_positions(snap)
        if np.max(abs(q-self.home_q))>.002:
            raise PreMotionReplan('Right arm not restored before handoff')
        self.planner.refresh_scene(snap,loc)
        delta=np.array(loc['center_base_m'])-self.planner.source['center_base_m']
        moved=np.linalg.norm(delta)>.004
        if moved:
            self.planner.approach_goal[:3,3]+=delta
            self.planner.source=loc
            self.approach=self.computed('handoff_retarget_approach',self.planner.approach)
        else:
            # Preserve the original source center as the next startup bound;
            # noisy successive samples must not accumulate accepted movement.
            self.approach=self.computed('handoff_recheck_approach',self.planner.plan,q,
                self.approach['steps'][0]['waypoints_rad'],approach=True,margin=.04)
        save(self.ex/'handoff_approach_checked.json',self.approach)
        result={'elapsed_s':time.monotonic()-start,'source_delta_m':delta.tolist(),
                'approach_retargeted':bool(moved),'current_scene_rechecked':True,
                'shelf_depth_match_p80_m':self.planner.shelf_match_p80,
                'snapshot':str(self.ex/'handoff_0.json')}
        save(self.ex/'handoff_check.json',result)
        emit({'handoff_checked':result})
        return result

    def grasp(self, attempt, replan=0):
        self.wait_still()
        tag=f'{attempt}_replan{replan}'
        snap, loc = self.measured(f'pregrasp_{tag}', prior=self.planner.source['center_base_m'])
        q = self.refresh_positions(snap)
        goal = self.planner.grasp_goal(snap, loc)
        route = self.planner.ik_route(q, [goal], 2)
        align = self.computed('grasp_alignment_check',self.planner.plan,q,route,approach=True,plane=loc['table_plane_base'],source=loc['center_base_m'])
        close_q = route[-1]; lift_goal = self.planner.wrist(close_q); lift_goal[2, 3] += .065
        lift_route = self.planner.ik_route(close_q, [lift_goal], 2)
        lift = self.computed('grasp_lift_check',self.planner.plan,close_q,lift_route,approach=True,plane=loc['table_plane_base'],source=loc['center_base_m'])
        save(self.ex/f'grasp_{tag}_checks.json', {'localization':loc,'approved_height_only':True,'align':align,'lift':lift})
        # A fresh independent frame after planning checks source stability.
        fresh, confirm = self.measured(f'pregrasp_confirm_{tag}', prior=loc['center_base_m'])
        if np.linalg.norm(np.array(confirm['center_base_m'])-loc['center_base_m']) > .004:
            if replan < 2:
                return self.grasp(attempt,replan+1)
            raise ValueError('Object moved through three grasp plans')
        if np.max(abs(np.array(fresh['poses']['right']['joint_positions_rad'])-q)) > .002:
            if replan < 2:
                return self.grasp(attempt,replan+1)
            raise ValueError('Grasp observation arm moved')
        align['steps'][0]['start_not_after_s'] = time.monotonic()+2
        try:
            self.batch(f'grasp_lift_{attempt}', [*align['steps'],{'kind':'gripper','target_normalized':1.,'timeout_s':4},*lift['steps']], q)
        except PreMotionReplan:
            if replan<2:
                return self.grasp(attempt,replan+1)
            raise
        try:
            self.wait_still()
            held_snap, held_loc = self.measured(f'held_{attempt}', held=True)
            center = np.array(held_loc['center_base_m']); plane = np.array(loc['table_plane_base'])
            height = float(center[2]-np.r_[center[:2],1]@plane)
            raw = held_snap['observation']['state']['right']['message']['end_state'][0]
            if height < .04 or raw['effort'] < 1.:
                raise ValueError('Lift height/gripper feedback do not support possession')
            _, profile, _, _, _, _ = arrays(held_snap, 'hand_right')
            local = (np.array(profile['link_from_camera'])@np.r_[held_loc['center_camera_m'],1])[:3]
            if np.linalg.norm(local-np.array([.01,.005,.16])) > .045:
                raise ValueError('Yellow object is outside the gripping volume')
            self.held = True
            cloud = np.array([local+[x,y,z] for x in (-.024,.024) for y in (-.024,.024) for z in (-.018,.018)])
            proof = {'held_local_center_m':local.tolist(),'height_above_table_m':height,'gripper':raw,
                     'raw_position_alone_not_possession_evidence':True,
                     'assessment':'current_visual_depth_and_gripper_feedback','independent_detector':False}
            save(self.ex/f'grasp_proof_{attempt}.json', proof)
            emit({'grasp_verified':True,'attempt':attempt,'height_m':height,'gripper_raw':raw['position']})
            return held_snap, cloud
        except ValueError as exc:
            save(self.ex/f'grasp_unconfirmed_{attempt}.json', {'error':str(exc)})
            emit({'grasp_verified':False,'attempt':attempt,'reason':str(exc),'next':'current_scene_reobserve'})
            self.phase = 'grasp_unconfirmed'
            return None

    def execute(self):
        if self.phase not in ('initial','resume_grasp','resume_held'):
            raise ValueError('Execute only once per session')
        if self.phase == 'resume_held':
            self.wait_still()
            snap, loc = self.measured('resume_held_proof',held=True)
            q=self.refresh_positions(snap)
            plane=self.planner.plane;center=np.array(loc['center_base_m'])
            raw=snap['observation']['state']['right']['message']['end_state'][0]
            if center[2]-np.r_[center[:2],1]@plane < .045 or raw['effort'] < 1.:
                raise ValueError('Current held-object proof insufficient')
            profile=read(ROOT/'assets/g1/calibration_20261105_factory_reuse/hand_right.json')
            local=(np.array(profile['link_from_camera'])@np.r_[loc['center_camera_m'],1])[:3]
            cloud=np.array([local+[x,y,z] for x in (-.024,.024) for y in (-.024,.024) for z in (-.018,.018)])
            self.held=True
            save(self.ex/'resumed_grasp_proof.json',{'measurement':loc,'gripper':raw,'raw_position_alone_not_possession_evidence':True})
            self.arm_recording()
            if self.first_motion is None:self.first_motion=time.time()
            if snap['observation']['state']['motion']['message']['mode']==0:
                self.batch('resume_with_verified_eraser',[{'kind':'resume_motion','timeout_s':4}],q)
            self.transfer_and_finish((snap,cloud))
            return
        resume_grasp = self.phase == 'resume_grasp'
        if resume_grasp:
            fresh=self.snapshot('before_start','hand_right')
        else:
            # Associate the just-planned object across frames. A second yellow
            # region must not replace or make ambiguous an already measured
            # eraser; the same 4 mm movement rejection still applies below.
            for attempt in range(3):
                fresh,now_loc=self.measure_start('before_start')
                if np.linalg.norm(np.array(now_loc['center_base_m'])-self.planner.source['center_base_m'])<=.004:
                    break
                if attempt==2:raise PreMotionReplan('Object moved through three startup plans')
                self.prepare_handoff()
        self.refresh_positions(fresh)
        save(self.ex/'before_start.json',fresh)
        self.arm_recording()
        self.phase = 'approach'
        if self.first_motion is None:self.first_motion = time.time()
        motion = fresh['observation']['state']['motion']['message']
        prefix = [{'kind':'resume_motion','timeout_s':4}] if motion['mode'] == 0 else []
        if resume_grasp:
            current_q = np.array(fresh['poses']['right']['joint_positions_rad'])
            if np.linalg.norm(self.planner.wrist(current_q)[:3,3]-self.planner.approach_goal[:3,3]) > .01:
                raise ValueError('Continuation is not at the checked oblique hover')
            if prefix:self.batch('resume_at_oblique_hover',prefix,current_q)
        else:
            self.batch('open_and_oblique_approach', [*prefix,{'kind':'gripper','target_normalized':.5,'expected_raw':[42,47],'timeout_s':4},*self.approach['steps']], self.home_q)
        self.phase = 'grasp'
        held = self.grasp(1)
        if held is None:
            # Do not blindly open a possibly held object. Only retry when a
            # current table observation identifies the eraser outside the jaws.
            retry_snap, retry_loc = self.measured('retry_table', prior=self.planner.source['center_base_m'])
            if retry_loc['object_height_m'] > .035:
                raise ValueError('Object support ambiguous; keep gripper unchanged')
            self.refresh_positions(retry_snap)
            self.batch('reopen_for_visual_retry', [{'kind':'gripper','target_normalized':.5,'expected_raw':[42,47],'timeout_s':4}])
            self.phase = 'grasp_retry'; held = self.grasp(2)
        if held is None:
            raise ValueError('Two grasp attempts unconfirmed; return control to agent')
        self.transfer_and_finish(held)

    def transfer_and_finish(self, held):
        held_snap, held_cloud = held
        q = self.refresh_positions(held_snap)
        transfer = self.computed('transfer_live',self.planner.transfer,q,held_cloud)
        save(self.ex/'transfer_live_checked.json', transfer)
        # Ensure possession survived planning before entering the rack.
        stable, stable_loc = self.measured('held_before_transfer', held=True)
        if np.linalg.norm(np.array(stable_loc['center_camera_m'])-np.array(locate(held_snap,'hand_right',held=True)['center_camera_m'])) > .006:
            raise ValueError('Held object moved inside gripper')
        self.phase = 'transfer'
        for replan in range(3):
            try:
                self.batch('continuous_transfer', transfer['steps'], q)
                break
            except PreMotionReplan:
                if replan==2:raise
                self.wait_still()
                fresh,loc=self.measured(f'transfer_replan_{replan}',held=True)
                if np.linalg.norm(np.array(loc['center_camera_m'])-stable_loc['center_camera_m'])>.006:
                    raise ValueError('Object shifted during transfer replanning')
                q=self.refresh_positions(fresh)
                transfer=self.computed('transfer_start_recheck',self.planner.plan,q,transfer['steps'][0]['waypoints_rad'],held_cloud=held_cloud)
                save(self.ex/f'transfer_replanned_{replan}.json',transfer)
        # One short wrist checkpoint at the shelf, then release and return in
        # one actuator sequence without a model round-trip between them.
        self.wait_still()
        shelf_snap, shelf_loc = self.measured('shelf_held', held=True)
        current_q = self.refresh_positions(shelf_snap)
        current_object = np.array(shelf_loc['center_base_m'])
        if not (.975 < current_object[0] < 1.065 and .025 < current_object[1] < .115 and .615 < current_object[2] < .69):
            raise ValueError('Held eraser is outside the approved shelf release region')
        # The previously checked return topology is retained, but its full
        # curve is checked from the new measured start and passive-arm state.
        try:
            returning = self.computed('return_start_recheck',self.planner.plan,current_q,
                                      self.prepared_return['steps'][0]['waypoints_rad'],margin=.06)
        except ValueError:
            # A newly placed object may invalidate a precomputed return.
            # Search the already-supported raised routes before dispatch.
            returning=self.computed('return_current_scene_replan',self.planner.returning,current_q)
        save(self.ex/'return_actual_checked.json', returning)
        self.phase = 'release_return'
        self.batch('release_and_immediate_return', [
            {'kind':'gripper','target_normalized':.85,'expected_raw':[99,103],'timeout_s':4},
            *returning['steps'],{'kind':'gripper','target_normalized':1.,'expected_raw':[119,121],'timeout_s':4},
            {'kind':'stop_motion'}], current_q)
        self.held = False; self.phase = 'final'
        final = self.snapshot('final', 'head')
        self.physical_final=final
        error = float(np.max(abs(np.array(final['poses']['right']['joint_positions_rad'])-self.home_q)))
        if error > .002 or final['observation']['state']['motion']['message']['mode'] != 0:
            raise ValueError('Final initialization/STOP not confirmed')
        self.recording = self.call('stop_video_recording')
        self.finish('awaiting_final_visual_assessment', final)
        emit({'final_snapshot':str(self.ex/'final.json'),'final_image':final['rgbd']['head']['rgb_artifact'],
              'home_error_max_rad':error,'stopped':True,'data_directory':str(self.directory)})

    def finish(self, status, final=None, error=None):
        final = final or getattr(self,'physical_final',self.latest)
        report = {'task':'subtask_02_eraser','round':self.round_number,'date':datetime.fromtimestamp(self.started,ZoneInfo('Asia/Shanghai')).date().isoformat(),'timezone':'Asia/Shanghai',
                  'status':status,'phase':self.phase,'started_unix':self.started,'ended_unix':time.time(),
                  'first_action_dispatch_unix':self.first_motion,
                  'first_action_dispatch_to_final_s':final['ended_unix']-self.first_motion if self.first_motion else None,
                  'initialization_to_final_s':final['ended_unix']-self.started,
                  'reference_attempt':str(REFERENCE),'uses_demonstrated_posture_memory':True,
                  'current_rgbd_localization':True,'rejected_lower_descent_reused':False,
                  'waist_commands_sent':0,'left_arm_commands_sent':0,'head_commands_sent':0,
                  'upstream_model_calls':None,'upstream_model_request_latency_s':None,
                  'physical_contact_calibration_accepted':False,'batches':self.rows,'recording':self.recording,'error':error,
                  'right_home_error_max_rad':float(np.max(abs(np.array(final['poses']['right']['joint_positions_rad'])-self.home_q))),
                  'passive_left_drift_max_rad':float(np.max(abs(np.array(final['poses']['left']['joint_positions_rad'])-
                                                               self.initial['poses']['left']['joint_positions_rad']))),
                  'final_controller':final['observation']['state']['motion']['message']}
        save(self.directory/'task_result.json', report)


def main():
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('--continue-from',type=Path)
    parser.add_argument('--resume-held',action='store_true')
    parser.add_argument('--round',type=int,default=3)
    parser.add_argument('--directory',type=Path,help='Explicit new trial directory, including a combined-task child')
    args=parser.parse_args()
    directory = (args.continue_from/datetime.now(ZoneInfo('Asia/Shanghai')).strftime('continuation_%H%M%S') if args.continue_from else
                 ROOT/'data'/(datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S')+f'_subtask_02_eraser_right_round{args.round}'))
    if args.directory:
        if args.continue_from:parser.error('Choose either --directory or --continue-from')
        directory=args.directory.resolve()
    directory.mkdir(); source = directory/'source'; source.mkdir()
    for name in ('desk_eraser.py','desk_eraser_task.py'):
        (source/name).write_bytes((ROOT/'src/gpt_g1'/name).read_bytes())
    save(source/'manifest.json',{f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in source.glob('*.py')})
    with ServiceClient(ROOT,directory/'execution/native',backend='g1-control',rgbd=True,depth_cameras=('head','hand_right')) as client:
        session = EraserSession(client, directory, args.continue_from/'execution/initial.json' if args.continue_from else None,args.resume_held,args.round)
        for line in sys.stdin:
            command = json.loads(line)
            try:
                if command['kind'] == 'execute':
                    session.execute()
                elif command['kind'] == 'snapshot':
                    snap=session.snapshot('agent_refresh',command.get('camera','hand_right'))
                    emit({'snapshot':str(session.ex/'agent_refresh.json'),'rgbd':snap['rgbd']})
                elif command['kind'] == 'checked_route':
                    snap=session.snapshot('before_agent_route',None)
                    q=session.refresh_positions(snap)
                    plan=session.planner.plan(q,command['waypoints_rad'],approach=command.get('approach',True),
                                              plane=command.get('table_plane_base'),margin=max(.020,command.get('margin_m',.020)))
                    save(session.ex/(command['label']+'_checks.json'),plan)
                    prefix=[{'kind':'resume_motion','timeout_s':4}] if snap['observation']['state']['motion']['message']['mode']==0 else []
                    session.batch(command['label'],[*prefix,*plan['steps']],q)
                    snap=session.snapshot(command['label'])
                    emit({'snapshot':str(session.ex/(command['label']+'.json')),'image':snap['rgbd']['hand_right']['rgb_artifact']})
                elif command['kind'] == 'gripper':
                    session.batch(command['label'],[{'kind':'gripper','target_normalized':command['target_normalized'],'timeout_s':4}])
                    session.snapshot(command['label'])
                elif command['kind'] == 'stop':
                    session.batch('agent_stop',[{'kind':'stop_motion'}])
                    session.snapshot('agent_stop',None)
                elif command['kind'] == 'continue':
                    # Explicit agent continuation keeps the same command owner
                    # and recording. It always reobserves, verifies and replans.
                    session.phase='resume_held' if command.get('held') else 'resume_grasp'
                    session.execute()
                elif command['kind'] == 'finish':
                    if session.phase != 'final':
                        raise ValueError('Physical task has not reached final state')
                    session.finish(command['status']); break
                else:
                    raise ValueError('Unknown command')
            except Exception as exc:
                emit({'agent_replan_required':True,'phase':session.phase,'error':str(exc),'directory':str(directory)})
                try:
                    session.batch('stop_on_exception_'+uuid.uuid4().hex[:6],[{'kind':'stop_motion'}])
                except Exception as stop_exc:
                    emit({'stop_error':str(stop_exc)})
                try:
                    session.snapshot('exception_final_state',None)
                except Exception:
                    pass
                session.finish('needs_agent_replanning',error=str(exc))
        if session.recording is None:
            try:
                session.recording=session.call('stop_video_recording')
                save(session.directory/'recording_shutdown.json',session.recording)
            except Exception as exc:
                emit({'recording_shutdown_error':str(exc)})


if __name__ == '__main__':
    main()
