import copy
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np

from gpt_g1.desk_marker import ROOT, read
from gpt_g1.desk_marker_adaptive import AdaptiveMarkerSession, NeedSceneReview
from gpt_g1.desk_marker_task import PreMotionReplan
from gpt_g1.desk_marker_scene import SceneMarkerPlanner
from gpt_g1.desk_marker_wrist import observe_marker, correction_to_grasp_line, retained_between

TRIAL = ROOT/'data/20261105_165422_subtask_01_marker_rgbd_trial'


class RelativeWristTests(unittest.TestCase):
    def test_close_marker_uses_visible_shaft_beyond_upper_detection_band(self):
        packet=read(ROOT/'runs/g1_pair_20261109/near_contact_regression_packet.json')
        geometry=observe_marker(packet)
        self.assertGreaterEqual(geometry['measured_shaft_extent_m'],.035)
        self.assertGreater(geometry['extended_shaft_rows'],0)

    def test_close_shaft_extension_rejects_background_depth(self):
        packet=read(ROOT/'runs/g1_pair_20261109/near_contact_regression_packet.json')
        with tempfile.TemporaryDirectory() as d:
            depth=np.load(packet['depth_artifact']);depth[210:300]=3000
            path=Path(d)/'background.npy';np.save(path,depth)
            packet['depth_artifact']=str(path)
            with self.assertRaisesRegex(ValueError,'Too little marker'):
                observe_marker(packet)

    def test_recorded_failure_has_cross_axis_error_without_midpoint_command(self):
        packet=read(TRIAL/'execution/precontact_rgbd.json')['hand_left']
        snapshot=read(TRIAL/'execution/precontact.json')
        geometry=observe_marker(packet)
        pose=np.array(snapshot['poses']['left']['base_from_link'])
        correction=correction_to_grasp_line(geometry,pose,.08)
        self.assertGreater(correction['cross_axis_error_m'],.010)
        self.assertLess(correction['proposed_delta_xyz_m'][0],-.0048)
        self.assertLess(abs(correction['proposed_delta_xyz_m'][1]),.001)
        self.assertEqual(correction['proposed_delta_xyz_m'][2],0)
        self.assertFalse(geometry['absolute_camera_tcp_accuracy_verified'])
        failed=read(TRIAL/'continuation_170434/execution/held_rgbd.json')['hand_left']
        self.assertGreater(observe_marker(failed)['depth_support'],70)

    def test_stream_mismatch_and_duplicate_holding_frames_rejected(self):
        packet=read(TRIAL/'execution/precontact_rgbd.json')['hand_left']
        for field in ('depth_scale_verified','rgb_depth_registered'):
            bad=copy.deepcopy(packet);bad['stream_geometry'][field]=False
            with self.assertRaises(ValueError):observe_marker(bad)
        with self.assertRaises(ValueError):retained_between(packet,packet)

    def test_feature_depth_motion_distinguishes_retention_from_slip(self):
        before=read(TRIAL/'continuation_170434/execution/held_rgbd.json')['hand_left']
        after=copy.deepcopy(before);after['rgb']['packet_identity'][0]+=1
        self.assertTrue(retained_between(before,after)['retained'])
        with tempfile.TemporaryDirectory() as directory:
            im=cv2.imread(before['rgb_artifact']);depth=np.load(before['depth_artifact'])
            shifted=cv2.warpAffine(im,np.float32([[1,0,0],[0,1,18]]),(848,480))
            moved=cv2.warpAffine(depth,np.float32([[1,0,0],[0,1,18]]),(848,480),flags=cv2.INTER_NEAREST)
            moved[moved>0]+=150
            rgb_path=Path(directory)/'shifted.png';depth_path=Path(directory)/'shifted.npy'
            cv2.imwrite(str(rgb_path),shifted);np.save(depth_path,moved)
            after.update(rgb_artifact=str(rgb_path),depth_artifact=str(depth_path))
            self.assertFalse(retained_between(before,after)['retained'])


class AdaptiveRecoveryTests(unittest.TestCase):
    def test_final_return_trims_right_arm_before_stopping_recording(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession);events=[]
        state={'arms':{'message':{'position':[0.]*14}}}
        drift=copy.deepcopy(state);drift['arms']['message']['position'][12]=.006
        session.initial={'observation':{'state':state}}
        session.contact_stable=lambda:(True,[117.]*3)
        session.healthy_state=Mock(side_effect=[state,drift])
        session.planner=SimpleNamespace(refresh=lambda _:np.zeros(7),frame=lambda _:np.eye(4),
            plans={'return':{'steps':[{'kind':'joint_path'}]}},plan_return=lambda _:None)
        session.batch=lambda name,*args,**kwargs:events.append(name)
        session.snapshot=lambda name:events.append(name)
        session.call=lambda name:events.append(name)
        with tempfile.TemporaryDirectory() as directory:
            session.run=Path(directory);session.lower_release_return(0.)
        self.assertEqual(events,['place_release_return','restore_right','final','stop_video_recording'])

    def test_observation_descent_never_opens_the_gripper(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession);session.rows=[]
        session.contact_stable=lambda:(True,[117.]*3);session.healthy_state=lambda:{}
        session.vertical_plan=lambda *args,**kwargs:{'steps':[{'kind':'joint_path'}],'checked_start_joints':[0.]*7}
        session.batch=Mock();session.snapshot=Mock()
        with tempfile.TemporaryDirectory() as directory:
            session.run=Path(directory);session.lower_target_observe(-.02)
        sent=session.batch.call_args.args[1]
        self.assertEqual([step['kind'] for step in sent],['joint_path'])
        self.assertEqual(session.phase,'target_hover')
        with self.assertRaises(NeedSceneReview):session.lower_target_observe(-.1)

    def test_live_failed_transfer_has_an_alternative_checked_elbow_branch(self):
        base=ROOT/'data/20261106_112729_subtask_01_marker_adaptive/execution'
        initial=read(base/'initial.json');loc=read(base/'localization.json');held=read(base/'held_1.json')
        planner=SceneMarkerPlanner(initial['observation'],initial['images']['head'],roi=loc['agent_object_roi'])
        planner.held_half_length_m=.13;planner.horizontal[:3,3]-=planner.delta
        planner.grasp=np.array(read(base/'grasp_1_checked_path.json')['target'])
        planner.plan_carry(planner.refresh(held['observation']['state']),hover_only=True,hover_height_m=.10)
        self.assertTrue(planner.report['placement_hover_rejected_paths'])
        self.assertGreaterEqual(planner.plans['carry']['checks'][0]['minimum_upper_arm_torso_separation_m'],.005)
        end=np.array(planner.plans['carry']['steps'][-1]['waypoints_rad'][-1])
        np.testing.assert_allclose(planner.frame(end)[:3,3],planner.release[:3,3]+[0,0,.10],atol=.0007)
        self.assertNotIn('lower',planner.plans)

    def test_missing_depth_is_reported_before_planning_or_moving(self):
        from gpt_g1.agent_contracts import AgentError
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.phase='initial';session.snapshot=Mock()
        session.call=Mock(side_effect=[{},AgentError('missing_rgbd','no pair')])
        with tempfile.TemporaryDirectory() as directory:
            session.run=Path(directory)
            with self.assertRaisesRegex(NeedSceneReview,'before motion'):session.prepare_scene([1,2,3,4])
            session.snapshot.assert_not_called()
            self.assertEqual([c.args[0] for c in session.call.call_args_list],['rgbd_status','get_rgbd_frame'])

    def test_open_hand_return_does_not_override_a_held_phase(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.phase='held';session.healthy_state=lambda:{'left':{'message':{'end_state':[{'position':44.}]}}}
        with self.assertRaises(NeedSceneReview):session.return_empty(reviewed_open_hand=True)

    def test_pick_continues_to_local_grasp_but_ambiguity_returns_to_agent(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.phase='planned';session.latest={'ended_unix':time.time()};session.decisions=[]
        session.approach=Mock();session.grasp_with_recovery=Mock()
        session.handle({'tool':'pick','visual_ok':True})
        session.approach.assert_called_once();session.grasp_with_recovery.assert_called_once()
        session.approach=Mock(side_effect=NeedSceneReview('target became occluded'))
        session.grasp_with_recovery.reset_mock()
        with self.assertRaises(NeedSceneReview):session.handle({'tool':'pick','visual_ok':True})
        session.grasp_with_recovery.assert_not_called()

    def test_expired_zero_command_proposal_reobserves_without_replaying_faults(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.corrections=[];session.rows=[];session.target_z=0.;session.profile={};session.anchor=None
        pose=np.eye(4);pose[2,3]=.08
        def row(identity):return {'pose':pose.tolist(),'geometry':{'frame_identity':[identity],
            'center_source':'partial_line_only'},'state':{},'packet':{'captured_monotonic_s':time.monotonic()}}
        session.planner=SimpleNamespace(positions={},q=lambda _:np.zeros(7),refresh=lambda _:np.zeros(7),
            alignment_plan=lambda *args:{'steps':[{'kind':'joint_path'}]})
        errors=[{'cross_axis_error_m':.004,'proposed_delta_xyz_m':[.004,0,0]}]*2
        errors+=[{'cross_axis_error_m':.001}]*2
        session.observe_wrist=Mock(side_effect=[row(i) for i in range(4)])
        session.batch=Mock(side_effect=PreMotionReplan('expired with zero commands'))
        with patch('gpt_g1.desk_marker_adaptive.correction_to_grasp_line',side_effect=errors),\
             patch('gpt_g1.desk_marker_adaptive.time.sleep'):
            session.align()
        self.assertEqual(session.batch.call_count,1)
        self.assertEqual(session.observe_wrist.call_count,4)
        self.assertEqual(session.corrections,[])
        session.observe_wrist=Mock(side_effect=[row(4),row(5)])
        session.batch=Mock(side_effect=ValueError('unknown actuator failure'))
        with patch('gpt_g1.desk_marker_adaptive.correction_to_grasp_line',side_effect=errors[:2]):
            with self.assertRaises(ValueError):session.align()
        self.assertEqual(session.observe_wrist.call_count,2)

    def test_initial_return_is_not_sufficient_to_declare_target_success(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        for assessment in (None,{}, {'observed_compartment':'top_right_small_cell',
                                    'target_definition':'user_photo_02_step_01_pen'}):
            with self.assertRaises(NeedSceneReview):session.write_result(True,target_assessment=assessment)

    def test_empty_grasp_reobserves_and_retries_but_fault_never_replays(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.attempts=[];calls=[]
        def grasp():
            calls.append('grasp');session.attempts.append({})
            return len(session.attempts)==2
        session.one_grasp=grasp
        session.recover_grasp=lambda:calls.append('retreat_open_reobserve')
        self.assertTrue(session.grasp_with_recovery())
        self.assertEqual(calls,['grasp','retreat_open_reobserve','grasp'])
        session.attempts=[];session.one_grasp=Mock(side_effect=RuntimeError('actuator outcome unknown'))
        session.recover_grasp=Mock()
        with self.assertRaises(RuntimeError):session.grasp_with_recovery()
        session.recover_grasp.assert_not_called()

    def test_three_attempts_return_to_agent_with_session_intact(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.attempts=[];session.recording=None;session.phase='recoverable_grasp'
        def grasp():session.attempts.append({});return False
        session.one_grasp=grasp;session.recover_grasp=Mock();session.call=Mock()
        with self.assertRaises(NeedSceneReview):session.grasp_with_recovery()
        self.assertEqual(len(session.attempts),3)
        self.assertEqual(session.recover_grasp.call_count,2)
        session.call.assert_not_called()  # No stop-video or session-close call.

    def test_alignment_requires_two_distinct_frames(self):
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
        session.corrections=[];session.target_z=0.;session.profile={};session.anchor=None
        pose=np.eye(4);pose[2,3]=.08
        def row(identity):return {'pose':pose.tolist(),'geometry':{'frame_identity':[identity],
            'center_source':'partial_line_only'},'state':{}}
        session.observe_wrist=Mock(side_effect=[row(1),row(1),row(2)])
        with patch('gpt_g1.desk_marker_adaptive.correction_to_grasp_line',return_value={'cross_axis_error_m':.001}),\
             patch('gpt_g1.desk_marker_adaptive.time.sleep'):
            session.align()
        self.assertEqual(session.observe_wrist.call_count,3)

    def test_actual_start_descent_and_proof_lift_retain_geometry_checks(self):
        snapshot=read(ROOT/'runs/g1_marker_adaptive_20261105/current_initial/snapshot.json')
        planner=SceneMarkerPlanner(snapshot['observation'],snapshot['images']['head'],roi=[320,365,460,425])
        planner.build()
        state=copy.deepcopy(snapshot['observation']['state'])
        q=planner.plans['approach']['steps'][-1]['waypoints_rad'][-1]
        state['arms']['message']['position'][:7]=q
        adjustment=planner.alignment_plan(state,[-.001,0,0])
        q=adjustment['steps'][0]['waypoints_rad'][-1]
        state['arms']['message']['position'][:7]=q
        session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession);session.planner=planner
        actual=planner.frame(q)
        descent=session.vertical_plan(state,planner.grasp[2,3]-actual[2,3])
        np.testing.assert_allclose(descent['checked_start_joints'],q)
        self.assertGreaterEqual(descent['check']['minimum_upper_arm_torso_separation_m'],.005)
        state['arms']['message']['position'][:7]=descent['steps'][0]['waypoints_rad'][-1]
        lift=session.vertical_plan(state,.02,phase='proof_lift',held=True)
        self.assertGreater(lift['check']['duration_s'],0)
        with self.assertRaises(NeedSceneReview):session.vertical_plan(state,-.02)

    def test_axial_placement_compensation_is_bounded_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            session=AdaptiveMarkerSession.__new__(AdaptiveMarkerSession)
            session.run=Path(directory);session.held_offset=None
            session.profile={'link_from_camera':np.eye(4).tolist()}
            reference=np.array([.01262410,.02022473,.16805802]);point=reference+[0,.015,0]
            session.anchor={'geometry':{'object_center_camera_candidate_m':point.tolist()},'pose':np.eye(4).tolist()}
            session.nominal_contact=np.zeros(3);session.reference_release=np.eye(4);session.reference_horizontal=np.eye(4)
            session.planner=SimpleNamespace(grasp=np.eye(4),pen_axis_local=np.array([0.,1.,0.]))
            session.observe_wrist=lambda label:{'geometry':{'point_camera_m':point.tolist(),'axis_camera':[0,1,0]}}
            session.compensate_held_object();first=session.planner.release.copy()
            session.compensate_held_object();np.testing.assert_allclose(session.planner.release,first)
            np.testing.assert_allclose(first[:3,3],[0,-.015,0],atol=1e-10)
            session.held_offset=None
            session.anchor['geometry']['object_center_camera_candidate_m']=(reference+[0,.06,0]).tolist()
            with self.assertRaises(NeedSceneReview):session.compensate_held_object()


if __name__=='__main__':unittest.main()
