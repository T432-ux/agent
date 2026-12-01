import copy
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

from gpt_g1.desk_marker import ROOT,MarkerPlanner,read
from gpt_g1.desk_marker_checks import REFERENCE_RUN,BOXES,image,template_alignment,checkpoint_gate,final_placement_gate
from gpt_g1.desk_marker_continuous import ContinuousMarkerSession,main


class ContinuousMarkerTests(unittest.TestCase):
    def test_two_recorded_successful_grasps_pass_local_checks(self):
        for root in (REFERENCE_RUN,ROOT/'runs/g1_desk_marker_20261104_optimized_01/trial'):
            initial=read(root/'initial.json');planner=MarkerPlanner(initial['observation'],initial['images']['head'])
            for phase in BOXES:checkpoint_gate(phase,read(root/f'{phase}.json'),planner)
            final_placement_gate(initial,read(root/'final.json'))

    def test_empty_shifted_and_absent_marker_views_fail(self):
        for phase,box in BOXES.items():
            original=image(read(REFERENCE_RUN/f'{phase}.json'),'hand_left')
            template_alignment(original,original,box)
            for bad in (np.full_like(original,150),np.roll(original,14,axis=1)):
                with self.assertRaises(ValueError):template_alignment(bad,original,box)
            bad=original.copy();x0,y0,x1,y1=box;bad[y0-18:y1+18,x0-18:x1+18]=150
            with self.assertRaises(ValueError):template_alignment(bad,original,box)
        initial=read(REFERENCE_RUN/'initial.json')
        with self.assertRaises(ValueError):final_placement_gate(initial,initial)

    def test_gripper_and_pose_checks_cannot_be_replaced_by_matching_pixels(self):
        initial=read(REFERENCE_RUN/'initial.json');planner=MarkerPlanner(initial['observation'],initial['images']['head'])
        held=read(REFERENCE_RUN/'held.json')
        bad=copy.deepcopy(held);bad['observation']['state']['left']['message']['end_state'][0]['position']=120.
        with self.assertRaises(ValueError):checkpoint_gate('held',bad,planner)
        bad=copy.deepcopy(held);bad['poses']['left']['base_from_link'][2][3]+=.02
        with self.assertRaises(ValueError):checkpoint_gate('held',bad,planner)

    def test_no_automatic_recovery_of_unknown_tracking_or_unreleased_failures(self):
        result={'status':'failed','error':{'code':'stale_feedback','message':'Missing or stale arms feedback'},
                'stop':{'stop_confirmed':True},'last_completed_stage':'1_gripper'}
        self.assertTrue(ContinuousMarkerSession.recoverable_return(result))
        for key,value in [('status','running'),('stop',{'stop_confirmed':False}),('last_completed_stage',None),
            ('error',{'code':'tracking_error','message':'joint tracking failed'})]:
            bad=copy.deepcopy(result);bad[key]=value
            self.assertFalse(ContinuousMarkerSession.recoverable_return(bad))

    def test_checked_motion_budget_and_empty_hand_withdrawal(self):
        initial=read(REFERENCE_RUN/'initial.json')
        planner=MarkerPlanner(initial['observation'],initial['images']['head'],scurve=True)
        plans=planner.build()
        self.assertLess(sum(p['duration_s'] for p in plans.values()),100)
        self.assertLess(plans['return']['duration_s'],28)
        # The first return waypoint still lifts 4 cm before heading home.
        waypoint=plans['return']['steps'][1]['waypoints_rad'][0]
        lifted=planner.frame(waypoint)
        np.testing.assert_allclose(lifted[:3,3],planner.release[:3,3]+[0,0,.04],atol=.001)

    def test_completed_autostart_closes_without_waiting_for_console_input(self):
        class Client:
            def __init__(self,*args,**kwargs):pass
            def __enter__(self):return self
            def __exit__(self,*args):pass
        class Session:
            def __init__(self,*args):self.phase='initial';self.decisions=[]
            def drive(self):self.phase='completed'
        class NoInput:
            def readline(self):raise AssertionError('Completed task must not wait for console input')
        with tempfile.TemporaryDirectory() as temp,patch('gpt_g1.desk_marker_continuous.ROOT',Path(temp)),\
             patch('gpt_g1.desk_marker_continuous.ServiceClient',Client),\
             patch('gpt_g1.desk_marker_continuous.ContinuousMarkerSession',Session),\
             patch('sys.argv',['test','--execute','--auto-start']),patch('sys.stdin',NoInput()):
            main()


if __name__=='__main__':unittest.main()
