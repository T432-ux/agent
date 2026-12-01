"""Offline checks for image relocation and the supervised marker workflow."""
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import numpy as np

from gpt_g1.desk_marker import ROOT, MarkerPlanner, marker_region, read
from gpt_g1.desk_marker_task import MarkerSession


class MarkerTests(unittest.TestCase):
    def test_image_translation_changes_detected_center(self):
        def scene(x,y):
            image=np.full((600,960,3),200,dtype=np.uint8)
            image[y:y+110,x:x+12]=50
            return marker_region(image)
        a=scene(375,350);b=scene(382,355)
        np.testing.assert_allclose(np.array(b['center_uv'])-a['center_uv'],[7,5],atol=1e-8)
        np.testing.assert_allclose(a['axis_uv'],b['axis_uv'],atol=1e-8)

    def test_blank_and_ambiguous_scenes_are_rejected(self):
        image=np.full((600,960,3),200,dtype=np.uint8)
        with self.assertRaises(ValueError):marker_region(image)
        image[350:460,355:367]=40
        image[350:460,405:417]=40
        with self.assertRaises(ValueError):marker_region(image)

    def test_recorded_shift_replans_grasp_and_keeps_rack_target(self):
        scene=read(ROOT/'runs/g1_desk_marker_20261104_optimized_01/inspection.json')
        planner=MarkerPlanner(scene['observation'],scene['images']['head'])
        self.assertLess(planner.delta[0],-.004)
        self.assertGreater(planner.delta[1],.004)
        np.testing.assert_allclose(planner.rack_delta,[0,0,0],atol=1e-12)
        self.assertTrue(planner.report['uses_current_image'])
        self.assertFalse(planner.report['absolute_reference_joint_replay'])
        plans=planner.build()
        for name in ('approach','carry','return'):
            self.assertEqual(plans[name]['mode'],'balanced_continuous')
        self.assertLess(sum(p['duration_s'] for p in plans.values()),180)
        self.assertEqual(plans['clearance']['vertical_lift_m'],.04)
        np.testing.assert_allclose(plans['return']['steps'][-2]['waypoints_rad'][-1],planner.q0,atol=1e-12)

    def test_carry_clears_vertically_before_turning_from_measured_grasp(self):
        initial=read(ROOT/'runs/g1_desk_marker_20261104_optimized_01/trial/initial.json')
        held=read(ROOT/'runs/g1_desk_marker_20261104_optimized_01/trial/held.json')
        planner=MarkerPlanner(initial['observation'],initial['images']['head'])
        q=planner.refresh(held['observation']['state'])
        start=planner.frame(q)
        planner.plan_carry(q)
        lifted=planner.frame(planner.plans['clearance']['steps'][-1]['waypoints_rad'][-1])
        np.testing.assert_allclose(lifted[:3,3]-start[:3,3],[0,0,.04],atol=.001)
        np.testing.assert_allclose(lifted[:3,:3],start[:3,:3],atol=.002)

    def test_wrong_order_and_stale_visual_review_do_not_pass_gate(self):
        session=MarkerSession.__new__(MarkerSession)
        session.phase='held';session.latest={'ended_unix':time.time()}
        with self.assertRaises(ValueError):session.check_command({'tool':'release','visual_ok':True})
        with self.assertRaises(ValueError):session.check_command({'tool':'place','visual_ok':False})
        session.latest['ended_unix']-=61
        with self.assertRaises(ValueError):session.check_command({'tool':'place','visual_ok':True})

    def test_batch_does_not_poll_or_depend_on_video_health(self):
        with tempfile.TemporaryDirectory() as directory:
            session=MarkerSession.__new__(MarkerSession)
            session.run=Path(directory);session.record_dir=Path(directory);session.rows=[]
            called=[]
            def call(tool,arguments=None):
                called.append(tool)
                if tool=='observe_scene':return {'observation_id':'current'}
                if tool=='prepare_skill':return {'plan_id':'checked','actions':[{'path':None}]}
                if tool=='start_skill':return {'execution_id':'execution'}
                if tool=='export_episode':return {'events':[]}
                raise AssertionError('Unexpected blocking call: '+tool)
            session.call=call;session.client=Mock()
            session.client.wait_task.return_value={'status':'completed','command_count':1}
            session.batch('return',[{'kind':'gripper'}],fast=True)
            self.assertEqual(called,['observe_scene','prepare_skill','start_skill','export_episode'])
            self.assertEqual(session.rows[0]['result']['status'],'completed')


if __name__=='__main__':unittest.main()
