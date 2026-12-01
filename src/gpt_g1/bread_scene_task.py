"""Persistent, visually supervised current-scene bread task; run with RPent Python."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time

import numpy as np

from .bread_task import ROOT, Session, capture_depth, emit, native_pixels, read, save
from .bread_scene import ScenePlanner


class SceneGate:
    expected = {'initial': 'approach', 'precontact': 'descend', 'grasp': 'grasp',
                'held': 'place', 'placed': 'return', 'final': 'finish',
                'retry_initial': 'approach', 'retry_precontact': 'descend',
                'retry_grasp': 'grasp', 'retry_held': 'place'}

    def __init__(self):
        self.phase = 'initial'

    def check(self, command):
        if self.phase == 'held' and command.get('tool') == 'retry' and command.get('visual_ok') is False:
            return
        if command.get('tool') != self.expected.get(self.phase) or command.get('visual_ok') is not True:
            raise ValueError(f'Expected {self.expected.get(self.phase)} with an actual positive visual review at {self.phase}')


class SceneSession(Session):
    def __init__(self, client, toolkit, run, started, task_started=None):
        super().__init__(client, toolkit, run, started)
        self.gate = SceneGate()
        self.planner = None
        self.retry_count = 0
        self.task_started = task_started

    def record(self, identifier, tool, arguments, operation):
        started=time.time()
        try:
            return super().record(identifier,tool,arguments,operation)
        except Exception as error:
            row={'call':{'id':identifier,'tool':tool,'arguments':arguments},'started_unix':started,
                 'elapsed_s':time.time()-started,'error':str(error),
                 'motion_outcome_unknown':tool=='run_steps'}
            with (self.run/'failed_calls.jsonl').open('a') as log:
                log.write(json.dumps(row,ensure_ascii=False)+'\n')
            raise

    def handle(self, command):
        self.gate.check(command)
        tool, before = command['tool'], self.gate.phase
        observed = read(self.run/f'{before}_state.json')
        if time.time()-observed['started_unix'] > 90:
            raise ValueError('Checkpoint observations are older than 90 seconds')
        if tool == 'finish':
            self.finish()
            self.gate.phase = 'completed'
            save(self.run/'checkpoint.json', {'checkpoint':'completed','report':str(self.run/'task_result.json')})
            return
        prefix = 'retry_' if before.startswith('retry_') else ''
        if tool == 'approach':
            observed = read(self.run/f'{before}_state.json')
            if time.time()-observed['started_unix'] > 90:
                raise ValueError('Current scene is older than 90 seconds; refresh observations before motion')
            convert = lambda uv: native_pixels(self.run, before, uv, command.get('pixel_space','native'))
            roi = command['bread_roi']
            if len(roi) != 4:
                raise ValueError('bread_roi requires x0,y0,x1,y1')
            roi = [*convert(roi[:2]), *convert(roi[2:])]
            start = time.monotonic()
            self.planner = ScenePlanner(self.run, prefix=prefix, observation=before,
                                         depth_dir=self.run/'retry_depth' if prefix else self.run)
            def planning():
                _, geometry = self.planner.prepare(roi, [convert(p) for p in command['table_uv']],
                                                    convert(command['box_uv']), convert(command['rim_uv']))
                return geometry
            geometry = self.record(f'{before}_planning','prepare_current_scene',command,planning)
            emit({'prepared_all_paths':True,'planning_s':round(time.monotonic()-start,3),
                  'contact_center':geometry['contact_center'],
                  'approach_motion_s':round(geometry['approach_duration_s'],2),
                  'carry_motion_s':round(geometry['carry_duration_s'],2),
                  'return_motion_s':round(geometry['return_duration_s'],2)})
        elif tool in ('descend', 'grasp', 'place', 'return'):
            # Always read current feedback immediately before generating a batch.
            state = self.call(f'{before}_planning_state', 'observe_scene')['state']
            self.planner.refresh(tool, state)
        if self.planner:
            prefix = self.planner.prefix
            self.plans = {prefix+name:steps for name,steps in self.planner.plans.items()}
        self.gate.phase = 'executing'
        try:
            if tool == 'retry':
                self.retry_count += 1
                if self.retry_count > 1:
                    raise ValueError('Only one visually confirmed empty-grasp retry is supported')
                self.plans['retry_reopen'] = [
                    {'kind':'cartesian_delta','delta_xyz_m':[0,0,.025]},
                    {'kind':'gripper','target_normalized':.15,'expected_raw':[8,11]}]
                save(self.run/'retry_reopen_steps.json', {'steps':self.plans['retry_reopen']})
                self.execute('retry_reopen')
                depth = self.run/'retry_depth'
                depth.mkdir(exist_ok=False)
                self.record('retry_depth_capture','capture_depth',{},lambda:capture_depth(depth))
                self.checkpoint('retry_initial')
            else:
                name, after = {'approach':('approach_check','precontact'),
                               'descend':('descend','grasp'), 'grasp':('grasp_lift','held'),
                               'place':('carry_place','placed'), 'return':('return_initial','final')}[tool]
                self.execute(prefix+name)
                self.checkpoint(prefix+after if prefix and after not in ('placed','final') else after)
        except BaseException:
            self.gate.phase = 'fault'
            save(self.run/'checkpoint.json', {'checkpoint':'fault','failed_command':tool,
                                             'automatic_retry_allowed':False})
            raise

    def finish(self):
        by = {row['call']['id']:row for row in self.rows}
        initial = by['initial_state']['result']['state']
        final = by['final_state']['result']['state']
        difference = np.array(final['arms']['message']['position'])-initial['arms']['message']['position']
        gripper = final['left']['message']['end_state'][0]
        if (max(abs(difference[:7])) > .005 or
                abs(gripper['position']-initial['left']['message']['end_state'][0]['position']) > 1 or
                final['motion']['message']['error_code'] != 0):
            raise ValueError('Final arm, gripper or controller state failed verification')
        actions = [row for row in self.rows if row['call']['tool']=='run_steps']
        names = {row['call']['id'].removeprefix('retry_') for row in actions}
        if (not {'approach_check','descend','grasp_lift','carry_place','return_initial'} <= names or
                any(row['result'].get('task',{}).get('status')!='completed' for row in actions)):
            raise ValueError('Required finite motion batches have not completed')
        end = by['final_state']['started_unix']+by['final_state']['elapsed_s']
        executor = sum(row['elapsed_s'] for row in actions)
        duration = end-by['initial_state']['started_unix']
        previous = read(ROOT/'runs/left_bread_green_box_20261029_randomized_1558/task_result.json')
        previous_duration = previous['initial_state_to_final_s']
        report = {'status':'completed','assessment':'agent_observation','entry':'gpt_g1.bread_scene_task',
                  'completed_at':datetime.fromtimestamp(end,timezone.utc).isoformat(),
                  'placement':{'visually_confirmed':True,'independent_detector_verified':False,
                               'final_head':by['final_head']['result']['view_artifact']},
                  'restore':{'left_arm_max_error_rad':float(max(abs(difference[:7]))),
                             'right_arm_max_error_rad':float(max(abs(difference[7:]))),
                             'left_gripper_raw':gripper['position'],'controller_error':0},
                  'timing':{'launch_to_final_s':end-self.started,'initial_state_to_final_s':duration,
                            'first_observation_to_motion_s':actions[0]['started_unix']-by['initial_state']['started_unix'],
                            'motion_batches_s':executor,'other_after_initial_s':duration-executor,
                            'within_7_minutes_from_launch':end-self.started<=420,
                            'task_clock_to_final_including_optimization_s':end-self.task_started if self.task_started else None,
                            'optimization_before_launch_s':self.started-self.task_started if self.task_started else None},
                  'comparison':{'previous_initial_state_to_final_s':previous_duration,
                                'saved_s':previous_duration-duration,
                                'reduction_percent':100*(previous_duration-duration)/previous_duration},
                  'grasp_attempts':1+self.retry_count,'motion_limits_changed':False,
                  'actions':[{'id':row['call']['id'],'elapsed_s':row['elapsed_s']} for row in actions],
                  'inter_batch_gaps':[{'after':a['call']['id'],'before':b['call']['id'],
                                      'seconds':b['started_unix']-a['started_unix']-a['elapsed_s']}
                                     for a,b in zip(actions,actions[1:])],
                  'limits':['Agent-reviewed RGB region and stage images; no automatic local visual servo.',
                            'Camera/depth/contact calibration remains empirical; sampled bounds are not full-scene collision certification.',
                            'One physical trial is not a random-position success-rate evaluation.']}
        self.call('finish','finish',{'status':'success','assessment':'agent_observation',
                                     'summary':'面包已放入绿色盒子，左臂及夹爪恢复本轮初始状态；以图像审核和实际关节反馈确认。'})
        save(self.run/'task_result.json',report)
        emit({'finished':True,'timing':report['timing'],'comparison':report['comparison'],
              'restore':report['restore'],'report':str(self.run/'task_result.json')})


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',type=Path,required=True)
    parser.add_argument('--task-start-unix',type=float)
    args=parser.parse_args()
    run=args.run_dir.resolve()
    run.mkdir(parents=True,exist_ok=False)
    started=time.time()
    save(run/'launch.json',{'started_unix':started,'task_start_unix':args.task_start_unix})
    sys.path.insert(0,str(ROOT/'integrations/RPent'))
    from .agent_client import ServiceClient
    from robots.g1.toolkit import G1Toolkit
    from rpent.dashboard.events import NullDashboardEventSink
    from rpent.memory import MemoryManager
    with ThreadPoolExecutor(max_workers=1) as pool:
        depth=pool.submit(capture_depth,run)
        client=ServiceClient(ROOT,run/'native',backend='g1-control',python=ROOT/'.venv/bin/python',cameras=True)
        toolkit=None
        try:
            toolkit=G1Toolkit(client=client,output_dir=run/'rpent',dashboard_events=NullDashboardEventSink(),
                              memory=MemoryManager(root=run/'rpent_memory'))
            session=SceneSession(client,toolkit,run,started,args.task_start_unix)
            depth.result()
            (run/'initial_head_depth.npy').write_bytes((run/'head_depth.npy').read_bytes())
            session.checkpoint('initial')
            for line in sys.stdin:
                try:
                    command=json.loads(line)
                    if command.get('tool')=='close':break
                    session.handle(command)
                    if session.gate.phase=='completed':break
                except Exception as error:
                    emit({'error':str(error),'checkpoint':session.gate.phase})
        finally:
            if toolkit is not None:toolkit.close()
            else:client.close()
            emit({'closed':True})


if __name__=='__main__':
    main()
