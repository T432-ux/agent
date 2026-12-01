"""Current-image marker localization and reference-constrained G1 paths.

The successful supervised trial supplies empirical geometry, not a calibrated
TCP or a full-scene collision model. No robot transport is imported here.
"""
from pathlib import Path
import json

import numpy as np
from PIL import Image
from scipy import ndimage
from scipy.spatial.transform import Rotation

from .agent_trajectory import interpolate, interpolate_scurve
from .g1_kinematics import G1Kinematics

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = ROOT / 'runs/g1_desk_marker_20261102_01'
LIMITS = dict(velocity=.1, acceleration=.15, jerk=.6)


def read(path):
    return json.loads(Path(path).read_text())


def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')


def marker_region(rgb, roi=(330, 330, 440, 500)):
    """Locate the elongated dark marker in an explicitly reviewed image region."""
    rgb = np.asarray(rgb)
    x0, y0, x1, y1 = roi
    if rgb.shape != (600, 960, 3) or not (0 <= x0 < x1 <= 960 and 0 <= y0 < y1 <= 600):
        raise ValueError('Expected the reviewed 960x600 head view and a valid ROI')
    gray = rgb.astype(float).mean(axis=2)
    mask = gray[y0:y1, x0:x1] < 100
    mask = ndimage.binary_fill_holes(ndimage.binary_closing(mask, iterations=2))
    labels, count = ndimage.label(mask)
    candidates = []
    for label in range(1, count+1):
        y, x = np.nonzero(labels == label)
        if not 400 <= len(x) <= 3500:
            continue
        if x.min() <= 2 or y.min() <= 2 or x.max() >= x1-x0-3 or y.max() >= y1-y0-3:
            continue
        xy = np.c_[x+x0, y+y0].astype(float)
        values, vectors = np.linalg.eigh(np.cov(xy.T))
        if values[0] <= 0 or values[1]/values[0] < 15:
            continue
        axis = vectors[:, 1]
        if axis[1] > 0:
            axis = -axis
        center = xy.mean(axis=0)
        projection = (xy-center)@axis
        low, high = np.quantile(projection, [.01, .99])
        if not 75 <= high-low <= 160:
            continue
        center = center + (low+high)/2*axis
        candidates.append({'center_uv':center.tolist(), 'axis_uv':axis.tolist(),
                           'length_px':float(high-low), 'area_px':len(x),
                           'bbox':[int(x.min()+x0), int(y.min()+y0), int(x.max()+x0+1), int(y.max()+y0+1)]})
    if len(candidates) != 1:
        raise ValueError(f'Expected one unambiguous marker; found {len(candidates)}')
    return candidates[0]


def rack_region(rgb):
    gray = np.asarray(rgb, dtype=float).mean(axis=2)
    mask = gray[15:330, 290:600] < 95
    labels, count = ndimage.label(ndimage.binary_closing(mask, iterations=2))
    if not count:
        raise ValueError('Rack outline unavailable')
    label = 1+np.argmax(np.bincount(labels.ravel())[1:])
    y, x = np.nonzero(labels == label)
    box = np.array([x.min()+290, y.min()+15, x.max()+291, y.max()+16])
    if box[2]-box[0] < 230 or box[3]-box[1] < 250:
        raise ValueError('Rack outline incomplete')
    return box


def path(points, fast=True):
    curve = interpolate(np.asarray(points, dtype=float).tolist(), coordinate_unit='radian', **LIMITS)
    return curve.tightened() if fast else curve


class MarkerPlanner:
    def __init__(self, observation, frame, *, roi=(330,330,440,500), scurve=False, kinematics=None):
        self.scurve=scurve
        self.k = kinematics if kinematics is not None else G1Kinematics(ROOT/'assets/g1/model.urdf')
        self.positions = self.k.positions_from_state(observation['state'])
        self.initial = dict(self.positions)
        self.q0 = self.q(self.positions)
        self.reference = read(REFERENCE/'initialization.json')
        previous = self.k.positions_from_state(self.reference['observation']['state'])
        for name in ('idx01_body_joint1','idx02_body_joint2','idx11_head_joint1','idx12_head_joint2'):
            if abs(self.positions[name]-previous[name]) > .002:
                raise ValueError('Head/waist changed; reference image projection needs updating')
        self.old_rgb = np.array(Image.open(self.reference['images']['head']['view_artifact']).convert('RGB'))
        self.rgb = np.array(Image.open(frame['view_artifact']).convert('RGB'))
        old = marker_region(self.old_rgb, roi)
        new = marker_region(self.rgb, roi)
        self.plane = np.array(read(REFERENCE/'geometry_initial.json')['table_plane_z_ax_by_c'])
        self.camera = np.array(read(REFERENCE/'base_camera.json'))
        self.intrinsic = read(ROOT/'assets/g1/head_intrinsic_ours.json')['intrinsic']
        old_center = self.project(old['center_uv'])
        new_center = self.project(new['center_uv'])
        def angle(region):
            center = np.array(region['center_uv']); axis = np.array(region['axis_uv'])
            vector = self.project(center+axis*30)-self.project(center-axis*30)
            return np.arctan2(vector[1], vector[0])
        yaw = float(np.arctan2(np.sin(angle(new)-angle(old)), np.cos(angle(new)-angle(old))))
        if abs(yaw) > np.deg2rad(20) or abs(new['length_px']/old['length_px']-1) > .15:
            raise ValueError('Marker orientation/scale is outside the reviewed local adaptation')
        self.delta = new_center-old_center
        self.old_rack, self.new_rack = rack_region(self.old_rgb), rack_region(self.rgb)
        if np.max(abs((self.new_rack-self.old_rack)[2:]-(self.new_rack-self.old_rack)[:2])) > 3:
            raise ValueError('Rack shape/view changed; placement geometry needs review')
        shift = ((self.new_rack-self.old_rack)[:2]+(self.new_rack-self.old_rack)[2:])/2
        self.rack_delta = self.project(np.array([350.,45.])+shift, height=.73)-self.project([350.,45.],height=.73)
        self.grasp_reference = np.array(read(REFERENCE/'snapshot_181505_fa0511.json')['poses']['left']['base_from_link'])
        rotation = Rotation.from_euler('z', yaw).as_matrix()
        self.grasp = self.grasp_reference.copy()
        self.grasp[:3,:3] = rotation@self.grasp[:3,:3]
        self.grasp[:3,3] = new_center + rotation@(self.grasp_reference[:3,3]-old_center)
        self.contact_local = (np.linalg.inv(self.grasp_reference)@np.r_[old_center,1])[:3]
        old_axis = self.project(np.array(old['center_uv'])+np.array(old['axis_uv'])*30)-old_center
        old_axis /= np.linalg.norm(old_axis)
        self.pen_axis_local = self.grasp_reference[:3,:3].T@old_axis
        self.horizontal = np.array(read(REFERENCE/'snapshot_182420_bc0bbf.json')['poses']['left']['base_from_link'])
        self.horizontal[:3,3] += self.delta
        self.release = np.array(read(REFERENCE/'snapshot_183458_a3a0f2.json')['poses']['left']['base_from_link'])
        self.release[:3,3] += self.rack_delta
        self.report = {'reference':'runs/g1_desk_marker_20261102_01','marker_reference':old,'marker_current':new,
                       'marker_delta_m':self.delta.tolist(),'marker_yaw_delta_deg':float(np.rad2deg(yaw)),
                       'rack_delta_m':self.rack_delta.tolist(),'rack_reference_bbox':self.old_rack.tolist(),
                       'rack_current_bbox':self.new_rack.tolist(),'grasp_wrist':self.grasp.tolist(),
                       'placement_wrist':self.release.tolist(),'empirical_contact_local':self.contact_local.tolist(),
                       'uses_current_image':True,'absolute_reference_joint_replay':False,
                       'tcp_calibration_verified':False,'full_scene_collision_checked':False}
        self.plans = {}

    def project(self, uv, height=None):
        u,v = np.asarray(uv)*4/3
        intrinsic = self.intrinsic
        ray = self.camera[:3,:3]@np.array([(u-intrinsic['ppx'])/intrinsic['fx'],(v-intrinsic['ppy'])/intrinsic['fy'],1.])
        camera = self.camera[:3,3]
        a,b,c = self.plane if height is None else [0.,0.,height]
        if height is None:
            c += .015  # Same-object relative localization above the recorded table.
        distance = (a*camera[0]+b*camera[1]+c-camera[2])/(ray[2]-a*ray[0]-b*ray[1])
        if distance <= 0:
            raise ValueError('Object ray does not intersect the forward support plane')
        return camera+distance*ray

    def q(self, positions):
        return np.array([positions[name] for name in self.k.names['left']])

    def frame(self, q):
        return self.frames(q)['arm_left_link7']

    def frames(self, q):
        return self.k.forward(dict(self.positions, **dict(zip(self.k.names['left'], q))))

    def check_extra_frames(self, frames, phase):
        return None

    def solve(self, pose, seed):
        return self.k.inverse(pose,self.positions,'left',np.eye(4),seed=seed)

    def refresh(self, state):
        positions = self.k.positions_from_state(state)
        for name in ('idx01_body_joint1','idx02_body_joint2','idx11_head_joint1','idx12_head_joint2'):
            if abs(positions[name]-self.initial[name]) > .002:
                raise ValueError('Head/waist reference changed during task')
        self.positions = positions
        return self.q(positions)

    def check(self, curve, phase, *, held=False, vertical=None):
        if phase == 'proof_lift' and (not held or vertical is None):
            raise ValueError('Proof lift requires a held object and a vertical corridor')
        low, high = np.array(self.k.limits('left'))
        minimum = float('inf')
        pair_minimum = float('inf')
        escape_highs = None
        for t in np.linspace(0,curve.duration_s,max(121,40*len(curve.waypoints))):
            q = np.array(curve.sample(float(t)))
            if np.any(q < low) or np.any(q > high) or q[5] > 1.64:
                raise ValueError(f'{phase}: joint path exceeds the reviewed working posture')
            frames = self.frames(q)
            frame = frames['arm_left_link7']
            extra = self.check_extra_frames(frames, phase)
            if extra is not None:
                pair_minimum = min(pair_minimum, extra)
            center = frame[:3,:3]@self.contact_local+frame[:3,3]
            ends = [center]
            if held:
                axis = frame[:3,:3]@self.pen_axis_local
                half_length=getattr(self,'held_half_length_m',.065)
                if not .065<=half_length<=.13:
                    raise ValueError('Held-object envelope must contain the original marker geometry')
                ends = [center-half_length*axis,center+half_length*axis]
            clearances = []
            for point in ends:
                table = self.plane@[point[0],point[1],1.]
                clearance = point[2]-table
                clearances.append(clearance)
                minimum = min(minimum,clearance)
                if clearance < (-.003 if phase in ('grasp', 'proof_lift') else .012):
                    raise ValueError(f'{phase}: empirical object/table clearance {clearance:.4f} m')
                if held and phase=='carry' and point[0] > 1.015 and point[2] < .755:
                    raise ValueError('Carry path lowers the pen before clearing the rack rim')
                if phase=='return' and point[0]>1.015:
                    released=self.release[:3,:3]@self.contact_local+self.release[:3,3]
                    if point[2]<released[2]-.003:
                        raise ValueError('Return descends while still over the rack')
            if vertical is not None and np.linalg.norm(frame[:2,3]-vertical[:2,3]) > .002:
                raise ValueError(f'{phase}: descent path leaves its vertical corridor')
            if phase == 'proof_lift':
                if np.linalg.norm(frame[:3, :3]-vertical[:3, :3]) > .01:
                    raise ValueError('Proof lift changes the contact orientation')
                if escape_highs is not None and np.any(np.asarray(clearances) < escape_highs-.001):
                    raise ValueError('Proof lift lowers the object toward the table')
                escape_highs = np.asarray(clearances) if escape_highs is None else np.maximum(escape_highs, clearances)
        if phase == 'proof_lift' and min(clearances) < .012:
            raise ValueError('Proof lift must finish with free-space object clearance')
        result = {'duration_s':curve.duration_s,'minimum_empirical_table_clearance_m':minimum,
                  'full_scene_collision_checked':False}
        if np.isfinite(pair_minimum):
            result['minimum_upper_arm_torso_separation_m'] = pair_minimum
        return result

    def transport_steps(self):
        """One submission, preserving timing and stops of each checked segment."""
        import copy
        steps = []
        for name in ('clearance', 'carry', 'lower'):
            timing = ('scurve' if name == 'carry' and self.scurve else
                      'conservative' if name == 'lower' and not self.scurve else 'bounded_subdivision')
            for original in self.plans[name]['steps']:
                step = copy.deepcopy(original)
                if step['kind'] in ('joint_path', 'cartesian_delta'):
                    step['trajectory_timing'] = timing
                steps.append(step)
        return steps

    def route(self, points, phase, *, held=False):
        points = np.array(points)
        if self.scurve:
            curve=interpolate_scurve(points.tolist(),coordinate_unit='radian',**LIMITS)
            check=self.check(curve,phase,held=held)
            return {'mode':'scurve_required_waypoints','duration_s':curve.duration_s,'checks':[check],
                    'steps':[{'kind':'joint_path','waypoints_rad':points[1:].tolist(),'timeout_s':5}]}
        balanced = [points[0]]
        for a,b in zip(points,points[1:]):
            count = max(1,int(np.ceil(np.max(abs(b-a))/.25)))
            balanced.extend(a+(b-a)*i/count for i in range(1,count+1))
        candidates=[]
        for name,groups in [('balanced_continuous',[balanced]),('stop_at_clearance_waypoints',[[a,b] for a,b in zip(points,points[1:])])]:
            try:
                curves=[path(group) for group in groups]
                checks=[self.check(curve,phase,held=held) for curve in curves]
                candidates.append({'mode':name,'duration_s':sum(c.duration_s for c in curves),
                                   'checks':checks,'steps':[{'kind':'joint_path','waypoints_rad':np.array(group[1:]).tolist(),'timeout_s':5} for group in groups]})
            except ValueError:
                continue
        if not candidates:
            raise ValueError(f'No checked {phase} route')
        return min(candidates,key=lambda r:r['duration_s'])

    def build(self):
        qref = np.array(read(REFERENCE/'snapshot_181505_fa0511.json')['poses']['left']['joint_positions_rad'])
        hover = self.grasp.copy(); hover[2,3] += .08
        qh = self.solve(hover,qref)
        self.plans['approach'] = self.route([self.q0,qh],'approach')
        self.plans['approach']['steps'].insert(0,{'kind':'gripper','target_normalized':.5,'expected_raw':[42,47],'timeout_s':4})
        descent=[qh]; seed=qh
        for dz in [.06,.04,.02,0.]:
            target=self.grasp.copy();target[2,3]+=dz;seed=self.solve(target,seed);descent.append(seed)
        curve=path(descent,fast=self.scurve)
        self.check(curve,'grasp',vertical=self.grasp)
        self.plans['grasp']={'duration_s':curve.duration_s,'steps':[{'kind':'joint_path','waypoints_rad':np.array(descent[1:]).tolist(),'timeout_s':5},
                                    {'kind':'gripper','target_normalized':1.,'timeout_s':4},
                                    {'kind':'cartesian_delta','delta_xyz_m':[0,0,.03],'timeout_s':5}]}
        held=self.grasp.copy();held[2,3]+=.03
        qheld=self.solve(held,seed)
        self.plan_carry(qheld)
        self.plan_return(self.qrelease)
        return self.plans

    def placement_hover_candidates(self,hover):
        seed=np.array(read(REFERENCE/'snapshot_183928_dd49b7.json')['poses']['left']['joint_positions_rad'])
        yield self.solve(hover,seed)

    def plan_carry(self, qheld, *, hover_only=False, hover_height_m=.04):
        if not .04<=hover_height_m<=.12:
            raise ValueError('Invalid placement observation height')
        # Preserve the grasp orientation while lifting away from nearby items.
        # Do not blend the wrist rotation into this vertical clearance segment.
        held = self.frame(qheld)
        lifted = [qheld]
        seed = qheld
        for dz in (.02, .04):
            target = held.copy(); target[2,3] += dz
            seed = self.solve(target, seed); lifted.append(seed)
        clearance_curve = path(lifted)
        clearance_check = self.check(clearance_curve, 'clearance', held=True, vertical=held)
        self.plans['clearance'] = {'duration_s': clearance_curve.duration_s,
            'vertical_lift_m': .04, 'checks': [clearance_check],
            'steps': [{'kind': 'joint_path', 'waypoints_rad': np.array(lifted[1:]).tolist(), 'timeout_s': 5}]}
        qhorizontal=self.solve(self.horizontal,np.array(read(REFERENCE/'snapshot_182420_bc0bbf.json')['poses']['left']['joint_positions_rad']))
        hover=self.release.copy();hover[2,3]+=hover_height_m
        failures=[]
        for qhover in self.placement_hover_candidates(hover):
            try:
                self.plans['carry']=self.route([lifted[-1],qhorizontal,qhover],'carry',held=True)
                break
            except (ValueError,RuntimeError) as exc:failures.append(str(exc))
        else:raise ValueError('No checked placement hover branch: '+'; '.join(failures))
        self.report['placement_hover_rejected_paths']=failures
        if hover_only:
            self.plans.pop('lower',None)
            self.qrelease=qhover
            return
        points=[qhover];seed=qhover
        for dz in [.02,0.]:
            target=self.release.copy();target[2,3]+=dz;seed=self.solve(target,seed);points.append(seed)
        self.qrelease=seed
        curve=path(points,fast=self.scurve);self.check(curve,'place',held=True,vertical=self.release)
        self.plans['lower']={'duration_s':curve.duration_s,'steps':[{'kind':'joint_path','waypoints_rad':np.array(points[1:]).tolist(),'timeout_s':5}]}

    def plan_return(self, qrelease):
        up=self.frame(qrelease);up[2,3]+=.04;qup=self.solve(up,qrelease)
        if self.scurve:
            self.plans['return']=self.route([qrelease,qup,self.q0],'return')
        else:
            back=up.copy();back[0,3]-=.06;qback=self.solve(back,qup)
            self.plans['return']=self.route([qrelease,qup,qback,self.q0],'return')
        self.plans['return']['steps'].insert(0,{'kind':'gripper','target_normalized':.5,'expected_raw':[42,47],'timeout_s':4})
        self.plans['return']['steps'].append({'kind':'gripper','target_normalized':1.,'expected_raw':[119,121],'timeout_s':4})
