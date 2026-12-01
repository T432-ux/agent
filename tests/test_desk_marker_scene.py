import copy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from gpt_g1.desk_marker import ROOT, marker_region, read, path
from gpt_g1.desk_marker_scene import SceneMarkerPlanner, locate_scene_marker
from gpt_g1.desk_marker_agent import AgentMarkerSession
from gpt_g1.g1_pair_clearance import UpperArmTorsoClearance


SCENE = ROOT/'data/20261105_134008_subtask_01_marker_continuous_a6d3cc/execution/start.json'
ROI = [320, 385, 455, 430]


class SceneMarkerTests(unittest.TestCase):
    def test_rotated_marker_is_separate_from_adjacent_stapler(self):
        snapshot = read(SCENE)
        rgb = np.asarray(Image.open(snapshot['images']['head']['view_artifact']).convert('RGB'))
        with self.assertRaises(ValueError):
            marker_region(rgb)
        marker = locate_scene_marker(rgb, ROI)
        self.assertEqual(marker['bbox'], [325, 394, 453, 421])
        self.assertGreater(abs(marker['axis_uv'][0]), .99)
        # Selecting the center must not truncate the component to this region.
        self.assertEqual(locate_scene_marker(rgb, [370, 399, 405, 415])['bbox'], marker['bbox'])

    def test_ambiguous_or_absent_objects_require_reobservation(self):
        rgb = np.full((600, 960, 3), 220, dtype=np.uint8)
        with self.assertRaises(ValueError):
            locate_scene_marker(rgb, [100, 100, 800, 550])
        rgb[370:382, 320:430] = 50
        rgb[410:422, 320:430] = 50
        with self.assertRaises(ValueError):
            locate_scene_marker(rgb, [300, 350, 450, 440])

    def test_unchecked_descent_is_not_bundled_with_observation_approach(self):
        fixture=ROOT/'runs/g1_desk_retry_20261106/restored_initial.json'
        if not fixture.exists():self.skipTest('Recorded forward-shifted scene unavailable')
        snapshot=read(fixture)
        planner=SceneMarkerPlanner(snapshot['observation'],snapshot['images']['head'],roi=[320,320,460,420])
        with self.assertRaises(ValueError):planner.build()
        plans=planner.build(allow_observation_approach=True)
        self.assertEqual(set(plans),{'approach','empty_retreat'})
        self.assertTrue(planner.report['descent_requires_fresh_wrist_measurement_and_path_check'])
        self.assertGreaterEqual(plans['approach']['checks'][0]['minimum_upper_arm_torso_separation_m'],.005)
        np.testing.assert_allclose(plans['empty_retreat']['steps'][-1]['waypoints_rad'][-1],planner.q0)

    def test_rotated_grasp_search_preserves_checks_and_initial_return(self):
        snapshot = read(SCENE)
        planner = SceneMarkerPlanner(snapshot['observation'], snapshot['images']['head'], roi=ROI)
        plans = planner.build()
        self.assertGreater(abs(planner.report['selected_grasp_yaw_deg']), 85)
        self.assertLess(abs(planner.report['selected_grasp_yaw_deg']), 95)
        self.assertTrue(any(r['status'] == 'rejected' for r in planner.report['candidate_search']))
        contact = planner.grasp[:3, :3]@planner.contact_local+planner.grasp[:3, 3]
        np.testing.assert_allclose(contact, planner.new_center, atol=1e-10)
        np.testing.assert_allclose(plans['return']['steps'][1]['waypoints_rad'][-1], planner.q0)
        # Replanning from the hover pose must still return to the original home.
        observation = copy.deepcopy(snapshot['observation'])
        hover = plans['approach']['steps'][1]['waypoints_rad'][-1]
        observation['state']['arms']['message']['position'][:7] = hover
        replanned = SceneMarkerPlanner(observation, snapshot['images']['head'], roi=ROI, home_joints=planner.q0)
        newplans = replanned.build()
        np.testing.assert_allclose(newplans['return']['steps'][1]['waypoints_rad'][-1], planner.q0)
        self.assertLess(newplans['approach']['duration_s'], 1)

    def test_controller_alert_pose_is_rejected_by_added_pair_geometry(self):
        snapshot = read(SCENE)
        planner = SceneMarkerPlanner(snapshot['observation'], snapshot['images']['head'], roi=ROI)
        clearance = UpperArmTorsoClearance(planner.k)
        collision = read(ROOT/'data/20261105_135358_subtask_01_marker_agent_7f93c5/execution/fault_refresh.json')
        frames = planner.k.forward(planner.k.positions_from_state(collision['observation']['state']))
        self.assertLess(clearance.minimum_gap(frames), 0)
        frames = planner.k.forward(planner.positions)
        self.assertGreater(clearance.minimum_gap(frames), .05)

    def test_measured_hover_regenerates_checked_descent_and_proof_lift(self):
        snapshot = read(SCENE)
        planner = SceneMarkerPlanner(snapshot['observation'], snapshot['images']['head'], roi=ROI)
        planner.build()
        state = copy.deepcopy(snapshot['observation']['state'])
        q = planner.plans['approach']['steps'][-1]['waypoints_rad'][-1]
        state['arms']['message']['position'][:7] = q
        contact = np.eye(4); contact[:3, 3] = planner.contact_local
        geometry = {'observed_surface_center_m': (planner.new_center+[0, 0, .012]).tolist(),
                    'table_plane_z_ax_by_c': planner.plane.tolist()}
        tool = {'link_to_contact': contact.tolist(), 'surface_to_contact_m': [0, 0, -.012]}
        plan = planner.retarget_grasp(geometry, state, tool)
        self.assertEqual(plan['source'], 'measured_after_alignment')
        np.testing.assert_allclose(plan['checked_start_joints'], q)
        down = planner.frame(plan['steps'][0]['waypoints_rad'][-1])
        up = planner.frame(plan['steps'][2]['waypoints_rad'][-1])
        np.testing.assert_allclose(up[:3, 3]-down[:3, 3], [0, 0, .03], atol=.001)
        self.assertEqual(plan['steps'][1]['expected_raw'], [115., 119.4])
        correction = planner.alignment_plan(state, [.003, 0, 0])
        corrected = planner.frame(correction['steps'][0]['waypoints_rad'][-1])
        np.testing.assert_allclose(corrected[:3, 3]-planner.frame(q)[:3, 3], [.003, 0, 0], atol=.001)
        for delta in ([0, 0, -.001], [.006, 0, 0]):
            with self.assertRaises(ValueError):
                planner.alignment_plan(state, delta)

    def test_table_and_torso_checks_share_one_forward_pass_per_sample(self):
        snapshot = read(SCENE)
        planner = SceneMarkerPlanner(snapshot['observation'], snapshot['images']['head'], roi=ROI)
        q = planner.q0.copy(); goal = q.copy(); goal[0] += .001
        curve = path([q, goal])
        with patch.object(planner.k, 'forward', wraps=planner.k.forward) as forward:
            checks = planner.check(curve, 'approach')
        self.assertEqual(forward.call_count, max(121, 40*len(curve.waypoints)))
        self.assertGreater(checks['minimum_upper_arm_torso_separation_m'], .005)

    def test_perception_failure_returns_to_agent_without_actuator_request(self):
        with tempfile.TemporaryDirectory() as directory:
            session = AgentMarkerSession.__new__(AgentMarkerSession)
            session.phase = 'initial'; session.replans = []; session.planner = None
            session.run = Path(directory); session.initial = read(SCENE)
            session.snapshot = lambda name: session.initial
            session.call = lambda *args: self.fail('Perception failure must not issue an actuator request')
            with patch('gpt_g1.desk_marker_agent.SceneMarkerPlanner', side_effect=ValueError('ambiguous image')):
                self.assertFalse(session.prepare_current(ROI))
            self.assertEqual(session.phase, 'needs_replan')
            self.assertEqual(len(session.replans), 1)


if __name__ == '__main__':
    unittest.main()
