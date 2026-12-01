import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from types import SimpleNamespace

import cv2
import numpy as np
from scipy import ndimage

from gpt_g1.desk_marker import ROOT,read
from gpt_g1.desk_marker_wrist import PROFILE,local_contrast,observe_marker
from gpt_g1.desk_marker_fast import FastMarkerSession,held_reference,measured_held_offset,HELD_REFERENCE
from gpt_g1.desk_marker_adaptive import NeedSceneReview
from gpt_g1.desk_pair_task import PairSession


class FastMarkerTests(unittest.TestCase):
    def test_faster_percentile_is_exact_for_real_and_random_pixels(self):
        rgb=cv2.cvtColor(cv2.imread(read(HELD_REFERENCE)['rgb_artifact']),cv2.COLOR_BGR2RGB)
        for image in (rgb,np.random.default_rng(12).integers(0,256,(480,848,3),dtype=np.uint8)):
            gray=cv2.cvtColor(image,cv2.COLOR_RGB2GRAY)[:375,285:590]
            expected=ndimage.percentile_filter(gray,75,size=(1,91)).astype(float)-gray
            np.testing.assert_array_equal(local_contrast(image)[:375,285:590],expected)

    def test_closed_gripper_shaft_uses_depth_without_dark_background_contrast(self):
        geometry=held_reference(read(PROFILE))
        self.assertGreater(geometry['measured_shaft_extent_m'],.035)
        self.assertGreater(geometry['extended_shaft_rows'],30)
        self.assertLess(geometry['depth_transverse_residual_m'],.005)

    def test_same_estimator_reference_has_no_spurious_translation(self):
        profile=read(PROFILE);geometry=held_reference(profile)
        axis=np.array(profile['link_from_camera'])[:3,:3]@geometry['axis_camera']
        delta,_=measured_held_offset(geometry,geometry,profile,axis)
        np.testing.assert_array_equal(delta,[0.,0.,0.])
        shifted=copy.deepcopy(geometry)
        shifted['object_center_camera_candidate_m']=(np.array(geometry['object_center_camera_candidate_m'])+
                                                      np.array(geometry['axis_camera'])*.01).tolist()
        delta,_=measured_held_offset(shifted,geometry,profile,axis)
        self.assertAlmostEqual(np.linalg.norm(delta),.01)
        shifted['object_center_camera_candidate_m']=(np.array(geometry['object_center_camera_candidate_m'])+
                                                      np.array(geometry['axis_camera'])*.04).tolist()
        with self.assertRaises(NeedSceneReview):measured_held_offset(shifted,geometry,profile,axis)

    def test_autonomous_grasp_error_does_not_replay_actuation(self):
        session=FastMarkerSession.__new__(FastMarkerSession);session.phase='precontact'
        session.grasp_with_recovery=Mock(side_effect=NeedSceneReview('Wrist observation expired'))
        with self.assertRaises(NeedSceneReview):session.run_autonomous()
        session.grasp_with_recovery.assert_called_once()

    def test_incomplete_approach_or_alignment_never_advances_to_grasp_on_resume(self):
        for failing_stage in ('approach','alignment'):
            with self.subTest(failing_stage=failing_stage):
                session=FastMarkerSession.__new__(FastMarkerSession)
                session.phase='planned';session.corrections=[]
                session.ensure_recording=Mock();session.healthy_state=Mock()
                session.planner=Mock(approach_start=np.zeros(7),plans={'approach':{'steps':[]}})
                session.planner.refresh.return_value=np.zeros(7)
                session.batch=Mock();session.align=Mock();session.snapshot=Mock()
                session.grasp_with_recovery=Mock()
                failing=session.batch if failing_stage=='approach' else session.align
                failing.side_effect=NeedSceneReview('new observation required')
                with self.assertRaises(NeedSceneReview):session.run_autonomous()
                with self.assertRaises(NeedSceneReview):session.run_autonomous()
                session.grasp_with_recovery.assert_not_called()
                session.batch.assert_called_once()

    def test_only_observation_staleness_gets_local_retry(self):
        session=FastMarkerSession.__new__(FastMarkerSession);session.autonomous_events=[]
        with tempfile.TemporaryDirectory() as d, patch('gpt_g1.desk_marker_fast.time.sleep'):
            session.run=Path(d);f=Mock(side_effect=[NeedSceneReview('Wrist observation expired'),5])
            self.assertEqual(session.transient_observation('test',f),5)
            f=Mock(side_effect=NeedSceneReview('upper-arm collision'))
            with self.assertRaises(NeedSceneReview):session.transient_observation('test',f)
            f.assert_called_once()

    def test_combined_autonomous_constructor_and_order(self):
        marker=Mock(initial={'observation':{'state':{}}})
        k=Mock();k.positions_from_state.return_value={}
        with tempfile.TemporaryDirectory() as d, \
             patch('gpt_g1.desk_pair_task.G1Kinematics',return_value=k), \
             patch('gpt_g1.desk_pair_task.FastMarkerSession',return_value=marker) as factory, \
             patch.object(PairSession,'preflight'):
            session=PairSession(Mock(),d,autonomous=True)
            factory.assert_called_once()
            events=[];session.phase='marker';session.shared.arm=Mock(side_effect=lambda:events.append('armed'))
            marker.run_autonomous.side_effect=lambda:events.append('marker')
            session.release_and_handoff=Mock(side_effect=lambda:events.append('handoff'))
            session.execute()
            self.assertEqual(events,['armed','marker','handoff'])


if __name__=='__main__':unittest.main()
