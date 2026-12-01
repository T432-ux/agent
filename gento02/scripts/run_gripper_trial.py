#!/usr/bin/env python3
"""RPent gripper empty-space small excursion/return with images and feedback."""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT.parent/'integrations/RPent'), str(ROOT), str(ROOT.parent/'src')]
os.environ.setdefault('GENTO_BRIDGE_TOKEN_FILE', str(ROOT/'.runtime/bridge-token'))
from rpent.robots.base import get_robot_spec, get_toolkit
from rpent.dashboard.events import NullDashboardEventSink


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--side', choices=['left','right'], required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    if not args.execute:
        parser.error('--execute required after inspecting empty gripper images')
    run = ROOT/'runs'/('gripper_'+uuid.uuid4().hex)
    out = ROOT/'observations/extension_20261112'/run.name
    out.mkdir(parents=True)
    spec = get_robot_spec('gento'); cli=argparse.ArgumentParser()
    cli.add_argument('--output-dir', default=str(run));spec.add_cli_args(cli,False)
    setup=cli.parse_args(['--gento-backend','gento-control']);config=spec.parse_config(setup)
    spec.prepare_memory(setup,config);sink=NullDashboardEventSink()
    daemons,kwargs=spec.init_runtime(setup,run,sink,None)
    toolkit=get_toolkit('gento',runtime_kwargs=kwargs,dashboard_events=sink,config=config)
    report={'at_utc':datetime.now(timezone.utc).isoformat(),'side':args.side,'stages':[]}
    try:
        before=toolkit.execute_tool('observe_scene',{})
        assert not before.is_error,before.data
        report['before']=before.data
        motor=before.data['state']['gripper_feedback'][args.side]['raw'][0]
        assert -.08<=motor<=.08, 'This trial starts with an open gripper near motor zero'
        for tag,target in [('before',None),('small_close',.95),('return_open',1.)]:
            row={'stage':tag}
            if target is not None:
                result=toolkit.execute_tool('set_gripper',{'side':args.side,'target_normalized':target,'duration_s':2.,'completion':'target'})
                row['result']=result.data
                report['stages'].append(row)
                if toolkit.last_task:
                    row['episode']=kwargs['client'].call('export_episode',{'execution_id':toolkit.last_task['execution_id']})
                assert not result.is_error,result.data
                assert result.data['gripper_goal_verified'] and not result.data['joint_goal_verified']
            else:
                report['stages'].append(row)
            image=toolkit.execute_tool('get_camera_frame',{'camera':'wrist_'+args.side})
            assert not image.is_error,image.data
            (out/(tag+'.jpg')).write_bytes(image.images[0])
            row['image']=image.data
            row['state']=toolkit.execute_tool('observe_scene',{}).data
        finish=toolkit.execute_tool('finish',{'status':'success','summary':'Measured small gripper excursion and return', 'assessment':'gripper_executor'})
        assert not finish.is_error,finish.data
        report['finish']=finish.data;report['ok']=True
    finally:
        toolkit.close()
        for d in daemons:d.stop()
        report['owned_process_exit_code']=kwargs['client'].process.poll()
        (out/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({'ok':report.get('ok',False),'report':str(out/'report.json')}))


if __name__=='__main__':
    main()
