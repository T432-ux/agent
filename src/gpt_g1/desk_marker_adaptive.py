"""Persistent, bounded marker trial with relative wrist feedback and regrasp.

Absolute RGB-D/TCP accuracy remains pending. Every physical path retains the
existing kinematic, table, upper-arm/torso and controller checks. Task-level
empty grasps can be replanned; unknown actuator outcomes cannot be replayed.
"""
import argparse
from datetime import datetime
import json
from pathlib import Path
import sys
import time
from zoneinfo import ZoneInfo
import numpy as np

from .agent_client import ServiceClient
from .agent_contracts import AgentError
from .desk_marker import ROOT, read, save, path
from .desk_marker_continuous import ContinuousMarkerSession
from .desk_marker_scene import SceneMarkerPlanner
from .desk_marker_task import PreMotionReplan, emit
from .desk_marker_wrist import PROFILE, observe_marker, correction_to_grasp_line, retained_between


class NeedSceneReview(ValueError):
    pass


class AdaptiveMarkerSession(ContinuousMarkerSession):
    def __init__(self,*args,**kwargs):
        self.attempts=[];self.corrections=[];self.roi=None;self.target_z=None
        self.profile=read(PROFILE);self.anchor=None;self.reference_release=None
        self.nominal_contact=None;self.held_offset=None;self.outcome=None
        self.reference_horizontal=None
        self.relative_height_enabled=False;self.pad_reference=None;self.height_proposals=[]
        super().__init__(*args,**kwargs)
        self.home=np.array(self.initial['observation']['state']['arms']['message']['position'][:7])

    def healthy_state(self):
        state=self.call('observe_scene')['state'];motion=state['motion']['message']
        if motion['mode']!=1 or motion['error_code']!=0:
            raise RuntimeError('Controller is not in fault-free SERVO; no automatic motion retry')
        return state

    def observe_wrist(self,label,*,geometry=True,maximum_age_s=.35,with_endpoint=True):
        errors=[]
        for _ in range(3):
            try:
                packet=self.call('get_rgbd_frame',{'camera':'hand_left','include_preview':False})
                state=self.healthy_state();q=self.planner.refresh(state);pose=self.planner.frame(q)
                if not 0<=time.monotonic()-packet['captured_monotonic_s']<=.35:
                    raise ValueError('Wrist observation expired')
                shape=observe_marker(packet,profile=self.profile,with_endpoint=with_endpoint) if geometry else None
                if not 0<=time.monotonic()-packet['captured_monotonic_s']<=maximum_age_s:
                    raise ValueError('Wrist processing exceeded the observation freshness window')
                result={'packet':packet,'state':state,'pose':pose.tolist(),'geometry':shape}
                save(self.run/(label+'_wrist.json'),result)
                return result
            except ValueError as exc:errors.append(str(exc));time.sleep(.03)
            except AgentError as exc:
                if exc.code!='missing_rgbd':raise
                errors.append(str(exc));time.sleep(.07)
        raise NeedSceneReview('; '.join(errors))

    def prepare_scene(self,roi):
        if self.phase not in ('initial','planned','needs_replan','precontact'):
            raise NeedSceneReview('Scene preparation requires an empty hand before grasping')
        # Discover absent or mismatched depth at home, before spending an
        # approach motion and recording time merely to learn it is unusable.
        status=self.call('rgbd_status');save(self.run/'preflight_rgbd_status.json',status)
        for camera in ('head','hand_left'):
            try:
                packet=self.call('get_rgbd_frame',{'camera':camera,'include_preview':False})
            except AgentError as exc:
                if exc.code!='missing_rgbd':raise
                raise NeedSceneReview(f'{camera} RGB-D pairing unavailable before motion; inspect preflight_rgbd_status.json') from exc
            save(self.run/('preflight_'+camera+'_rgbd.json'),packet)
        snapshot=self.snapshot('planning_'+str(len(self.decisions)))
        planner=None
        try:
            planner=SceneMarkerPlanner(snapshot['observation'],snapshot['images']['head'],roi=roi,home_joints=self.home)
            planner.build(allow_observation_approach=True)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        finally:
            if planner is not None:save(self.run/'candidate_search.json',planner.report)
        self.planner=planner;self.roi=roi;self.target_z=float(planner.grasp[2,3])
        self.reference_release=planner.release.copy();self.nominal_contact=planner.contact_local.copy()
        self.reference_horizontal=planner.horizontal.copy();self.held_offset=None;self.anchor=None
        self.initial['marker_bbox']=planner.report['marker_current']['bbox']
        self.phase='planned';save(self.run/'localization.json',planner.report)
        save(self.run/'prepared_paths.json',planner.plans)
        emit({'phase':self.phase,'planned_motion_s':{k:v['duration_s'] for k,v in planner.plans.items()},
            'grasp_rule':'shaft interval, no midpoint requirement','absolute_calibration_accepted':False})

    def ensure_recording(self):
        status=self.call('video_recording_status')
        if status['state'] == 'not_armed':
            self.call('arm_video_recording',{'directory':str(self.record_dir.resolve()),
                'task':'subtask_01_marker_left_adaptive_regrasp','fps':15})

    def capture_pad_reference(self):
        from .desk_marker_contact import measure_closed_pad
        if self.phase!='initial':raise NeedSceneReview('Capture the empty pad at the saved initial posture')
        packets=[];raws=[]
        for _ in range(5):
            state=self.healthy_state()
            if np.max(np.abs(np.array(state['arms']['message']['position'][:7])-self.home))>.002:
                raise NeedSceneReview('Empty pad observation requires a stationary initial arm')
            raws.append(self.raw(state))
            packets.append(self.call('get_rgbd_frame',{'camera':'hand_left','include_preview':False}))
            time.sleep(.08)
        self.pad_reference=measure_closed_pad(packets,self.profile,empty_raw_samples=raws)
        save(self.run/'empty_pad_reference.json',{'reference':self.pad_reference,'packets':packets,'raw_samples':raws})

    def update_grasp_height(self,*,verify_only=False):
        if not self.relative_height_enabled:return
        from .desk_marker_contact import relative_height_proposal
        proposals=[]
        for index in range(2):
            row=self.observe_wrist('height_'+str(len(self.height_proposals))+'_'+str(index))
            if not 42<=self.raw(row['state'])<=47:raise NeedSceneReview('Height observation requires the open hand')
            try:
                proposal=relative_height_proposal(row,float(self.planner.report['grasp_wrist'][2][3]),
                    self.pad_reference,self.profile,now_s=time.monotonic())
            except ValueError as exc:raise NeedSceneReview(str(exc)) from exc
            proposals.append(proposal);time.sleep(.07)
        if (proposals[0]['frame_identity']==proposals[1]['frame_identity'] or
                abs(proposals[0]['target_z_m']-proposals[1]['target_z_m'])>.0025):
            raise NeedSceneReview('Relative grasp height is not stable across fresh frames')
        # Use the higher of the independently supported targets.
        target=max(p['target_z_m'] for p in proposals)
        self.height_proposals.append({'verify_only':verify_only,'proposals':proposals,'target_z_m':target})
        save(self.run/'relative_height_proposals.json',self.height_proposals)
        if verify_only:
            if self.target_z<target-.001 or self.target_z>target+.003:
                raise NeedSceneReview('Near-contact depth disagrees with the planned grasp height; reobserve')
        else:self.target_z=target
        emit({'relative_grasp_height':self.height_proposals[-1]})

    def resume_reviewed_pregrasp(self, previous_run):
        """Resume only the observed open-hand hover after a recorder failure."""
        previous_run=Path(previous_run).resolve()
        origin=read(previous_run/'initial.json');prior=read(previous_run/'fault.json')
        state=self.healthy_state()
        if (prior['observation']['state']['motion']['message']['error_code'] or
                not 42<=self.raw(state)<=47 or
                np.max(np.abs(np.array(state['arms']['message']['position'])-
                    prior['observation']['state']['arms']['message']['position']))>.002):
            raise NeedSceneReview('Reviewed pre-grasp resume does not match current open-hand state')
        # Gripper close, release and unknown actuator outcomes cannot enter
        # this narrow recording-recovery path.
        for file in previous_run.glob('*_execution.json'):
            result=read(file)['result']
            if result['status']!='completed' and not (result.get('command_count')==0 and
                    (result.get('error') or {}).get('code') in ('visual_target_expired','stale_plan')):
                raise NeedSceneReview('Previous actuator outcome does not permit a pre-grasp resume')
        if list(previous_run.glob('grasp_*_execution.json')):
            raise NeedSceneReview('A grasp was already attempted; use scene-specific recovery')
        self.initial=origin;self.home=np.array(origin['observation']['state']['arms']['message']['position'][:7])
        report=read(previous_run/'localization.json');self.roi=report['agent_object_roi']
        self.planner=SceneMarkerPlanner(origin['observation'],origin['images']['head'],roi=self.roi,home_joints=self.home)
        self.planner.build();self.planner.refresh(state)
        self.target_z=float(self.planner.grasp[2,3])
        self.reference_release=self.planner.release.copy();self.reference_horizontal=self.planner.horizontal.copy()
        self.nominal_contact=self.planner.contact_local.copy()
        self.phase='precontact'
        save(self.run/'resume_provenance.json',{'previous_run':str(previous_run),
            'original_initialization':str(previous_run/'initial.json'),'actuator_replay':False,
            'recording_continuous_across_sessions':False})
        self.snapshot('resumed_precontact');self.ensure_recording()

    def vertical_plan(self,state,dz,*,phase='grasp',held=False):
        try:return self._vertical_plan(state,dz,phase=phase,held=held)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc

    def _vertical_plan(self,state,dz,*,phase='grasp',held=False):
        if not np.isfinite(dz) or not -.10<=dz<=.15:
            raise ValueError('Vertical proposal exceeds local movement bounds')
        q=self.planner.refresh(state);start=self.planner.frame(q);points=[q]
        for z in np.linspace(0,dz,max(2,int(np.ceil(abs(dz)/.02))+1))[1:]:
            target=start.copy();target[2,3]+=z
            q=self.planner.solve(target,q);points.append(q)
        check=self.planner.check(path(points),phase,held=held,vertical=start)
        return {'steps':[{'kind':'joint_path','waypoints_rad':np.array(points[1:]).tolist(),'timeout_s':5}],
            'checked_start_joints':points[0].tolist(),'check':check,'target':self.planner.frame(points[-1]).tolist()}

    def vertical(self,name,dz,*,phase='grasp',held=False):
        plan=self.vertical_plan(self.healthy_state(),dz,phase=phase,held=held)
        save(self.run/(name+'_checked_path.json'),plan)
        self.batch(name,plan['steps'],fast=True,expected_start_joints=plan['checked_start_joints'])

    def align(self):
        if getattr(self,'relative_height_enabled',False):self.update_grasp_height()
        start=time.monotonic();travel=0.;previous=None;confirmations=0;seen=set();moves=0
        if hasattr(self,'alignment_attempt_origin'):
            recent=self.corrections[self.alignment_attempt_origin:]
            travel=sum(np.linalg.norm(x['delta_xyz_m']) for x in recent);moves=len(recent)
        for index in range(10):
            if time.monotonic()-start>20:raise NeedSceneReview('Local alignment time budget reached')
            row=self.observe_wrist('alignment_observation_'+str(len(self.corrections)))
            identity=tuple(row['geometry']['frame_identity'])
            if identity in seen:
                time.sleep(.07);continue
            seen.add(identity)
            pose=np.array(row['pose']);height=pose[2,3]-self.target_z
            if not .012<=height<=.11:raise NeedSceneReview('Unexpected relative-alignment hover height')
            try:error=correction_to_grasp_line(row['geometry'],pose,height,profile=self.profile)
            except ValueError as exc:raise NeedSceneReview(str(exc)) from exc
            size=error['cross_axis_error_m']
            if previous is not None and size>previous+.0015:
                raise NeedSceneReview('Observed correction diverged; generate a new grasp proposal')
            if row['geometry']['center_source']!='partial_line_only':
                self.anchor=row
            if size<=.0025:
                confirmations+=1
                if confirmations>=2:
                    emit({'alignment_complete':True,'elapsed_s':time.monotonic()-start,
                        'cross_axis_error_estimate_m':size,'midpoint_required':False})
                    return row
                time.sleep(.04);continue
            confirmations=0
            delta=np.array(error['proposed_delta_xyz_m'])
            if moves>=5 or travel+np.linalg.norm(delta)>.02500001:
                raise NeedSceneReview('Local alignment travel budget reached')
            try:plan=self.planner.alignment_plan(row['state'],delta)
            except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
            q=self.planner.q(self.planner.positions).copy()
            # Geometric path checks can outlast a frame. Recheck the target
            # afterward and bind the first actuator command to its deadline.
            fresh=self.observe_wrist('alignment_dispatch_'+str(len(self.corrections)),
                maximum_age_s=.12,with_endpoint=False)
            current=self.planner.refresh(fresh['state'])
            if np.max(np.abs(current-q))>.002:
                raise NeedSceneReview('Arm moved during correction planning')
            try:confirmed=correction_to_grasp_line(fresh['geometry'],np.array(fresh['pose']),height,profile=self.profile)
            except ValueError as exc:raise NeedSceneReview(str(exc)) from exc
            if (abs(confirmed['cross_axis_error_m']-size)>.0015 or
                    np.linalg.norm(np.array(confirmed['proposed_delta_xyz_m'])-delta)>.0015):
                raise NeedSceneReview('Marker moved during correction planning')
            plan['steps'][0]['start_not_after_s']=fresh['packet']['captured_monotonic_s']+.35
            name='wrist_correction_'+str(len(self.corrections)+1)+'_submission_'+str(len(self.rows)+1)
            try:self.batch(name,plan['steps'],fast=True,expected_start_joints=q)
            except PreMotionReplan as exc:
                # This exception certifies zero actuator commands. Reobserve
                # within the same bounded loop instead of ending the task.
                emit({'fresh_replan_before_any_motion':True,'reason':str(exc)})
                continue
            self.corrections.append({'name':name,'error':error,'delta_xyz_m':delta.tolist(),
                'elapsed_s':time.monotonic()-start})
            save(self.run/'wrist_corrections.json',self.corrections)
            travel+=np.linalg.norm(delta);previous=size;moves+=1
        raise NeedSceneReview('Alignment requires a new scene proposal')

    def approach(self):
        self.ensure_recording()
        state=self.healthy_state();q=self.planner.refresh(state)
        if np.max(np.abs(q-self.planner.approach_start))>.002:
            raise NeedSceneReview('Approach start moved; prepare a fresh scene')
        self.batch('approach',self.planner.plans['approach']['steps'],fast=True,timing='scurve',expected_start_joints=q)
        self.phase='precontact';self.align()
        current=self.planner.frame(self.planner.refresh(self.healthy_state()))
        self.vertical('near_contact',self.target_z+.02-current[2,3])
        self.phase='precontact';self.snapshot('precontact')
        self.observe_wrist('precontact')

    @staticmethod
    def raw(state):return state['left']['message']['end_state'][0]['position']

    def contact_stable(self):
        raws=[]
        for _ in range(3):
            raws.append(self.raw(self.healthy_state()));time.sleep(.06)
        return all(115<=value<119.4 for value in raws),raws

    def one_grasp(self):
        index=len(self.attempts)+1;record={'attempt':index,'started_unix':time.time()}
        if self.relative_height_enabled:self.update_grasp_height(verify_only=True)
        state=self.healthy_state();q=self.planner.refresh(state);actual=self.planner.frame(q)
        if not .003<=actual[2,3]-self.target_z<=.095:
            raise NeedSceneReview('Grasp must start at the current reviewed hover')
        plan=self.vertical_plan(state,self.target_z-actual[2,3])
        save(self.run/('grasp_'+str(index)+'_checked_path.json'),plan)
        self.planner.grasp=np.array(plan['target'])
        steps=plan['steps']+[{'kind':'gripper','target_normalized':1.,'timeout_s':4}]
        # A completed empty close is a task observation, not an actuator fault.
        self.batch('grasp_'+str(index),steps,fast=True,expected_start_joints=plan['checked_start_joints'])
        stable,raws=self.contact_stable();record['closed_raw_samples']=raws
        if not stable:
            if any(value<115 for value in raws):raise NeedSceneReview('Unexpected gripper opening; inspect what is between fingers')
            record['status']='empty_grasp'
        else:
            self.phase='closed_pending_review'
            before=self.observe_wrist('closed_'+str(index),geometry=False)
            self.vertical('proof_lift_'+str(index),.02,phase='proof_lift',held=True)
            self.phase='holding_review'
            after=self.observe_wrist('proof_'+str(index),geometry=False)
            stable,raws=self.contact_stable();record['after_lift_raw_samples']=raws
            if not stable:record['status']='grasp_not_retained'
            else:
                try:record['visual_holding']=retained_between(before['packet'],after['packet'],profile=self.profile)
                except ValueError as exc:
                    record.update(status='needs_visual_review',reason=str(exc))
                    self.attempts.append(record);save(self.run/'grasp_attempts.json',self.attempts)
                    self.phase='holding_review';self.snapshot(self.phase)
                    raise NeedSceneReview(str(exc))
                record['status']='held' if record['visual_holding']['retained'] else 'grasp_not_retained'
                if record['status']=='held':
                    self.vertical('confirmed_lift_'+str(index),.01,phase='proof_lift',held=True)
                    stable,raws=self.contact_stable();record['full_lift_raw_samples']=raws
                    if not stable:record['status']='grasp_not_retained'
        record['ended_unix']=time.time();self.attempts.append(record)
        save(self.run/'grasp_attempts.json',self.attempts);emit({'grasp_attempt':record})
        self.phase='held' if record['status']=='held' else 'recoverable_grasp'
        self.snapshot(self.phase+'_'+str(index))
        return record['status']=='held'

    def recover_grasp(self):
        state=self.healthy_state();raw=self.raw(state)
        if raw<119.4:
            raise NeedSceneReview('Possible object still in fingers; inspect before releasing')
        q=self.planner.refresh(state);current=self.planner.frame(q)
        safe_z=float(self.planner.report['grasp_wrist'][2][3])+.06
        up=self.vertical_plan(state,safe_z-current[2,3],phase='grasp')
        self.batch('recover_open_'+str(len(self.attempts)),up['steps']+[
            {'kind':'gripper','target_normalized':.5,'expected_raw':[42,47],'timeout_s':4}],fast=True,
            expected_start_joints=up['checked_start_joints'])
        self.phase='precontact'
        # Small retry depth changes are new checked proposals, never blind
        # replays. Their aggregate is bounded relative to the original grasp.
        if not self.relative_height_enabled:
            self.target_z=float(self.planner.report['grasp_wrist'][2][3])-min(.0015*len(self.attempts),.003)
        self.align()
        current=self.planner.frame(self.planner.refresh(self.healthy_state()))
        self.vertical('retry_hover_'+str(len(self.attempts)),self.target_z+.02-current[2,3])
        self.snapshot('retry_precontact_'+str(len(self.attempts)))

    def grasp_with_recovery(self):
        while len(self.attempts)<3:
            if self.one_grasp():return True
            if len(self.attempts)<3:self.recover_grasp()
        raise NeedSceneReview('Three distinct attempts observed; agent must choose a different grasp proposal')

    def compensate_held_object(self):
        if self.held_offset is not None:return
        if self.anchor is None:raise NeedSceneReview('Need a visible marker endpoint before placement compensation')
        now=self.observe_wrist('held_geometry')
        mount=np.array(self.profile['link_from_camera'])
        point=np.r_[self.anchor['geometry']['object_center_camera_candidate_m'],1.]
        initial=np.array(self.anchor['pose'])@mount@point
        # The anchor describes the stationary tabletop object. At grasp it is
        # captured by the tool and follows the two proof lifts thereafter.
        local=(np.linalg.inv(self.planner.grasp)@initial)[:3]
        reference_camera=np.array([.01262410,.02022473,.16805802])
        reference_local=(mount@np.r_[reference_camera,1.])[:3]
        candidate=local-reference_local
        # The accepted grasp region may move along the shaft. Correct that
        # axial offset, without treating unaccepted cross-axis geometry as a
        # new calibrated tool transform.
        axis=self.planner.pen_axis_local
        delta=axis*float(candidate@axis)
        if np.linalg.norm(delta)>.030 or np.linalg.norm(candidate-delta)>.012:
            raise NeedSceneReview('Held-object placement offset exceeds the reviewed region')
        predicted_camera=(np.linalg.inv(mount)@np.r_[local,1.])[:3]
        observed=np.array(now['geometry']['point_camera_m'])
        observed_axis=np.array(now['geometry']['axis_camera'])
        if np.linalg.norm(np.cross(predicted_camera-observed,observed_axis))>.01:
            raise NeedSceneReview('Held shaft disagrees with the pre-grasp endpoint anchor')
        self.held_offset=delta
        self.planner.contact_local=self.nominal_contact+delta
        self.planner.release=self.reference_release.copy()
        self.planner.release[:3,3]-=self.planner.release[:3,:3]@delta
        self.planner.horizontal=self.reference_horizontal.copy()
        self.planner.horizontal[:3,3]-=self.planner.horizontal[:3,:3]@delta
        save(self.run/'held_object_compensation.json',{'offset_local_m':delta.tolist(),
            'reference_source':'successful held image, same-object 130 mm length prior',
            'absolute_metric_accuracy_accepted':False,'release_pose':self.planner.release.tolist()})

    def transport(self):
        stable,_=self.contact_stable()
        if not stable:
            self.phase='recoverable_grasp';raise NeedSceneReview('Object no longer retained; reobserve and regrasp')
        self.compensate_held_object()
        q=self.planner.refresh(self.healthy_state())
        try:self.planner.plan_carry(q)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        save(self.run/'held_transport_paths.json',self.planner.plans)
        self.batch('transport',self.planner.transport_steps(),fast=True,expected_start_joints=q)
        self.phase='prerelease';self.snapshot('prerelease')

    def transport_to_reviewed_hover(self,delta):
        delta=np.asarray(delta,float)
        if (delta.shape!=(3,) or not np.isfinite(delta).all() or abs(delta[2])>1e-10
                or abs(delta[0])>.005 or abs(delta[1])>.09):
            raise NeedSceneReview('Expected a bounded target offset relative to the user-approved release reference')
        if not self.contact_stable()[0]:raise NeedSceneReview('Holding is not stable')
        p=self.planner;p.contact_local=self.nominal_contact.copy()
        # Both shaft endpoints are unknown while occluded by the fingers.
        # Enclose the original 130 mm marker plus up to 65 mm axial offset;
        # do not convert the inconsistent endpoint fit into a new TCP.
        p.held_half_length_m=.13
        p.release=self.reference_release.copy();p.release[:3,3]+=delta
        # A carry waypoint belongs to free space, not to the tabletop object's
        # displacement. Translating it with a forward-shifted pen can make an
        # otherwise reachable transfer fail IK.
        p.horizontal=self.reference_horizontal.copy();p.horizontal[:3,3]-=p.delta
        q=p.refresh(self.healthy_state())
        try:p.plan_carry(q,hover_only=True,hover_height_m=.10)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        steps=[]
        for name in ('clearance','carry'):
            steps += [dict(x,trajectory_timing='scurve' if name=='carry' else 'bounded_subdivision') for x in p.plans[name]['steps']]
        save(self.run/'reviewed_hover_target.json',{'target_definition':'user_photo_02_step_01_pen',
            'relative_lateral_proposal_m':delta.tolist(),'held_envelope_half_length_m':.13,
            'requires_live_target_review_before_lower_or_release':True,'absolute_calibration_accepted':False,
            'plans':p.plans})
        self.batch('transport_to_target_hover',steps,fast=True,expected_start_joints=q)
        self.phase='target_hover';self.snapshot('target_hover')

    def shift_target_hover(self,delta):
        delta=np.asarray(delta,float)
        if delta.shape!=(3,) or not np.isfinite(delta).all() or abs(delta[2])>1e-10 or np.linalg.norm(delta)>.020000001:
            raise NeedSceneReview('Placement observation correction is limited to 2 cm horizontally')
        history=getattr(self,'placement_corrections',[])
        if sum(np.linalg.norm(x) for x in history)+np.linalg.norm(delta)>.060000001:
            raise NeedSceneReview('Placement correction budget exhausted')
        if not self.contact_stable()[0]:raise NeedSceneReview('Holding changed during placement review')
        p=self.planner;state=self.healthy_state();q=p.refresh(state);start=p.frame(q);goal=start.copy();goal[:3,3]+=delta
        try:
            end=p.solve(goal,q);curve=path([q,end]);check=p.check(curve,'carry',held=True)
            for t in np.linspace(0,curve.duration_s,41):
                frame=p.frame(curve.sample(float(t)))
                if abs(frame[2,3]-start[2,3])>.001 or np.linalg.norm(frame[:3,:3]-start[:3,:3])>.01:
                    raise ValueError('Placement correction does not preserve height/orientation')
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        history.append(delta.tolist());self.placement_corrections=history
        save(self.run/'placement_corrections.json',history)
        self.batch('placement_shift_'+str(len(history)),[{'kind':'joint_path','waypoints_rad':[end.tolist()],
            'timeout_s':5}],fast=True,expected_start_joints=q)
        self.snapshot('target_hover_corrected_'+str(len(history)))

    def lower_release_return(self,dz):
        if not -.06<=dz<=0:raise NeedSceneReview('Reviewed placement descent is bounded to 6 cm')
        if not self.contact_stable()[0]:raise NeedSceneReview('Holding changed before placement')
        state=self.healthy_state();p=self.planner;q=p.refresh(state);steps=[]
        if dz<-.001:
            down=self.vertical_plan(state,dz,phase='place',held=True)
            steps += [dict(x,trajectory_timing='bounded_subdivision') for x in down['steps']]
            end=np.array(down['steps'][-1]['waypoints_rad'][-1])
        else:end=q
        p.release=p.frame(end).copy()
        try:p.plan_return(end)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        steps += [dict(x,trajectory_timing='scurve') if x['kind']=='joint_path' else x for x in p.plans['return']['steps']]
        save(self.run/'reviewed_lower_release_return.json',{'delta_z_m':dz,'steps':steps})
        self.batch('place_release_return',steps,fast=True,expected_start_joints=q)
        state=self.healthy_state()
        origin=self.initial['observation']['state']['arms']['message']['position'][7:]
        actual=state['arms']['message']['position'][7:]
        if max(abs(a-b) for a,b in zip(origin,actual))>.002:
            self.batch('restore_right',[{'kind':'joint_path','waypoints_rad':[origin],'timeout_s':5}],
                fast=True,side='right')
        self.phase='final';self.snapshot('final');self.recording=self.call('stop_video_recording')

    def lower_target_observe(self,dz):
        if not -.06<=dz<=-.005:raise NeedSceneReview('Placement observation descent is bounded to 5–60 mm')
        total=getattr(self,'placement_observation_descent_m',0.)-dz
        if total>.12:raise NeedSceneReview('Placement observation descent budget exhausted')
        if not self.contact_stable()[0]:raise NeedSceneReview('Holding changed before observation descent')
        state=self.healthy_state();plan=self.vertical_plan(state,dz,phase='place',held=True)
        save(self.run/('placement_observation_'+str(len(self.rows))+'_path.json'),plan)
        self.batch('placement_observation_'+str(len(self.rows)),plan['steps'],fast=True,
            expected_start_joints=plan['checked_start_joints'])
        self.placement_observation_descent_m=total
        self.phase='target_hover';self.snapshot('target_observation_'+str(len(self.rows)))

    def escape_replan_hover(self,proposal):
        """Recheck an agent's raised, level transfer proposal from live joints."""
        if not self.contact_stable()[0]:raise NeedSceneReview('Holding changed before transfer replanning')
        p=self.planner;state=self.healthy_state();start_q=p.refresh(state);start=p.frame(start_q)
        dz=float(proposal['raise_m']);waypoints=np.asarray(proposal['waypoints_rad'],float)
        if (not .005<=dz<=.08 or waypoints.ndim!=2 or waypoints.shape[1]!=7
                or not 1<=len(waypoints)<=4 or not np.isfinite(waypoints).all()):
            raise NeedSceneReview('Expected a bounded raised transfer proposal')
        up=self.vertical_plan(state,dz,phase='place',held=True)
        raised=np.asarray(up['steps'][-1]['waypoints_rad'][-1])
        target=p.frame(waypoints[-1])
        if (np.linalg.norm(target[:2,3]-start[:2,3])>.06 or abs(target[2,3]-start[2,3]-dz)>.002
                or np.linalg.norm(target[:3,:3]-start[:3,:3])>.01):
            raise NeedSceneReview('Replanned hover must remain level within the local transfer region')
        try:route=p.route([raised,*waypoints],'carry',held=True)
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        name='escape_replan_hover_'+str(len(self.rows)+1)
        save(self.run/(name+'_geometry.json'),{'up':up,'route':route,'proposal':proposal})
        self.batch(name,up['steps']+route['steps'],fast=True,expected_start_joints=start_q)
        self.placement_observation_descent_m=max(0.,getattr(self,'placement_observation_descent_m',0.)-dz)
        self.phase='target_hover';self.snapshot(name+'_observed')

    def return_empty(self,*,reviewed_open_hand=False):
        post_task_trim=self.phase=='final'
        state=self.healthy_state()
        reviewed_open=(reviewed_open_hand and self.phase in ('planned','precontact','needs_replan')
                       and 42<=self.raw(state)<=47)
        if self.raw(state)<119.7 and not reviewed_open:
            raise NeedSceneReview('Empty return requires an empty gripper observation')
        q=self.planner.refresh(state);current=self.planner.frame(q)
        dz=max(.0,float(self.planner.report['grasp_wrist'][2][3])+.08-current[2,3])
        steps=[]
        if dz>.001:
            up=self.vertical_plan(state,dz);steps+=up['steps'];q=np.array(up['steps'][-1]['waypoints_rad'][-1])
        try:route=self.planner.route([q,self.home],'return')
        except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
        steps += [dict(step,trajectory_timing='scurve') for step in route['steps']]
        if reviewed_open:
            steps.append({'kind':'gripper','target_normalized':1.,'expected_raw':[119,121],'timeout_s':4})
        self.batch('empty_return',steps,fast=True)
        state=self.healthy_state()
        origin=self.initial['observation']['state']['arms']['message']['position'][7:]
        actual=state['arms']['message']['position'][7:]
        if max(abs(a-b) for a,b in zip(origin,actual))>.002:
            self.batch('restore_right',[{'kind':'joint_path','waypoints_rad':[origin],'timeout_s':5}],fast=True,side='right')
        self.phase='final';self.snapshot('final');self.recording=self.call('stop_video_recording')
        self.outcome='post_task_posture_restored' if post_task_trim else 'grasp_failed_returned'
        self.write_result(False)

    def write_result(self,success,*,target_assessment=None):
        if success and (not isinstance(target_assessment,dict) or
                target_assessment.get('observed_compartment')!='top_left_small_cell' or
                target_assessment.get('target_definition')!='user_photo_02_step_01_pen'):
            raise NeedSceneReview('Verify the left small cell against the user photo before declaring task success')
        final=self.latest;state=final['observation']['state'];origin=self.initial['observation']['state']
        error=float(np.max(np.abs(np.array(state['arms']['message']['position'])-origin['arms']['message']['position'])))
        report={'status':'success' if success else self.outcome,'task':'desk_subtask_1_marker','left_arm':True,
            'target':'收纳架顶部笔筒左侧小格','initial_state_to_final_s':final['ended_unix']-self.initial['started_unix'],
            'first_action_to_final_s':final['ended_unix']-self.recording['started_unix_s'],
            'recording':self.recording,'grasp_attempts':self.attempts,'corrections':self.corrections,
            'returned_to_initial':error<=.005,'max_joint_error_rad':error,
            'controller_error_code':state['motion']['message']['error_code'],
            'absolute_rgbd_tcp_accuracy_accepted':False,'workflow':'relative_wrist_feedback_and_bounded_task_recovery',
            'final_images':final['images'],'upstream_model_call_count':None}
        report.update(checkpoint_decisions=self.decisions,execution_batches=len(self.rows),
            relative_height_enabled=self.relative_height_enabled,
            relative_height_proposals=self.height_proposals)
        report['placement_assessment']=target_assessment
        if success and (error>.005 or report['controller_error_code']):
            raise ValueError('Cannot report success before final posture/controller verification')
        save(self.run/'task_result.json',report);save(self.record_dir/'task_result.json',report)
        self.phase='completed';emit({'completed':True,'report':str(self.record_dir/'task_result.json'),'status':report['status']})

    def handle(self,command):
        tool=command.get('tool')
        if tool=='refresh':self.snapshot(self.phase+'_refresh');return
        if tool=='diagnostics':
            status=self.call('rgbd_status');save(self.run/'current_rgbd_status.json',status)
            emit({'phase':self.phase,'rgbd_status':status,'recording':self.call('video_recording_status')});return
        if tool=='prepare':self.prepare_scene(command['roi']);return
        if command.get('visual_ok') is not True or time.time()-self.latest['ended_unix']>60:
            raise NeedSceneReview('Refresh and inspect current images before a new agent action')
        self.decisions.append(dict(command,phase=self.phase,at_unix=time.time()))
        if tool=='pick' and self.phase=='planned':
            # All intervening wrist/gripper observations and bounded recovery
            # remain local. A perception ambiguity still returns to the agent.
            self.approach();self.grasp_with_recovery();return
        if tool=='run' and self.phase=='planned':self.approach();return
        if tool=='align' and self.phase in ('precontact','needs_replan'):
            self.phase='precontact';self.align();self.snapshot('aligned');return
        if tool=='adjust' and self.phase in ('precontact','needs_replan'):
            delta=np.array(command['delta_xyz_m']);state=self.healthy_state()
            try:plan=self.planner.alignment_plan(state,delta)
            except (ValueError,RuntimeError) as exc:raise NeedSceneReview(str(exc)) from exc
            self.batch('agent_adjust_'+str(len(self.decisions)),plan['steps'],fast=True)
            self.phase='precontact';self.snapshot('agent_adjusted');return
        if tool=='grasp' and self.phase=='precontact':self.grasp_with_recovery();return
        if tool=='retry' and self.phase in ('recoverable_grasp','needs_replan'):
            self.recover_grasp();self.grasp_with_recovery();return
        if tool=='confirm_held' and self.phase=='holding_review':
            stable,_=self.contact_stable()
            if not stable:raise NeedSceneReview('Current feedback does not support agent holding confirmation')
            self.vertical('agent_confirmed_lift',.01,phase='proof_lift',held=True)
            self.phase='held';self.snapshot('held_agent_confirmed');return
        if tool=='place' and self.phase=='held':self.transport();return
        if tool=='target_hover' and self.phase=='held':
            if command.get('target_definition')!='user_photo_02_step_01_pen':
                raise NeedSceneReview('Use the user-defined left compartment')
            self.transport_to_reviewed_hover(command['relative_delta_m']);return
        if tool=='place_release_return' and self.phase=='target_hover':
            if command.get('observed_compartment')!='top_left_small_cell':
                raise NeedSceneReview('Current held marker must be reviewed over the left cell')
            self.lower_release_return(float(command.get('delta_z_m',0.)));return
        if tool=='shift_target_hover' and self.phase=='target_hover':
            self.shift_target_hover(command['delta_xyz_m']);return
        if tool=='lower_target_observe' and self.phase=='target_hover':
            self.lower_target_observe(float(command['delta_z_m']));return
        if tool=='escape_replan_hover' and self.phase=='target_hover':
            self.escape_replan_hover(command['proposal']);return
        if tool=='release' and self.phase=='prerelease':
            self.return_to_initial();self.phase='final';return
        if tool=='finish' and self.phase=='final':
            assessment=command.get('placement_assessment')
            if isinstance(assessment,dict) and assessment.get('observed_compartment')=='top_right_small_cell':
                self.outcome='placement_wrong_compartment';self.write_result(False,target_assessment=assessment);return
            self.write_result(True,target_assessment=assessment);return
        if tool=='return_empty':self.return_empty(reviewed_open_hand=command.get('empty_hand_confirmed') is True);return
        raise NeedSceneReview('Action is not available in the current phase')


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--execute',action='store_true')
    parser.add_argument('--resume-reviewed',type=Path)
    parser.add_argument('--relative-height',action='store_true',help='Use bounded experimental pad/marker/table depth proposals')
    args=parser.parse_args()
    if not args.execute:parser.error('Use --execute only for an authorized physical task')
    directory=ROOT/'data'/datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%d_%H%M%S_subtask_01_marker_adaptive')
    if args.resume_reviewed:
        directory=args.resume_reviewed.resolve().parent/'continuation'
    run=directory/'execution';run.mkdir(parents=True,exist_ok=False)
    pointer=ROOT/'runs'/datetime.now(ZoneInfo('Asia/Shanghai')).strftime('g1_marker_adaptive_%Y%m%d')
    pointer.mkdir(parents=True,exist_ok=True)
    save(pointer/'latest_trial.json',{'directory':str(directory)})
    with ServiceClient(ROOT,run/'native',backend='g1-control',rgbd=True,depth_cameras=('head','hand_left')) as client:
        session=AdaptiveMarkerSession(client,run,directory)
        if args.relative_height:
            session.relative_height_enabled=True;session.capture_pad_reference()
        if args.resume_reviewed:session.resume_reviewed_pregrasp(args.resume_reviewed)
        emit({'trial_directory':str(directory),'phase':session.phase,'motion_started':False})
        try:
            while session.phase!='completed':
                line=sys.stdin.readline()
                if not line:break
                command=json.loads(line)
                if command.get('tool')=='close':break
                try:session.handle(command)
                except (NeedSceneReview,PreMotionReplan) as exc:
                    if session.phase not in ('closed_pending_review','holding_review','held','recoverable_grasp','prerelease','target_hover','final'):
                        session.phase='needs_replan'
                    session.snapshot('review_'+str(len(session.decisions)))
                    emit({'agent_review_required':True,'phase':session.phase,'reason':str(exc),'recording_kept_open':True})
                except Exception as exc:
                    session.phase='fault';save(run/'fault.json',{'error':str(exc),'automatic_actuator_retry':False})
                    session.snapshot('fault');emit({'phase':'fault','error':str(exc)})
        finally:
            if session.recording is None:
                health=session.call('video_recording_status')
                if health['state'] in ('armed','recording','unavailable'):
                    save(directory/'interrupted_recording.json',session.call('stop_video_recording'))
    emit({'control_owner_closed':True})


if __name__=='__main__':main()
