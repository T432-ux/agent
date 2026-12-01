"""Current-scene marker planning for an agent-reviewed grasp and transfer.

The agent selects the object region from the current image. Geometry proposes
both axial grasp directions and accepts only paths passing the existing motion
checks. This is an empirical same-object planner, not calibrated general VLA.
"""
import copy

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial.transform import Rotation

from .desk_marker import ROOT, REFERENCE, MarkerPlanner, marker_region, rack_region, read, path
from .g1_kinematics import G1Kinematics
from .g1_pair_clearance import UpperArmTorsoClearance


def locate_scene_marker(rgb, roi, *, with_mask=False):
    """Select a complete component by its center in an agent-selected region.

    Segment the whole image before selecting an object. Closing a cropped mask
    can both hide truncation and join a nearby stapler to the marker.
    """
    rgb = np.asarray(rgb)
    if rgb.shape != (600, 960, 3):
        raise ValueError('Expected the 960x600 current head view')
    if len(roi) != 4 or not all(np.isfinite(roi)):
        raise ValueError('Expected a finite current-image object region')
    x0, y0, x1, y1 = roi
    if not 0 <= x0 < x1 <= 960 or not 0 <= y0 < y1 <= 600:
        raise ValueError('Object region is outside the current image')
    labels, _ = ndimage.label(rgb.astype(float).mean(axis=2) < 100)
    candidates = []
    masks = []
    for label in np.unique(labels[int(y0):int(y1), int(x0):int(x1)]):
        if label == 0:
            continue
        mask = labels == label
        if not 400 <= np.count_nonzero(mask) <= 3500:
            continue
        filled = ndimage.binary_fill_holes(mask)
        y, x = np.nonzero(filled)
        if x.min() == 0 or y.min() == 0 or x.max() == 959 or y.max() == 599:
            continue
        xy = np.c_[x, y].astype(float)
        values, vectors = np.linalg.eigh(np.cov(xy.T))
        if values[0] <= 0 or values[1]/values[0] < 15:
            continue
        axis = vectors[:, 1]
        if axis[1] > 0:
            axis = -axis
        center = xy.mean(axis=0)
        low, high = np.quantile((xy-center)@axis, [.01, .99])
        center += (low+high)/2*axis
        if not 75 <= high-low <= 160 or not (x0 <= center[0] < x1 and y0 <= center[1] < y1):
            continue
        candidates.append({'center_uv': center.tolist(), 'axis_uv': axis.tolist(),
            'length_px': float(high-low), 'area_px': len(x),
            'bbox': [int(x.min()), int(y.min()), int(x.max()+1), int(y.max()+1)]})
        masks.append(filled)
    if len(candidates) != 1:
        raise ValueError(f'Current object region contains {len(candidates)} plausible markers; agent re-observation required')
    return (candidates[0], masks[0]) if with_mask else candidates[0]


class SceneMarkerPlanner(MarkerPlanner):
    def __init__(self, observation, frame, *, roi, home_joints=None, rgbd_geometry=None, rgbd_profile=None, kinematics=None):
        self.scurve = True
        self.k = kinematics if kinematics is not None else G1Kinematics(ROOT/'assets/g1/model.urdf')
        self.positions = self.k.positions_from_state(observation['state'])
        self.initial = dict(self.positions)
        self.approach_start = self.q(self.positions)
        self.q0 = self.approach_start.copy() if home_joints is None else np.asarray(home_joints, dtype=float)
        if self.q0.shape != (7,) or not np.isfinite(self.q0).all():
            raise ValueError('Invalid initial arm reference')
        self.reference = read(REFERENCE/'initialization.json')
        previous = self.k.positions_from_state(self.reference['observation']['state'])
        for name in ('idx01_body_joint1', 'idx02_body_joint2', 'idx11_head_joint1', 'idx12_head_joint2'):
            if abs(self.positions[name]-previous[name]) > .002:
                raise ValueError('Head/waist changed; current camera projection needs updating')
        self.old_rgb = np.array(Image.open(self.reference['images']['head']['view_artifact']).convert('RGB'))
        self.rgb = np.array(Image.open(frame['view_artifact']).convert('RGB'))
        old = marker_region(self.old_rgb)
        new = locate_scene_marker(self.rgb, roi)
        self.plane = np.array(read(REFERENCE/'geometry_initial.json')['table_plane_z_ax_by_c'])
        self.camera = np.array(read(REFERENCE/'base_camera.json'))
        self.intrinsic = read(ROOT/'assets/g1/head_intrinsic_ours.json')['intrinsic']
        self.old_center, self.new_center = self.project(old['center_uv']), self.project(new['center_uv'])
        def angle(region):
            center, axis = np.array(region['center_uv']), np.array(region['axis_uv'])
            vector = self.project(center+axis*30)-self.project(center-axis*30)
            return np.arctan2(vector[1], vector[0])
        self.yaw = float(np.arctan2(np.sin(angle(new)-angle(old)), np.cos(angle(new)-angle(old))))
        self.delta = self.new_center-self.old_center
        self.old_rack, self.new_rack = rack_region(self.old_rgb), rack_region(self.rgb)
        if np.max(abs((self.new_rack-self.old_rack)[2:]-(self.new_rack-self.old_rack)[:2])) > 3:
            raise ValueError('Rack shape/view changed; placement geometry needs agent review')
        shift = ((self.new_rack-self.old_rack)[:2]+(self.new_rack-self.old_rack)[2:])/2
        self.rack_delta = self.project(np.array([350., 45.])+shift, height=.73)-self.project([350., 45.], height=.73)
        self.grasp_reference = np.array(read(REFERENCE/'snapshot_181505_fa0511.json')['poses']['left']['base_from_link'])
        self.contact_local = (np.linalg.inv(self.grasp_reference)@np.r_[self.old_center, 1])[:3]
        old_axis = self.project(np.array(old['center_uv'])+np.array(old['axis_uv'])*30)-self.old_center
        self.pen_axis_local = self.grasp_reference[:3, :3].T@(old_axis/np.linalg.norm(old_axis))
        self.object_axis_reference = old_axis/np.linalg.norm(old_axis)
        if rgbd_geometry is not None:
            from .g1_kinematics import transform
            tool = (rgbd_profile or {}).get('tool_calibration', {})
            if tool.get('validated_for_device') is not True or not tool.get('evidence'):
                raise ValueError('Live RGB-D planning requires a verified wrist-to-contact transform')
            if rgbd_geometry.get('metric_position_available') is not True:
                raise ValueError('Current metric RGB-D geometry is unavailable')
            self.contact_local = transform(tool['link_to_contact'])[:3, 3]
            offset = np.asarray(tool['surface_to_contact_m'], float)
            if offset.shape != (3,) or not np.isfinite(offset).all():
                raise ValueError('Invalid measured surface-to-contact offset')
            self.old_center = self.grasp_reference[:3, :3]@self.contact_local+self.grasp_reference[:3, 3]
            self.new_center = np.asarray(rgbd_geometry['observed_surface_center_m'])+offset
            axis = np.asarray(rgbd_geometry['object_axis_m'])
            if abs(axis[2]) > np.sin(np.radians(10)):
                raise ValueError('Object requires a new out-of-plane grasp orientation')
            self.yaw = float(np.arctan2(axis[1], axis[0])-np.arctan2(old_axis[1], old_axis[0]))
            self.yaw = float(np.arctan2(np.sin(self.yaw), np.cos(self.yaw)))
            self.delta = self.new_center-self.old_center
            self.plane = np.asarray(rgbd_geometry['table_plane_z_ax_by_c'])
            new = rgbd_geometry['marker']
        self.pair_clearance = UpperArmTorsoClearance(self.k)
        self.horizontal = np.array(read(REFERENCE/'snapshot_182420_bc0bbf.json')['poses']['left']['base_from_link'])
        self.horizontal[:3, 3] += self.delta
        self.release = np.array(read(REFERENCE/'snapshot_183458_a3a0f2.json')['poses']['left']['base_from_link'])
        self.release[:3, 3] += self.rack_delta
        self.report = {'method': 'agent_selected_current_object_with_axial_grasp_search',
            'reference': str(REFERENCE.relative_to(ROOT)), 'agent_object_roi': list(roi),
            'marker_reference': old, 'marker_current': new, 'marker_delta_m': self.delta.tolist(),
            'marker_yaw_delta_deg': float(np.degrees(self.yaw)), 'rack_delta_m': self.rack_delta.tolist(),
            'uses_current_image': True, 'absolute_reference_joint_replay': False,
            'tcp_calibration_verified': False, 'full_scene_collision_checked': False,
            'motion_limits_changed': False, 'candidate_search': []}
        self.report['additional_clearance_check'] = {
            'urdf_pair': ['body_link2', 'arm_l_link3'],
            'controller_reported_pair': ['waist_pitch_link', 'arm_left_link3'],
            'minimum_separating_plane_gap_m': .005,
            'scope': 'observed upper-arm/torso pair; not full robot or scene collision certification',
            'controller_collision_feedback_unchanged': True}
        if rgbd_geometry is not None:
            self.report.update(localization_source='current_rgbd', rgbd_geometry=rgbd_geometry,
                               tcp_calibration_verified=True, uses_current_depth=True,
                               current_object_uses_archived_table_plane=False)
        self.plans = {}

    def check_extra_frames(self, frames, phase):
        gap = self.pair_clearance.minimum_gap(frames)
        if gap < .005:
            raise ValueError(f'{phase}: upper-arm/torso separation is not certified at 5 mm (gap {gap:.4f} m)')
        return gap

    def placement_hover_candidates(self,hover):
        # Explore the redundant elbow coordinate locally when the first IK
        # branch crowds the torso. All returned configurations still pass the
        # existing complete transfer-path checks in plan_carry().
        from scipy.optimize import least_squares
        seed=np.array(read(REFERENCE/'snapshot_183928_dd49b7.json')['poses']['left']['joint_positions_rad'])
        try:yield self.solve(hover,seed)
        except (ValueError,RuntimeError):pass
        low,high=np.array(self.k.limits('left'))
        for elbow in (.6,.8,1.):
            def restore(values):return np.insert(values,2,elbow)
            def residual(values):
                actual=self.frame(restore(values))
                return np.r_[(actual[:3,3]-hover[:3,3])*10,
                    Rotation.from_matrix(hover[:3,:3]@actual[:3,:3].T).as_rotvec()]
            result=least_squares(residual,np.delete(seed,2),
                bounds=(np.delete(low,2),np.delete(high,2)),max_nfev=180,
                ftol=1e-10,xtol=1e-10,gtol=1e-10)
            error=residual(result.x);q=restore(result.x)
            if np.linalg.norm(error[:3])>.007 or np.linalg.norm(error[3:])>.004:continue
            if self.pair_clearance.minimum_gap(self.frames(q))<.005:continue
            yield q

    def alignment_plan(self, state, delta_xyz_m):
        delta = np.asarray(delta_xyz_m, float)
        if delta.shape != (3,) or not np.isfinite(delta).all() or abs(delta[2]) > 1e-10 or np.linalg.norm(delta) > .005000001:
            raise ValueError('Pre-grasp alignment is limited to a 5 mm horizontal step')
        q = self.refresh(state)
        target = self.frame(q).copy(); target[:3, 3] += delta
        solved = self.solve(target, q)
        curve = path([q, solved])
        self.check(curve, 'alignment')
        # A nonlinear IK path must remain level, not just its endpoints.
        initial = self.frame(q)
        for t in np.linspace(0, curve.duration_s, 41):
            frame = self.frame(curve.sample(float(t)))
            if abs(frame[2, 3]-initial[2, 3]) > .001 or np.linalg.norm(frame[:3, :3]-initial[:3, :3]) > .01:
                raise ValueError('Alignment path does not preserve height/orientation')
        return {'steps': [{'kind': 'joint_path', 'waypoints_rad': [solved.tolist()],
                           'trajectory_timing': 'bounded_subdivision', 'timeout_s': 5}],
                'duration_s': curve.duration_s}

    def retarget_grasp(self, geometry, state, tool_profile):
        from .g1_kinematics import transform
        contact_local = transform(tool_profile['link_to_contact'])[:3, 3]
        center = np.asarray(geometry['observed_surface_center_m'])+tool_profile['surface_to_contact_m']
        q = self.refresh(state)
        actual = self.frame(q)
        target = self.grasp.copy()
        target[:3, 3] = center-target[:3, :3]@contact_local
        contact_now = actual[:3, :3]@contact_local+actual[:3, 3]
        if np.linalg.norm(contact_now[:2]-center[:2]) > .0015 or np.linalg.norm(actual[:3, :3]-target[:3, :3]) > .01:
            raise ValueError('Measured grasp is not aligned; do not generate descent')
        height = actual[2, 3]-target[2, 3]
        if not .03 <= height <= .12:
            raise ValueError('Descent does not start at the measured hover height')
        self.plane = np.asarray(geometry['table_plane_z_ax_by_c'])
        self.contact_local = contact_local
        shift = center-self.new_center
        self.horizontal[:3, 3] += shift
        self.new_center = center; self.delta += shift; self.grasp = target
        descent = [q]; seed = q
        for dz in np.linspace(height, 0., 5)[1:]:
            pose = target.copy(); pose[2, 3] += dz
            seed = self.solve(pose, seed); descent.append(seed)
        curve = path(descent)
        self.check(curve, 'grasp', vertical=target)
        lift = target.copy(); lift[2, 3] += .03
        lifted = self.solve(lift, seed)
        lift_curve = path([seed, lifted])
        self.check(lift_curve, 'proof_lift', held=True, vertical=target)
        self.plans['grasp'] = {'duration_s': curve.duration_s+lift_curve.duration_s,
            'source': 'measured_after_alignment', 'checked_start_joints': q.tolist(), 'steps': [
                {'kind': 'joint_path', 'waypoints_rad': np.asarray(descent[1:]).tolist(),
                 'trajectory_timing': 'bounded_subdivision', 'timeout_s': 5},
                {'kind': 'gripper', 'target_normalized': 1., 'expected_raw': [115., 119.4], 'timeout_s': 4},
                {'kind': 'joint_path', 'waypoints_rad': [lifted.tolist()],
                 'trajectory_timing': 'bounded_subdivision', 'timeout_s': 5}]}
        self.report.update(grasp_wrist=target.tolist(), rgbd_geometry=geometry,
                           grasp_retargeted_from_current_depth=True)
        return self.plans['grasp']

    def build_candidate(self, yaw, axis_roll_deg=0., *, approach_only=False, observation_standoff_m=0.):
        if observation_standoff_m not in (0.,.015) or (observation_standoff_m and not approach_only):
            raise ValueError('Standoff is only available for the checked observation approach')
        # A small roll about the pen's own axis preserves the object position
        # and axial alignment while allowing a different elbow configuration.
        rotation = (Rotation.from_euler('z', yaw).as_matrix()
            @ Rotation.from_rotvec(self.object_axis_reference*np.radians(axis_roll_deg)).as_matrix())
        self.grasp = self.grasp_reference.copy()
        self.grasp[:3, :3] = rotation@self.grasp_reference[:3, :3]
        self.grasp[:3, 3] = self.new_center+rotation@(self.grasp_reference[:3, 3]-self.old_center)
        self.plans = {}
        qref = np.array(read(REFERENCE/'snapshot_181505_fa0511.json')['poses']['left']['joint_positions_rad'])
        hover = self.grasp.copy(); hover[2, 3] += .08
        hover[0,3] -= observation_standoff_m
        qh = self.solve(hover, qref)
        self.plans['approach'] = self.route([self.approach_start, qh], 'approach')
        self.plans['approach']['steps'].insert(0, {'kind': 'gripper', 'target_normalized': .5,
            'expected_raw': [42, 47], 'timeout_s': 4})
        if approach_only:
            # A checked observation pose is useful even when a nominal
            # tabletop descent is infeasible. Descent is still generated and
            # checked from fresh wrist measurements before it can be sent.
            self.plans['empty_retreat'] = self.route([qh, self.q0], 'return')
            return
        descent = [qh]; seed = qh
        for dz in (.06, .04, .02, 0.):
            target = self.grasp.copy(); target[2, 3] += dz
            seed = self.solve(target, seed); descent.append(seed)
        curve = path(descent)
        self.check(curve, 'grasp', vertical=self.grasp)
        self.plans['grasp'] = {'duration_s': curve.duration_s, 'steps': [
            {'kind': 'joint_path', 'waypoints_rad': np.array(descent[1:]).tolist(), 'timeout_s': 5},
            {'kind': 'gripper', 'target_normalized': 1., 'timeout_s': 4},
            {'kind': 'cartesian_delta', 'delta_xyz_m': [0, 0, .03], 'timeout_s': 5}]}
        held = self.grasp.copy(); held[2, 3] += .03
        self.plan_carry(self.solve(held, seed))
        self.plan_return(self.qrelease)

    def build(self, *, allow_observation_approach=False):
        candidates = []
        self.report['candidate_search'] = []
        for roll in (0., -5., 5., -10., 10.):
            for yaw in (self.yaw, float(np.arctan2(np.sin(self.yaw+np.pi), np.cos(self.yaw+np.pi)))):
                row = {'yaw_deg': float(np.degrees(yaw)), 'axis_roll_deg': roll}
                try:
                    self.build_candidate(yaw, roll)
                    duration = sum(plan['duration_s'] for plan in self.plans.values())
                    row.update(status='checked', planned_motion_s=duration)
                    candidates.append((duration, yaw, roll, self.grasp.copy(), self.qrelease.copy(), copy.deepcopy(self.plans)))
                except (ValueError, RuntimeError) as exc:
                    row.update(status='rejected', reason=str(exc))
                self.report['candidate_search'].append(row)
            # Prefer the smallest changed grasp inclination that passes checks.
            if candidates and roll in (0., 5., 10.):
                break
        if not candidates:
            if allow_observation_approach:
                return self.build_observation_approach()
            raise ValueError('No checked current-scene candidate; agent must revise the grasp/path')
        _, yaw, roll, self.grasp, self.qrelease, self.plans = min(candidates, key=lambda item: (abs(item[2]), item[0]))
        self.report.update(selected_grasp_yaw_deg=float(np.degrees(yaw)),
            selected_axis_roll_deg=roll,
            grasp_wrist=self.grasp.tolist(), placement_wrist=self.release.tolist(),
            empirical_contact_local=self.contact_local.tolist())
        return self.plans

    def build_observation_approach(self):
        candidates=[]
        for standoff,roll,yaw in ((d,r,y) for d in (0.,.015) for r in (0.,-5.,5.,-10.,10.)
                for y in (self.yaw,float(np.arctan2(np.sin(self.yaw+np.pi),np.cos(self.yaw+np.pi))))):
                row={'yaw_deg':float(np.degrees(yaw)), 'axis_roll_deg':roll,
                     'observation_standoff_m':standoff,
                     'scope':'observation_approach_and_empty_retreat'}
                try:
                    self.build_candidate(yaw,roll,approach_only=True,observation_standoff_m=standoff)
                    gap=min(c['minimum_upper_arm_torso_separation_m']
                            for c in self.plans['approach']['checks'])
                    row.update(status='checked',minimum_pair_gap_m=gap)
                    candidates.append((gap,yaw,roll,self.grasp.copy(),copy.deepcopy(self.plans),standoff))
                except (ValueError,RuntimeError) as exc:
                    row.update(status='rejected',reason=str(exc))
                self.report['candidate_search'].append(row)
        if not candidates:
            raise ValueError('No checked observation approach; agent must revise the pose')
        comfortable=[c for c in candidates if c[0]>=.010]
        gap,yaw,roll,self.grasp,self.plans,standoff=(min(comfortable,key=lambda c:c[4]['approach']['duration_s'])
            if comfortable else max(candidates,key=lambda c:c[0]))
        self.report.update(selected_grasp_yaw_deg=float(np.degrees(yaw)),selected_axis_roll_deg=roll,
            grasp_wrist=self.grasp.tolist(),placement_wrist=self.release.tolist(),
            empirical_contact_local=self.contact_local.tolist(),
            observation_standoff_m=standoff,
            planning_scope='checked_observation_approach_only',
            descent_requires_fresh_wrist_measurement_and_path_check=True)
        return self.plans
