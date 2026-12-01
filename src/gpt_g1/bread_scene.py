"""Current-scene bread candidates for supervised direct control.

RGB regions, pinhole projection and the contact offset are empirical estimates.
This does not replace calibrated perception or certify full-scene collision
clearance. Every physical checkpoint still requires an actual visual review.
"""
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial.transform import Rotation

from .agent_trajectory import interpolate
from .bread_task import ROOT, REFERENCE, depth_point, read, save
from .g1_kinematics import G1Kinematics


def trajectory(points):
    return interpolate(np.asarray(points, dtype=float).tolist(), coordinate_unit='radian',
                       velocity=.1, acceleration=.15, jerk=.6)


def reviewed_surface(rgb, depth, roi, intrinsic, base_camera):
    """Estimate the bread-colored component inside a currently reviewed ROI."""
    if rgb.ndim != 3 or rgb.shape[2] != 3 or rgb.shape[:2] != depth.shape:
        raise ValueError('Use native RGB and depth with matching dimensions')
    if len(roi) != 4 or any(type(x) is not int for x in roi):
        raise ValueError('ROI must contain four native integer coordinates')
    x0, y0, x1, y1 = roi
    if not (0 <= x0 < x1 <= depth.shape[1] and 0 <= y0 < y1 <= depth.shape[0]):
        raise ValueError('ROI is outside the image')
    r, g, b = rgb.astype(float).transpose(2, 0, 1)
    mask = (r > g*1.10) & (g > b*1.13) & (r > 80)
    region = np.zeros(depth.shape, dtype=bool)
    region[y0:y1, x0:x1] = True
    mask &= region
    mask = ndimage.binary_fill_holes(ndimage.binary_closing(mask, iterations=3)) & region
    labels, count = ndimage.label(mask)
    if not count:
        raise ValueError('No bread-colored region in the reviewed ROI')
    sizes = np.bincount(labels.ravel())
    sizes[0] = 0
    mask = labels == int(np.argmax(sizes))
    v, u = np.nonzero(mask & np.isfinite(depth) & (depth > 200) & (depth < 1500))
    if len(u) < 1000 or len(u) < .7*mask.sum():
        raise ValueError('Insufficient valid object-region depth')
    z = depth[v, u]/1000
    points = (base_camera @ np.stack([(u-intrinsic['ppx'])*z/intrinsic['fx'],
                                      (v-intrinsic['ppy'])*z/intrinsic['fy'],
                                      z, np.ones_like(z)])).T[:, :3]
    if not np.isfinite(points).all():
        raise ValueError('Nonfinite projected surface')
    return mask, points


def choose_route(points, sample_ok):
    """Check both actual interpolants; submit shorter segments in one batch.

    The split variant stops at internal waypoints. It does not claim nonstop
    transit, and cannot inherit a clearance result from the blended variant.
    """
    points = np.asarray(points, dtype=float).tolist()
    candidates = []
    for mode in ('blended', 'stop_at_waypoints'):
        paths = ([trajectory(points)] if mode == 'blended' else
                 [trajectory([a, b]) for a, b in zip(points, points[1:])])
        valid = True
        for index, path in enumerate(paths):
            count = max(101, len(path.waypoints)*60)
            for t in np.linspace(0, path.duration_s, count):
                segment = (min(int(t/path.segment_duration_s), len(points)-2)
                           if mode == 'blended' else index)
                if not sample_ok(path.sample(float(t)), segment):
                    valid = False
                    break
            if not valid:
                break
        if valid:
            waypoints = ([points[1:]] if mode == 'blended' else [[q] for q in points[1:]])
            candidates.append({'mode': mode, 'duration_s': sum(p.duration_s for p in paths),
                               'steps': [{'kind': 'joint_path', 'waypoints_rad': qs, 'timeout_s': 5}
                                         for qs in waypoints]})
    if not candidates:
        raise ValueError('No sampled route passes the current clearance bounds')
    return min(candidates, key=lambda x: x['duration_s'])


class ScenePlanner:
    def __init__(self, run, *, prefix='', observation='initial', depth_dir=None):
        self.run, self.prefix = Path(run), prefix
        self.k = G1Kinematics(ROOT/'assets/g1/model.urdf')
        self.initial = read(self.run/'initial_state.json')['result']['state']
        self.origin = self.k.positions_from_state(self.initial)
        self.positions = self.k.positions_from_state(read(self.run/f'{observation}_state.json')['result']['state'])
        self.check_reference(self.positions)
        reference = self.k.positions_from_state(read(REFERENCE/'initial_state.json')['result']['state'])
        self.check_reference(reference)
        if not 119 <= self.initial['left']['message']['end_state'][0]['position'] <= 121:
            raise ValueError('Expected a closed initial gripper for restoration')
        self.q0 = self.q(self.origin)
        self.depth = np.load(Path(depth_dir or self.run)/'head_depth.npy', allow_pickle=False)
        self.frame = read(self.run/f'{observation}_head.json')['result']
        self.intrinsic = read(ROOT/'assets/g1/head_intrinsic_ours.json')['intrinsic']
        self.base_camera = np.array(read(REFERENCE/'base_camera.json'))
        self.local = np.array(read(REFERENCE/'transfer_selected.json')['object_local'])
        self.rotation = np.array(read(REFERENCE/'deep_pose.json')['result']['base_from_link'])[:3, :3]
        self.corners = np.array([[x,y,z,1] for x in [-.07,.07] for y in [-.07,.07] for z in [0,.22]]).T
        self.approach_corners = np.array([[x,y,z,1] for x in [-.06,.06] for y in [-.06,.06] for z in [0,.22]]).T
        self.plans, self.geometry = {}, {}

    def q(self, positions):
        return np.array([positions[n] for n in self.k.names['left']])

    def check_reference(self, positions):
        if any(abs(positions[n]-self.origin[n]) > .002 for n in positions
               if n.startswith(('idx01_', 'idx02_', 'idx11_', 'idx12_'))):
            raise ValueError('Head or waist reference changed')

    def frame_at(self, q):
        return self.k.forward(dict(self.positions, **dict(zip(self.k.names['left'], q))))['arm_left_link7']

    def solve(self, target, seed):
        return self.k.inverse(target, self.positions, 'left', np.eye(4), seed=seed)

    def point(self, uv):
        return depth_point(self.depth, uv, self.intrinsic, self.base_camera)

    def reach_report(self, contact_center):
        """Diagnostic for the assumed center grasp; never a planning gate."""
        joints = [self.k.by_name[n] for n in self.k.names['left']]
        shoulder_link = joints[0].find('child').get('link')
        shoulder = self.k.forward(self.positions)[shoulder_link][:3, 3]
        chain = sum(float(np.linalg.norm(np.fromstring(j.find('origin').get('xyz','0 0 0'),sep=' ')))
                    for j in joints[1:])
        offset = float(np.linalg.norm(self.local))
        distance = float(np.linalg.norm(contact_center-shoulder))
        return {'shoulder_xyz':shoulder.tolist(), 'contact_center':np.asarray(contact_center).tolist(),
                'shoulder_to_contact_m':distance, 'urdf_chain_length_upper_bound_m':chain,
                'empirical_contact_offset_norm_m':offset, 'contact_distance_upper_bound_m':chain+offset,
                'outside_center_grasp_model':distance>chain+offset,
                'diagnostic_only':True,
                'hardware_reach_boundary_verified':False}

    def prepare(self, roi, table_uv, box_uv, rim_uv):
        rgb = np.array(Image.open(self.frame['artifact']).convert('RGB'))
        mask, surface = reviewed_surface(rgb, self.depth, roi, self.intrinsic, self.base_camera)
        if len(table_uv) < 2:
            raise ValueError('Review at least two nearby table points')
        table = np.array([self.point(uv) for uv in table_uv])
        self.table_z = float(np.median(table[:, 2]))
        if not .43 < self.table_z < .48 or np.ptp(table[:, 2]) > .015:
            raise ValueError('Local table estimates disagree or leave the exercised height range')
        body = surface[surface[:, 2] > self.table_z+.018]
        if len(body) < 1000:
            raise ValueError('Insufficient bread surface above the table')
        bounds = np.percentile(body, [5, 95], axis=0)
        if np.any(bounds[1, :2]-bounds[0, :2] > .13) or not .025 < bounds[1, 2]-self.table_z < .075:
            raise ValueError('Bread surface dimensions exceed the current object model')
        self.center = np.r_[np.median(body[:, :2], axis=0), self.table_z+.014]
        reach = self.reach_report(self.center)
        save(self.run/f'{self.prefix}reachability.json', reach)
        self.box, self.rim = self.point(box_uv), self.point(rim_uv)
        reference_box = read(REFERENCE/'scene_points.json')['box_floor']['xyz']
        if np.linalg.norm(self.box-reference_box) > .02:
            raise ValueError('Box moved beyond the exercised placement region')
        if not .04 < self.rim[2]-self.box[2] < .09:
            raise ValueError('Box rim and floor estimates disagree')
        self.grasp = np.eye(4)
        self.grasp[:3, :3] = self.rotation
        self.grasp[:3, 3] = self.center-self.rotation@self.local
        high = self.grasp.copy(); high[2, 3] = max(.755, self.table_z+.301)
        check = self.grasp.copy(); check[2, 3] += .082
        seed = read(REFERENCE/'aligned_pose.json')['result']['joint_positions_rad']
        qstart = self.q(self.positions)
        def approach_ok(q, segment):
            frame = self.frame_at(q)
            if segment == 0:
                return (frame@self.approach_corners)[2].min() > max(.515, self.table_z+.055)
            return (np.linalg.norm(frame[:2, 3]-self.grasp[:2, 3]) < .01
                    and frame[2, 3] >= check[2, 3]-.001)
        attempts = []
        approach = None
        # World-Z rotations preserve the exercised vertical finger geometry;
        # the entry does not silently switch to steep edge grasps.
        for yaw in [0, 15, -15, 30, -30]:
            self.grasp[:3, :3] = Rotation.from_euler('z', yaw, degrees=True).as_matrix()@self.rotation
            self.grasp[:3, 3] = self.center-self.grasp[:3, :3]@self.local
            high[:2, 3], check[:2, 3] = self.grasp[:2, 3], self.grasp[:2, 3]
            high[:3, :3], check[:3, :3] = self.grasp[:3, :3], self.grasp[:3, :3]
            for candidate_seed in (seed, qstart):
                try:
                    qh = self.solve(high, candidate_seed)
                    self.qc = self.solve(check, qh)
                    self.qg = self.solve(self.grasp, self.qc)
                    approach = choose_route([qstart, qh, self.qc], approach_ok)
                    break
                except ValueError as error:
                    attempts.append({'world_yaw_deg':yaw,'rejected':str(error)})
            if approach is not None:
                break
        save(self.run/f'{self.prefix}grasp_orientation_search.json', attempts)
        if approach is None:
            raise ValueError('No candidate grasp passed IK and approach clearance; physical reachability is undetermined')
        self.plans['approach_check'] = [{'kind': 'gripper', 'target_normalized': .15,
                                         'expected_raw': [8,11]}, *approach['steps']]
        self.plans['descend'] = self.descent_steps(self.qc)
        lift = self.grasp.copy(); lift[2, 3] += .06
        self.ql = self.solve(lift, self.qg)
        # Check the same wrist pose interpolation that the finite joint action uses.
        lift_route = choose_route([self.qg, self.ql], lambda q, _: (
            np.linalg.norm(self.frame_at(q)[:2, 3]-self.grasp[:2, 3]) < .008 and
            self.frame_at(q)[2, 3] >= self.grasp[2, 3]-.001))
        self.plans['grasp_lift'] = [{'kind': 'gripper', 'target_normalized': 1.0}, *lift_route['steps']]
        self.geometry.update({'roi_native': roi, 'table_uv': table_uv, 'box_uv': box_uv, 'rim_uv': rim_uv,
                              'region_depth_point_count': len(surface), 'bread_body_point_count': len(body),
                              'surface_bounds_5_95': bounds.tolist(), 'table_z': self.table_z,
                              'contact_center': self.center.tolist(), 'empirical_object_local': self.local.tolist(),
                              'grasp_wrist_target': self.grasp.tolist(), 'approach_duration_s': approach['duration_s'],
                              'grasp_world_yaw_adjustment_deg':yaw,
                              'approach_route_mode': approach['mode'], 'proof_lift_m': .06,
                              'camera_calibration_verified': False, 'rgb_depth_registration_verified': False,
                              'installed_tcp_calibration_verified': False, 'full_scene_collision_verified': False,
                              'automatic_local_visual_servo': False, 'motion_limits_changed': False})
        np.save(self.run/f'{self.prefix}bread_mask.npy', mask)
        np.save(self.run/f'{self.prefix}bread_surface_points.npy', surface)
        self.prepare_completion(self.ql)
        self.save()
        return self.plans, self.geometry

    def descent_steps(self, start):
        return choose_route([start, self.qg], lambda q, _: (
            np.linalg.norm(self.frame_at(q)[:2, 3]-self.grasp[:2, 3]) < .008 and
            self.frame_at(q)[2, 3] >= self.grasp[2, 3]-.001))['steps']

    def prepare_completion(self, held_q):
        held = self.frame_at(held_q)
        placement_center = self.box+[-.03, 0, .21]
        rows = []
        def carry_ok(q, _):
            frame = self.frame_at(q)
            point = (frame@np.r_[self.local, 1])[:3]
            if point[2] < self.table_z+.035:
                return False
            if point[0] > .89:
                return point[2] > self.rim[2]+.05 and (frame@self.corners)[2].min() > self.rim[2]+.008
            return True
        for tilt in [125, 130, 135, 140, 150]:
            target = np.eye(4)
            target[:3, :3] = (Rotation.from_euler('y', tilt, degrees=True).as_matrix() @
                              Rotation.from_euler('z', -30, degrees=True).as_matrix())
            target[:3, 3] = placement_center-target[:3, :3]@self.local
            for raise_m in [.12, .15]:
                try:
                    mid = held.copy(); mid[2, 3] += raise_m
                    qm = self.solve(mid, held_q)
                    qt = self.solve(target, qm)
                    route = choose_route([held_q, qm, qt], carry_ok)
                    release = target.copy(); release[2, 3] -= .0825
                    qr = self.solve(release, qt)
                    exit_pose = release.copy(); exit_pose[2, 3] += .06
                    qe = self.solve(exit_pose, qr)
                    # Both paths stay at the current placement XY; complete scene
                    # certification is not asserted for the empirical tool model.
                    local_ok = lambda q, _: np.linalg.norm(self.frame_at(q)[:2, 3]-target[:2, 3]) < .01
                    lower = choose_route([qt, qr], local_ok)
                    retreat = choose_route([qr, qe], local_ok)
                    back = self.return_route(qe)
                except (ValueError, RuntimeError) as error:
                    rows.append({'tilt': tilt, 'raise_m': raise_m, 'rejected': str(error)})
                    continue
                total = route['duration_s']+lower['duration_s']+retreat['duration_s']+back['duration_s']
                rows.append({'tilt': tilt, 'raise_m': raise_m, 'total_motion_s': total,
                             'route': route, 'lower': lower, 'retreat': retreat, 'back': back})
            if any('route' in row for row in rows):
                break  # Bounded orientation search: first feasible orientation.
        feasible = [row for row in rows if 'route' in row]
        if not feasible:
            save(self.run/f'{self.prefix}completion_rejections.json', rows)
            raise ValueError('No current-scene transport and return candidate passes checks')
        best = min(feasible, key=lambda row: row['total_motion_s'])
        self.plans['carry_place'] = [*best['route']['steps'], *best['lower']['steps'],
                                     {'kind':'gripper','target_normalized':.15,'expected_raw':[8,11]},
                                     *best['retreat']['steps']]
        self.plans['return_initial'] = [*best['back']['steps'],
                                        {'kind':'gripper','target_normalized':1.,'expected_raw':[119,121]}]
        self.geometry.update({'carry_route_mode': best['route']['mode'],
                              'carry_duration_s': best['route']['duration_s'],
                              'return_route_mode': best['back']['mode'],
                              'return_duration_s': best['back']['duration_s'],
                              'transport_tilt_deg': best['tilt'], 'transport_raise_m': best['raise_m']})
        save(self.run/f'{self.prefix}completion_candidates.json', rows)

    def return_route(self, start):
        rows = []
        for height in [0, .06, .09, .12]:
            try:
                if not height:
                    points = [start, self.q0]
                else:
                    seed = (np.asarray(start)+self.q0)/2
                    target = self.frame_at(seed); target[2, 3] += height
                    points = [start, self.solve(target, seed), self.q0]
                rows.append(choose_route(points, lambda q, _: (self.frame_at(q)@self.corners)[2].min() > .535))
            except (ValueError, RuntimeError):
                continue
        if not rows:
            raise ValueError('No return candidate meets sampled clearance')
        return min(rows, key=lambda row: row['duration_s'])

    def refresh(self, stage, state):
        positions = self.k.positions_from_state(state)
        self.check_reference(positions)
        self.positions = positions
        q = self.q(positions)
        if stage == 'descend':
            self.plans['descend'] = self.descent_steps(q)
        elif stage == 'grasp':
            if np.max(np.abs(q-self.qg)) > .02:
                raise ValueError('Current arm differs from the checked grasp endpoint')
            lift = choose_route([q, self.ql], lambda values, _: (
                np.linalg.norm(self.frame_at(values)[:2, 3]-self.grasp[:2, 3]) < .008 and
                self.frame_at(values)[2, 3] >= self.grasp[2, 3]-.001))
            self.plans['grasp_lift'] = [{'kind':'gripper','target_normalized':1.0}, *lift['steps']]
        elif stage == 'place':
            if np.max(np.abs(q-self.ql)) > .03:
                raise ValueError('Held arm differs from the expected proof-lift endpoint')
            self.prepare_completion(q)
        elif stage == 'return':
            route = self.return_route(q)
            self.plans['return_initial'] = [*route['steps'], {'kind':'gripper','target_normalized':1.,'expected_raw':[119,121]}]
        self.save()

    def save(self):
        save(self.run/f'{self.prefix}scene_geometry.json', self.geometry)
        for name, steps in self.plans.items():
            save(self.run/f'{self.prefix}{name}_steps.json', {'steps': steps})
