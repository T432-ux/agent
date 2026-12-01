"""Right-hand eraser experiment: measured targets and reviewed posture memory.

Numerical functions only. Factory transforms and partial tool clouds are not a
physical contact calibration. The user-rejected descent is never a target.
"""
from pathlib import Path
import json
import time

import cv2
import numpy as np
from scipy.spatial import cKDTree
from scipy.spatial.transform import Rotation, Slerp

from .agent_trajectory import interpolate, interpolate_scurve
from .g1_kinematics import G1Kinematics
from .g1_pair_clearance import UpperArmTorsoClearance
from .g1_perception import CameraGeometry, deproject_depth_pixels
from .desk_marker_rgbd import fit_current_table

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT/'data/20261106_141156_subtask_02_eraser_right_first'
LIMITS = dict(velocity=.1, acceleration=.15, jerk=.6)


def read(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')


def arrays(snapshot, camera, *, live=False):
    packet = snapshot['rgbd'][camera]
    profile = read(ROOT/f'assets/g1/calibration_20261105_factory_reuse/{camera}.json')
    stream = packet.get('stream_geometry', {})
    if (packet.get('source_pair_verified') is not True
            or stream.get('depth_scale_verified') is not True
            or stream.get('rgb_depth_registered') is not True):
        raise ValueError('Bound, source-paired, registered metric depth is required')
    if camera != 'head' and stream.get('sensor_serial') != profile['device_binding']['sensor_serial']:
        raise ValueError('Wrist camera identity changed')
    if live and not 0 <= time.monotonic()-packet['captured_monotonic_s'] <= .35:
        raise ValueError('RGB-D expired before measurement')
    rgb = cv2.imread(packet['rgb_artifact'])
    raw = np.load(packet['depth_artifact'], allow_pickle=False)
    cam = CameraGeometry(**profile['camera_geometry'])
    if (rgb is None or rgb.shape[:2] != raw.shape or raw.dtype != np.dtype('<u2')
            or raw.shape != (cam.height, cam.width)
            or abs(packet['depth_scale_m']-cam.depth_scale_m) > 1e-8):
        raise ValueError('Depth arrays/profile disagree')
    k = G1Kinematics(ROOT/'assets/g1/model.urdf')
    positions = k.positions_from_state(snapshot['observation']['state'])
    transform = k.forward(positions)[profile['mount_link']]@np.array(profile['link_from_camera'])
    return packet, profile, cam, rgb, raw.astype(float)*packet['depth_scale_m'], transform


def points(mask, depth, camera, transform):
    y, x = np.where(mask & (depth > .035) & (depth < 2.5))
    pc = deproject_depth_pixels(np.c_[x, y], depth[y, x], camera)
    return pc@transform[:3, :3].T+transform[:3, 3], pc, np.c_[x, y]


def locate(snapshot, camera, *, prior=None, held=False, live=False):
    packet, profile, cam, rgb, depth, transform = arrays(snapshot, camera, live=live)
    hsv = cv2.cvtColor(rgb, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array([12, 48, 60]), np.array([43, 255, 255]))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    candidates = []
    for i in range(1, count):
        if not 100 <= stats[i, cv2.CC_STAT_AREA] <= 18000:
            continue
        inner = cv2.erode((labels == i).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        base, pc, uv = points(inner, depth, cam, transform)
        if len(base) < 80 or len(base)/max(1, inner.sum()) < .55:
            continue
        center = np.median(base, axis=0)
        _, _, axes = np.linalg.svd(base-center, full_matrices=False)
        extent = np.ptp(np.percentile((base-center)@axes.T, [5, 95], axis=0), axis=0)
        # A printed book outline can share the eraser color and length, but
        # lacks the solid block's transverse extent in metric depth.
        if not .018 <= extent[0] <= .075 or not .006 <= extent[1] <= .045:
            continue
        if not held and not (.45 < center[0] < .9 and -.38 < center[1] < .15 and .38 < center[2] < .52):
            continue
        if held and not .065 < np.median(pc[:, 2]) < .21:
            continue
        if held:
            in_link = (np.array(profile['link_from_camera'])@np.r_[np.median(pc,axis=0),1])[:3]
            if np.linalg.norm(in_link-np.array([.01,.005,.16])) > .045:
                continue
        distance = float(np.linalg.norm(center-np.asarray(prior))) if prior is not None else 0.
        if prior is not None and distance > .12:
            continue
        candidates.append((distance, -len(base), center, pc, uv, inner, extent, axes[0]))
    if not candidates:
        raise ValueError(f'No depth-supported eraser in {camera}')
    candidates.sort(key=lambda row: row[:2])
    if len(candidates) > 1 and (prior is None or candidates[1][0]-candidates[0][0] < .02):
        raise ValueError('Eraser localization is ambiguous')
    _, _, center, pc, uv, inner, extent, axis = candidates[0]
    report = dict(camera=camera, center_base_m=center.tolist(), center_camera_m=np.median(pc, axis=0).tolist(),
                  center_uv=np.median(uv, axis=0).tolist(), axis_base=axis.tolist(), extent_m=extent.tolist(),
                  valid_pixels=len(pc), source_pair_verified=True, source_gap_ns=packet['pairing'].get('source_gap_ns'),
                  captured_monotonic_s=packet['captured_monotonic_s'], rgb_artifact=packet['rgb_artifact'],
                  source='measured_rgbd', absolute_contact_geometry_accepted=False)
    if not held:
        ring = cv2.dilate(inner.astype(np.uint8), np.ones((81, 81), np.uint8)) > 0
        ring &= ~(cv2.dilate(inner.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0)
        ring &= (hsv[:, :, 1] < 50) & (hsv[:, :, 2] > 85)
        surface, _, _ = points(ring, depth, cam, transform)
        surface = surface[(np.linalg.norm(surface[:, :2]-center[:2], axis=1) < .12)
                          & (surface[:, 2] < center[2]+.008) & (surface[:, 2] > center[2]-.06)]
        plane, quality = fit_current_table(surface)
        height = float(center[2]-np.r_[center[:2], 1]@plane)
        if not .004 <= height <= .038:
            raise ValueError('Eraser/table height inconsistent')
        report.update(table_plane_base=plane.tolist(), table_quality=quality, object_height_m=height)
    return report


def observed_scene(snapshot):
    _, _, cam, rgb, depth, transform = arrays(snapshot, 'head')
    mask = np.zeros(depth.shape, bool); mask[::4, ::4] = True
    cloud, _, _ = points(mask, depth, cam, transform)
    return cloud[(cloud[:, 0] > .48) & (cloud[:, 0] < 1.25) & (abs(cloud[:, 1]) < .5)
                 & (cloud[:, 2] > .39) & (cloud[:, 2] < .96)]


class EraserPlanner:
    def __init__(self, snapshot, *, source_prior=None):
        self.k = G1Kinematics(ROOT/'assets/g1/model.urdf')
        self.pair = UpperArmTorsoClearance(self.k, 'right')
        self.positions = self.k.positions_from_state(snapshot['observation']['state'])
        self.home_q = np.array(snapshot['poses']['right']['joint_positions_rad'])
        self.home_w = np.array(snapshot['poses']['right']['base_from_link'])
        self.old_home = read(REFERENCE/'execution/initial.json')
        self.approved = read(REFERENCE/'continuation_142054/execution/wrist_relative_alignment_above_eraser.json')
        approved_prior = read(REFERENCE/'continuation_142054/execution/oblique_eraser_localization.json')['base_percentiles'][1]
        self.approved_loc = locate(self.approved, 'hand_right', prior=approved_prior)
        self.old_head = locate(self.old_home, 'head')
        self.source = locate(snapshot, 'head', prior=source_prior)
        self.plane = np.array(self.source['table_plane_base'])
        self.open_cloud = np.load(REFERENCE/'execution/open_tool_cloud_link.npy', allow_pickle=False)
        self.held_cloud = np.load(REFERENCE/'continuation_142054/execution/held_eraser_and_tool_cloud_link.npy', allow_pickle=False)
        self.cloud = self.open_cloud
        # Partial cloud previously missed a passive pad by about 8 mm. Retain a
        # 20 mm visible-surface gap on approach; do not treat it as calibration.
        self.camera_mount = np.array(read(ROOT/'assets/g1/calibration_20261105_factory_reuse/hand_right.json')['link_from_camera'])
        self.scene = observed_scene(snapshot)
        self.tree = cKDTree(self.scene)
        delta = np.array(self.source['center_base_m'])-self.old_head['center_base_m']
        if np.linalg.norm(delta[:2]) > .10 or abs(delta[2]) > .025:
            raise ValueError('Scene requires a new approach family, beyond local adaptation')
        self.approach_goal = np.array(self.approved['poses']['right']['base_from_link'])
        self.approach_goal[:3, 3] += delta+[0, 0, .04]
        self.release_w = np.array(read(REFERENCE/'continuation_144931/execution/nearby_shallow_shelf_release_hover.json')['poses']['right']['base_from_link'])
        self.release_q = np.array(read(REFERENCE/'continuation_144931/execution/nearby_shallow_shelf_release_hover.json')['poses']['right']['joint_positions_rad'])
        self.carry_w = np.array(read(REFERENCE/'continuation_144931/execution/carry_observation_rebound_live_state.json')['poses']['right']['base_from_link'])
        self.carry_q = np.array(read(REFERENCE/'continuation_144931/execution/carry_observation_rebound_live_state.json')['poses']['right']['joint_positions_rad'])
        # Check the actual rack remains near the demonstrated shelf; a changed
        # shelf is an explicit replan, not silent replay.
        self.reference_rack = self.rack_points(observed_scene(self.old_home))
        self.check_shelf()

    @staticmethod
    def rack_points(cloud):
        return cloud[(cloud[:, 0] > .9) & (cloud[:, 0] < 1.18) & (cloud[:, 1] > -.025)
                     & (cloud[:, 1] < .30) & (cloud[:, 2] > .54)]

    def check_shelf(self):
        old_rack, rack = self.reference_rack, self.rack_points(self.scene)
        if min(len(old_rack), len(rack)) < 100:
            raise ValueError('Insufficient current shelf depth')
        distances, _ = cKDTree(rack).query(old_rack)
        self.shelf_match_p80 = float(np.percentile(distances, 80))
        if self.shelf_match_p80 > .018:
            raise ValueError('Current shelf differs from the demonstrated placement region')

    def refresh_scene(self, snapshot, localization):
        """Replace obstacle geometry at handoff, including the newly placed pen."""
        self.scene = observed_scene(snapshot)
        self.tree = cKDTree(self.scene)
        self.plane = np.asarray(localization['table_plane_base'])
        self.check_shelf()

    def wrist(self, q):
        return self.k.forward(dict(self.positions, **dict(zip(self.k.names['right'], q))))['arm_right_link7']

    def ik_route(self, q0, goals, subdivisions=3):
        q = np.array(q0); current = self.wrist(q); route = []
        for goal in goals:
            slerp = Slerp([0, 1], Rotation.from_matrix([current[:3, :3], goal[:3, :3]]))
            for a in np.linspace(0, 1, subdivisions+1)[1:]:
                target = np.eye(4)
                target[:3, 3] = (1-a)*current[:3, 3]+a*goal[:3, 3]
                target[:3, :3] = slerp([a]).as_matrix()[0]
                q = self.k.inverse(target, self.positions, 'right', np.eye(4), seed=q)
                if q[3] > 1.63:
                    raise ValueError('Right joint 4 exceeds observed working cap')
                route.append(q.tolist())
            current = goal
        return route

    @staticmethod
    def curve(q0, route, timing):
        curve = (interpolate_scurve if timing == 'scurve' else interpolate)(np.asarray([q0, *route]).tolist(), coordinate_unit='radian', **LIMITS)
        if timing == 'bounded_subdivision':
            curve = curve.tightened()
        return curve

    def check(self, q0, route, *, approach=False, plane=None, source=None, margin=.020, timing='bounded_subdivision', held_cloud=None, curve=None):
        curve = self.curve(q0, route, timing) if curve is None else curve
        plane = self.plane if plane is None else np.asarray(plane)
        source = np.asarray(self.source['center_base_m'] if source is None else source)
        rows = []
        cloud = self.open_cloud if held_cloud is None else np.concatenate([self.open_cloud, held_cloud])
        low, high = np.asarray(self.k.limits('right'))
        # Source eraser is an intended contact; neutral table gets a separate
        # plane check. All other observed surfaces remain obstacles.
        obstacle = self.scene[(self.scene[:, 2]-np.c_[self.scene[:, :2], np.ones(len(self.scene))]@self.plane > .025)
                              & (np.linalg.norm(self.scene-source, axis=1) > .075)]
        tree = cKDTree(obstacle)
        for t in np.linspace(0, curve.duration_s, max(101, int(curve.duration_s*25))):
            q = np.array(curve.sample(float(t)))
            if np.any(q < low) or np.any(q > high) or q[3] > 1.63:
                raise ValueError('Joint range guard')
            frames = self.k.forward(dict(self.positions, **dict(zip(self.k.names['right'], q))))
            w = frames['arm_right_link7']; pts = cloud@w[:3, :3].T+w[:3, 3]
            c = (w@self.camera_mount)[:3, 3]
            tool_gap = float(np.min(pts[:, 2]-np.c_[pts[:, :2], np.ones(len(pts))]@plane))
            camera_gap = float(c[2]-np.r_[c[:2], 1]@plane-.055*np.linalg.norm(np.r_[-plane[:2], 1]))
            rot = float(Rotation.from_matrix(self.home_w[:3, :3].T@w[:3, :3]).magnitude())
            scene_gap = float(tree.query(pts[::3])[0].min())
            camera_scene = float(tree.query(c)[0]-.055)
            rows.append([self.pair.minimum_gap(frames), tool_gap, camera_gap, c[2]-w[2, 3],
                         np.linalg.norm(w[:3, 3]-frames['arm_left_link7'][:3, 3]), scene_gap, camera_scene, rot])
        vals = np.array(rows); mins = vals.min(axis=0)
        checks = dict(zip(('torso_gap_m','tool_table_gap_m','camera_table_gap_m','camera_above_wrist_m',
                          'wrist_separation_m','observed_obstacle_gap_m','camera_obstacle_gap_m'), mins[:7].tolist()))
        checks.update(max_home_rotation_deg=float(np.rad2deg(vals[:, 7].max())), duration_s=curve.duration_s,
                      full_scene_collision_verified=False, partial_tool_cloud=True, timing=timing)
        if (mins[0] < .005 or mins[1] < margin or mins[2] < .05 or mins[4] < .22
                or mins[5] < .012 or mins[6] < .015
                or (approach and (mins[3] < .01 or vals[:, 7].max() > np.deg2rad(75)))):
            raise ValueError('Path clearance rejected: '+json.dumps(checks))
        return checks

    def plan(self, q0, route, **kwargs):
        # Rank identical candidates by their cheap timing calculation first.
        # Full geometry is still checked for every selected path; a rejected
        # fastest candidate falls back to the next, preserving previous choice.
        failures = []
        candidates = [(self.curve(q0, route, timing), timing) for timing in ('bounded_subdivision','scurve')]
        for curve, timing in sorted(candidates, key=lambda c: c[0].duration_s):
            try:
                checks = self.check(q0, route, timing=timing, curve=curve, **kwargs)
                return {'steps':[{'kind':'joint_path','waypoints_rad':route,'trajectory_timing':timing,'timeout_s':5}],
                        'checks':checks,'checked_start_joints':np.asarray(q0).tolist()}
            except ValueError as exc:
                failures.append(str(exc))
        raise ValueError('; '.join(failures))

    def approach(self):
        return self.plan(self.home_q, self.ik_route(self.home_q, [self.approach_goal], 4), approach=True, margin=.04)

    def grasp_goal(self, snapshot, localization):
        # Transfer the user-approved surface-to-wrist displacement, never the
        # later 18 mm lower posture that pressed the table.
        old = np.array(self.approved['poses']['right']['base_from_link'])
        goal = old.copy()
        goal[:3, 3] += np.array(localization['center_base_m'])-self.approved_loc['center_base_m']
        # A changed object thickness must not reduce approved table clearance.
        old_plane = np.array(self.approved_loc['table_plane_base'])
        plane = np.array(localization['table_plane_base'])
        old_gap = old[2, 3]-np.r_[old[:2, 3], 1]@old_plane
        goal[2, 3] = max(goal[2, 3], float(np.r_[goal[:2, 3], 1]@plane+old_gap))
        return goal

    def transfer(self, q0, held_cloud=None):
        current = self.wrist(q0)
        mid = current.copy(); mid[:3, 3] = [.77, -.15, .73]
        mid[:3, :3] = Slerp([0, 1], Rotation.from_matrix([current[:3, :3], self.carry_w[:3, :3]]))([.5]).as_matrix()[0]
        route = self.ik_route(q0, [mid, self.carry_w, self.release_w], 3)
        return self.plan(q0, route, margin=.020, held_cloud=held_cloud)

    def returning(self, q0):
        entry = self.ik_route(q0, [self.carry_w], 3)
        try:
            return self.plan(q0, [*entry, self.home_q.tolist()], margin=.06)
        except ValueError as direct_error:
            # Keep observed surfaces in the scene even if their classification
            # is uncertain. Route over them rather than removing points or
            # relaxing the clearance checks to match the previous trial.
            failures=[str(direct_error)]
            for height in (.86,.89):
                mid=self.home_w.copy()
                mid[:3,3]=[self.carry_w[0,3],self.carry_w[1,3],height]
                mid[:3,:3]=Slerp([0,1],Rotation.from_matrix([self.carry_w[:3,:3],self.home_w[:3,:3]]))([.6]).as_matrix()[0]
                try:
                    route=self.ik_route(q0,[self.carry_w,mid],3)+[self.home_q.tolist()]
                    plan=self.plan(q0,route,margin=.06)
                    plan['raised_return_via_m']=mid[:3,3].tolist()
                    return plan
                except ValueError as exc:
                    failures.append(str(exc))
            raise ValueError('; '.join(failures))

