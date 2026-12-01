"""Offline current-scene geometry, path choice and workflow regression checks."""
import json
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest.mock import Mock

import numpy as np

from gpt_g1.bread_task import ROOT, read, save
from gpt_g1.bread_scene import ScenePlanner, reviewed_surface, choose_route
from gpt_g1.bread_scene_task import SceneGate, SceneSession

RECORDED=ROOT/'runs/left_bread_green_box_20261029_randomized_1558'


class SceneTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.run=Path(temp.name)

    def copy_scene(self):
        for name in ('initial_state.json','initial_head.json','head_depth.npy'):
            shutil.copy2(RECORDED/name,self.run/name)

    def test_current_region_reproduces_contact_and_shorter_checked_routes(self):
        self.copy_scene()
        planner=ScenePlanner(self.run)
        plans,geometry=planner.prepare([135,420,275,545],[[203,550],[280,500]],[474,307],[473,242])
        old=read(RECORDED/'scene_geometry.json')
        np.testing.assert_allclose(geometry['contact_center'],old['contact_center'],atol=1e-12)
        np.testing.assert_array_equal(np.load(self.run/'bread_surface_points.npy'),np.load(RECORDED/'bread_surface_points.npy'))
        self.assertLess(geometry['approach_duration_s'],60)
        self.assertLess(geometry['carry_duration_s'],70)
        self.assertEqual(geometry['approach_route_mode'],'stop_at_waypoints')
        final_goal=plans['return_initial'][-2]['waypoints_rad'][-1]
        np.testing.assert_array_equal(final_goal,planner.q0)
        self.assertFalse(geometry['automatic_local_visual_servo'])
        self.assertFalse(geometry['installed_tcp_calibration_verified'])
        self.assertFalse(geometry['motion_limits_changed'])

    def test_shifted_object_region_changes_position_without_reference_trajectory(self):
        depth=np.full((120,160),500.,dtype=float)
        intrinsic={'fx':100.,'fy':100.,'ppx':80.,'ppy':60.}
        def estimate(x):
            rgb=np.full((120,160,3),160,dtype=np.uint8)
            rgb[40:80,x:x+40]=[180,120,60]
            return reviewed_surface(rgb,depth,[0,0,160,120],intrinsic,np.eye(4))[1].mean(axis=0)
        np.testing.assert_allclose(estimate(50)-estimate(30),[.1,0,0],atol=1e-12)

    def test_missing_depth_and_wrong_pixel_space_reject(self):
        rgb=np.full((80,80,3),[180,120,60],dtype=np.uint8)
        k={'fx':100.,'fy':100.,'ppx':40.,'ppy':40.}
        for depth,roi in [(np.zeros((80,80)),[0,0,80,80]),
                          (np.full((80,80),np.nan),[0,0,80,80]),
                          (np.ones((40,40))*500,[0,0,40,40]),
                          (np.ones((80,80))*500,[-1,0,80,80])]:
            with self.subTest(roi=roi),self.assertRaises(ValueError):
                reviewed_surface(rgb,depth,roi,k,np.eye(4))

    def test_head_reference_change_rejects_before_planning(self):
        self.copy_scene()
        state=read(self.run/'initial_state.json')
        state['result']['state']['head']['message']['motor_states'][0]['position']+=.02
        save(self.run/'initial_state.json',state)
        with self.assertRaisesRegex(ValueError,'Head or waist'):
            ScenePlanner(self.run)
        self.assertFalse((self.run/'approach_check_steps.json').exists())

    def test_far_scene_runs_ik_instead_of_rejecting_by_empirical_reach_bound(self):
        far=ROOT/'runs/left_bread_green_box_20261030_scene_v2_1057'
        for name in ('initial_state.json','initial_head.json','head_depth.npy'):
            shutil.copy2(far/name,self.run/name)
        planner=ScenePlanner(self.run)
        planner.solve=Mock(wraps=planner.solve)
        with self.assertRaisesRegex(ValueError,'No candidate grasp passed IK'):
            planner.prepare([182,275,290,369],[[235,395],[305,335]],[474,307],[473,242])
        self.assertGreater(planner.solve.call_count,0)
        reach=read(self.run/'reachability.json')
        self.assertGreater(reach['shoulder_to_contact_m'],reach['contact_distance_upper_bound_m'])
        self.assertTrue(reach['diagnostic_only'])
        self.assertFalse(reach['hardware_reach_boundary_verified'])
        self.assertTrue(read(self.run/'grasp_orientation_search.json'))
        self.assertFalse((self.run/'approach_check_steps.json').exists())

    def test_split_path_is_checked_independently_of_blended_path(self):
        points=np.array([[0.,0.],[1.,.1],[1.1,1.]])
        def straight(q,segment):
            delta=points[segment+1]-points[segment]
            rel=np.asarray(q)-points[segment]
            return abs(rel[0]*delta[1]-rel[1]*delta[0])<1e-8
        route=choose_route(points,straight)
        self.assertEqual(route['mode'],'stop_at_waypoints')
        self.assertEqual(len(route['steps']),2)
        with self.assertRaises(ValueError):
            choose_route(points,lambda q,s:False)

    def test_stage_reviews_and_single_empty_grasp_retry(self):
        gate=SceneGate()
        for command in ({'tool':'approach'},{'tool':'place','visual_ok':True}):
            with self.assertRaises(ValueError):gate.check(command)
        gate.phase='held'
        gate.check({'tool':'retry','visual_ok':False})
        with self.assertRaises(ValueError):gate.check({'tool':'retry','visual_ok':True})
        gate.phase='retry_held'
        with self.assertRaises(ValueError):gate.check({'tool':'retry','visual_ok':False})

    def test_unknown_execution_latches_closed(self):
        save(self.run/'precontact_state.json',{'started_unix':time.time(),'result':{'state':{}}})
        session=SceneSession(Mock(),Mock(),self.run,time.time())
        session.gate.phase='precontact'
        session.planner=Mock(prefix='',plans={'descend':[]})
        session.call=Mock(return_value={'state':{}})
        session.execute=Mock(side_effect=RuntimeError('lost transport'))
        with self.assertRaisesRegex(RuntimeError,'lost transport'):
            session.handle({'tool':'descend','visual_ok':True})
        self.assertEqual(session.gate.phase,'fault')
        with self.assertRaises(ValueError):session.handle({'tool':'descend','visual_ok':True})
        session.execute.assert_called_once()

    def test_stale_review_sends_no_commands(self):
        save(self.run/'precontact_state.json',{'started_unix':time.time()-100})
        session=SceneSession(Mock(),Mock(),self.run,time.time())
        session.gate.phase='precontact'
        session.execute=Mock()
        with self.assertRaisesRegex(ValueError,'older than 90'):
            session.handle({'tool':'descend','visual_ok':True})
        session.execute.assert_not_called()
        session.client.call.assert_not_called()


if __name__=='__main__':unittest.main()
