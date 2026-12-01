"""Bounded autonomous marker control, retaining live RGB-D adaptation.

Reference images supply task memory, not new camera/TCP calibration. The same
observation algorithm measures current and demonstrated held-shaft geometry.
"""
import time
import numpy as np

from .desk_marker import ROOT, read, save
from .desk_marker_adaptive import AdaptiveMarkerSession, NeedSceneReview
from .desk_marker_task import PreMotionReplan, emit
from .desk_marker_wrist import observe_marker


HELD_REFERENCE = ROOT/'data/20261109_174321_subtasks_01_02_combined/native/rgbd/hand_left_rgbd_d1542ff7003446aba2c108ec0a290a1d.json'
REFERENCE_RESULT = ROOT/'data/20261109_174321_subtasks_01_02_combined/subtask_01_marker/task_result.json'


def held_reference(profile):
    result=read(REFERENCE_RESULT)
    if result['status']!='success' or result['placement_assessment']['observed_compartment']!='top_left_small_cell':
        raise ValueError('Held reference must come from an observed successful left-cell placement')
    return observe_marker(read(HELD_REFERENCE),profile=profile)


def measured_held_offset(current, reference, profile, axis_local):
    if any(x['center_source']=='partial_line_only' for x in (current,reference)):
        raise NeedSceneReview('Placement requires a visible endpoint in current and reference frames')
    rotation=np.array(profile['link_from_camera'])[:3,:3]
    axis=np.asarray(axis_local);axis=axis/np.linalg.norm(axis)
    current_axis=rotation@np.array(current['axis_camera'])
    reference_axis=rotation@np.array(reference['axis_camera'])
    if min(abs(current_axis@axis),abs(reference_axis@axis))<.98:
        raise NeedSceneReview('Held marker axis differs from the checked grasp family')
    candidate=rotation@(np.array(current['object_center_camera_candidate_m'])-
                        reference['object_center_camera_candidate_m'])
    delta=axis*float(candidate@axis)
    if np.linalg.norm(delta)>.030 or np.linalg.norm(candidate-delta)>.012:
        raise NeedSceneReview('Measured held-marker offset exceeds the reviewed region')
    return delta,candidate


class FastMarkerSession(AdaptiveMarkerSession):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.reference_geometry=held_reference(self.profile)
        self.autonomous_events=[]

    def observe_wrist(self,label,**kwargs):
        return self.transient_observation(label,lambda:super(FastMarkerSession,self).observe_wrist(label,**kwargs))

    def transient_observation(self, label, function):
        for attempt in range(3):
            try:return function()
            except NeedSceneReview as exc:
                # A stale measurement before any new dispatch can be replaced.
                # Geometric rejection or unknown actuator outcome cannot.
                text=str(exc)
                if attempt==2 or not any(s in text for s in (
                        'Wrist processing exceeded','Wrist observation expired','No fresh source-matched')):
                    raise
                event=dict(label=label,attempt=attempt+1,reason=text,at_unix=time.time())
                self.autonomous_events.append(event);save(self.run/'local_observation_retries.json',self.autonomous_events)
                time.sleep(.04)

    def approach(self):
        self.ensure_recording()
        q=self.planner.refresh(self.healthy_state())
        if np.max(abs(q-self.planner.approach_start))>.002:
            raise NeedSceneReview('Approach start changed; prepare the current scene again')
        self.phase='approaching'
        self.batch('approach',self.planner.plans['approach']['steps'],fast=True,
                   timing='scurve',expected_start_joints=q)
        self.phase='aligning'
        self.alignment_attempt_origin=len(self.corrections)
        self.align()
        # The measured 8-cm hover already supports a checked vertical grasp.
        # Avoid another 6-cm move merely to repeat the same height check.
        self.snapshot('precontact')
        self.phase='precontact'

    def compensate_held_object(self):
        if self.held_offset is not None:return
        now=self.observe_wrist('held_geometry')
        delta,candidate=measured_held_offset(now['geometry'],self.reference_geometry,
                                             self.profile,self.planner.pen_axis_local)
        self.held_offset=delta
        self.planner.contact_local=self.nominal_contact+delta
        self.planner.release=self.reference_release.copy()
        self.planner.release[:3,3]-=self.planner.release[:3,:3]@delta
        # Keep this free-space waypoint independent of tabletop object shift.
        self.planner.horizontal=self.reference_horizontal.copy()
        self.planner.horizontal[:3,3]-=self.planner.delta
        save(self.run/'held_object_compensation.json',dict(
            method='same_estimator_on_current_and_successful_held_reference',
            reference_packet=str(HELD_REFERENCE),reference_result=str(REFERENCE_RESULT),
            reference_geometry=self.reference_geometry,current_geometry=now['geometry'],
            offset_local_m=delta.tolist(),candidate_local_m=candidate.tolist(),
            release_pose=self.planner.release.tolist(),absolute_metric_accuracy_accepted=False))

    def run_autonomous(self):
        # Phase is advanced only after a confirmed batch and its local checks.
        # Continue is allowed after a new observation, never replay an unknown
        # actuator outcome or close/open blindly after possession changes.
        if self.phase=='planned':self.approach()
        if self.phase=='precontact':
            self.grasp_with_recovery()
        if self.phase=='held':self.transport()
        if self.phase=='prerelease':
            if not self.contact_stable()[0]:raise NeedSceneReview('Possession changed at release')
            # Recheck target geometry and the unoccluded rack before release.
            from .desk_marker_checks import release_geometry_gate
            check=release_geometry_gate(self.latest,self.planner)
            save(self.run/'release_local_check.json',check)
            self.return_to_initial()
        if self.phase!='final':raise NeedSceneReview('Autonomous marker execution needs a new scene proposal')
        emit({'marker_autonomous_restored':True,'batches':len(self.rows)})
