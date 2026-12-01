"""Recorded intervention regression; no connection to robot hardware."""
import copy
import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch,Mock
import numpy as np

from gpt_g1.desk_eraser import ROOT, REFERENCE, EraserPlanner, arrays, locate, read
from gpt_g1.desk_eraser_task import EraserSession, poses_from_observation


class EraserRegression(unittest.TestCase):
    def test_start_check_tracks_the_selected_eraser_among_yellow_distractors(self):
        root=ROOT/'data/20261109_181550_subtasks_01_02_combined/subtask_02_eraser/execution'
        original=locate(read(root/'initial.json'),'head')
        snap=read(root/'before_start.json')
        with self.assertRaisesRegex(ValueError,'ambiguous'):locate(snap,'head')
        associated=locate(snap,'head',prior=original['center_base_m'])
        self.assertLess(np.linalg.norm(np.array(associated['center_base_m'])-original['center_base_m']),.004)

    @classmethod
    def setUpClass(cls):
        cls.live = read(ROOT/'runs/g1_eraser_round2_20261109/preflight.json')
        cls.planner = EraserPlanner(cls.live)

    def test_metric_measurement_rejects_unpaired_depth(self):
        bad = copy.deepcopy(self.live)
        bad['rgbd']['head']['source_pair_verified'] = False
        with self.assertRaises(ValueError):
            locate(bad, 'head')

    def test_offline_observation_cannot_be_claimed_live(self):
        with self.assertRaisesRegex(ValueError, 'expired'):
            arrays(self.live, 'head', live=True)

    def test_current_eraser_shift_is_measured(self):
        p = self.planner
        delta = np.array(p.source['center_base_m'])-p.old_head['center_base_m']
        self.assertGreater(delta[0], .020)
        self.assertLess(delta[0], .035)
        np.testing.assert_allclose(p.approach_goal[:3,3]-np.array(p.approved['poses']['right']['base_from_link'])[:3,3],
                                   delta+[0,0,.04])

    def test_user_approved_height_kept_and_pressed_height_rejected(self):
        p = self.planner
        approved_q = p.approved['poses']['right']['joint_positions_rad']
        loc = p.approved_loc
        checks = p.check(approved_q,[approved_q],approach=True,plane=loc['table_plane_base'],source=loc['center_base_m'])
        self.assertGreater(checks['tool_table_gap_m'], .020)
        low = read(REFERENCE/'continuation_142054/execution/oblique_final_grasp_descent.json')['poses']['right']['joint_positions_rad']
        with self.assertRaisesRegex(ValueError,'clearance'):
            p.check(approved_q,[low],approach=True,plane=loc['table_plane_base'],source=loc['center_base_m'])

    def test_inverted_camera_posture_rejected(self):
        p=self.planner
        bad=read(REFERENCE/'continuation_142054/execution/entry.json')['poses']['right']['joint_positions_rad']
        with self.assertRaises(ValueError):
            p.check(bad,[bad],approach=True)

    def test_held_eraser_distinguished_from_brown_book(self):
        snap=read(ROOT/'data/20261109_165727_subtask_02_eraser_right_round2/continuation_170003/execution/held_1_2.json')
        loc=locate(snap,'hand_right',held=True)
        self.assertLess(abs(loc['center_uv'][0]-485),5)
        self.assertGreater(loc['center_base_m'][2],.50)
        self.assertEqual(snap['observation']['state']['right']['message']['end_state'][0]['position'],120.)

    def test_book_outline_rejected_in_full_head_view(self):
        snap=read(ROOT/'data/20261109_171633_subtask_02_eraser_right_round3/execution/initial.json')
        loc=locate(snap,'head')
        self.assertLess(abs(loc['center_uv'][0]-721),5)
        self.assertGreater(loc['extent_m'][1],.006)

    def test_joint_and_fk_snapshot_share_one_observation(self):
        p=self.planner
        obs=self.live['observation']
        poses=poses_from_observation(obs,p.k)
        positions=p.k.positions_from_state(obs['state'])
        for side in ('left','right'):
            np.testing.assert_allclose(poses[side]['base_from_link'],p.k.forward(positions)[f'arm_{side}_link7'])
            self.assertEqual(poses[side]['observation_id'],obs['observation_id'])
            self.assertEqual(poses[side]['joint_positions_rad'],[positions[n] for n in p.k.names[side]])

    def test_settling_requires_two_consecutive_stable_intervals(self):
        session=EraserSession.__new__(EraserSession)
        session.planner=self.planner
        base=self.planner.positions.copy()
        values=[]
        for drift in (0.,.0001,.001,.0011,.0012):
            state=base.copy();state[self.planner.k.names['right'][4]]+=drift;values.append(state)
        with tempfile.TemporaryDirectory() as d:
            session.ex=Path(d)
            with patch.object(session,'call',return_value={'state':{}}) as rpc, \
                 patch.object(self.planner.k,'positions_from_state',side_effect=values), \
                 patch('gpt_g1.desk_eraser_task.time.sleep'):
                session.wait_still()
                self.assertEqual(rpc.call_count,5)

    def test_fast_candidate_rejection_still_checks_fallback(self):
        q=self.planner.home_q.tolist();target=q.copy();target[0]+=.01
        checked=[]
        def check(*args,**kw):
            checked.append(kw['timing'])
            if len(checked)==1:raise ValueError('obstacle on fastest curve')
            return {'duration_s':kw['curve'].duration_s,'timing':kw['timing']}
        with patch.object(self.planner,'check',side_effect=check):
            result=self.planner.plan(q,[target])
        self.assertEqual(len(checked),2)
        self.assertNotEqual(checked[0],checked[1])
        self.assertEqual(result['steps'][0]['trajectory_timing'],checked[1])

    def test_current_return_obstacle_uses_checked_raised_route(self):
        snap=read(ROOT/'data/20261109_171853_subtask_02_eraser_right_round3/execution/initial.json')
        planner=EraserPlanner(snap)
        route=planner.returning(planner.release_q)
        self.assertIn('raised_return_via_m',route)
        self.assertGreaterEqual(route['checks']['observed_obstacle_gap_m'],.012)
        self.assertGreaterEqual(route['checks']['camera_obstacle_gap_m'],.015)
        np.testing.assert_allclose(route['steps'][0]['waypoints_rad'][-1],planner.home_q)

    def test_handoff_refreshes_obstacles_and_checks_cached_approach(self):
        trial=ROOT/'data/20261109_181550_subtasks_01_02_combined'
        initial=read(trial/'subtask_01_marker/execution/initial.json')
        initial['rgbd']=read(trial/'preflight_rgbd.json')
        fresh=read(trial/'subtask_02_eraser/execution/initial.json')
        session=EraserSession.__new__(EraserSession)
        session.planner=EraserPlanner(initial);session.home_q=session.planner.home_q.copy()
        session.home_positions=dict(session.planner.positions)
        session.approach=session.planner.approach()
        session.phase='initial';session.rows=[];session.first_motion=None
        original_scene=session.planner.scene.copy()
        localization=locate(fresh,'head',prior=session.planner.source['center_base_m'])
        session.measure_start=Mock(return_value=(fresh,localization))
        with tempfile.TemporaryDirectory() as d:
            session.ex=Path(d)
            result=session.prepare_handoff()
        from gpt_g1.desk_eraser import observed_scene
        np.testing.assert_array_equal(session.planner.scene,observed_scene(fresh))
        self.assertFalse(np.array_equal(original_scene,session.planner.scene))
        self.assertTrue(result['current_scene_rechecked'])
        self.assertGreaterEqual(session.approach['checks']['camera_obstacle_gap_m'],.015)
        self.assertEqual(session.rows,[])

    def test_moved_eraser_is_retargeted_before_any_handoff_motion(self):
        session=EraserSession.__new__(EraserSession)
        session.phase='initial';session.rows=[];session.first_motion=None
        session.home_q=np.zeros(7);session.refresh_positions=Mock(return_value=np.zeros(7))
        old=np.array([.75,-.1,.47]);delta=np.array([.012,0.,0.])
        session.planner=Mock(source={'center_base_m':old.tolist()},approach_goal=np.eye(4),shelf_match_p80=.001)
        session.planner.approach.return_value={'checked_start_joints':[0.]*7,'steps':[]}
        session.measure_start=Mock(return_value=({}, {'center_base_m':(old+delta).tolist()}))
        with tempfile.TemporaryDirectory() as d:
            session.ex=Path(d);result=session.prepare_handoff()
        self.assertTrue(result['approach_retargeted'])
        np.testing.assert_allclose(session.planner.approach_goal[:3,3],delta)
        session.planner.approach.assert_called_once()
        self.assertEqual(session.rows,[])

    def test_startup_measurement_retries_never_dispatch(self):
        session=EraserSession.__new__(EraserSession)
        session.planner=Mock(source={'center_base_m':[.7,-.1,.47]})
        session.snapshot=Mock(return_value={});session.batch=Mock()
        with patch('gpt_g1.desk_eraser_task.locate',side_effect=ValueError('ambiguous')):
            with self.assertRaisesRegex(ValueError,'ambiguous'):session.measure_start('test')
        self.assertEqual(session.snapshot.call_count,3)
        session.batch.assert_not_called()


if __name__ == '__main__':
    unittest.main()
