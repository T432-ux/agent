"""Conservative separation witnesses for one observed upper-arm/torso pair.

Positive support-plane gaps certify separation of the URDF primitives. Failure
to find a separating direction is a rejection, not proof of physical contact.
This supplements the controller and does not replace its collision feedback.
"""
import numpy as np

from .g1_kinematics import origin


class UpperArmTorsoClearance:
    def __init__(self, kinematics, side='left'):
        if side not in ('left', 'right'):
            raise ValueError('Choose left or right upper arm')
        self.k = kinematics
        self.arm_link = 'arm_l_link3' if side == 'left' else 'arm_r_link3'
        self.arm = self.primitives(self.arm_link)
        self.torso = self.primitives('body_link2')
        i = np.arange(128)+.5
        z = 1-2*i/128
        phi = np.pi*(1+np.sqrt(5))*i
        self.directions = np.c_[np.sqrt(1-z*z)*np.cos(phi), np.sqrt(1-z*z)*np.sin(phi), z]

    def primitives(self, name):
        link = self.k.root.find(f"link[@name='{name}']")
        if link is None:
            raise ValueError('Required collision geometry is absent')
        result = []
        for collision in link.findall('collision'):
            geometry = collision.find('geometry')
            box, cylinder = geometry.find('box'), geometry.find('cylinder')
            if box is not None:
                spec = ('box', np.fromstring(box.get('size'), sep=' ')/2)
            elif cylinder is not None:
                spec = ('cylinder', np.array([float(cylinder.get('radius')), float(cylinder.get('length'))/2]))
            else:
                raise ValueError('Unsupported collision primitive for observed pair')
            result.append((origin(collision.find('origin')), spec))
        if not result:
            raise ValueError('Required collision geometry is empty')
        return result

    @staticmethod
    def radius(spec, rotation, directions):
        local = directions@rotation
        if spec[0] == 'box':
            return np.abs(local)@spec[1]
        radial, half_length = spec[1]
        return radial*np.linalg.norm(local[:, :2], axis=1)+half_length*np.abs(local[:, 2])

    def minimum_gap(self, frames):
        gaps = []
        for arm_origin, arm_spec in self.arm:
            a = frames[self.arm_link]@arm_origin
            for torso_origin, torso_spec in self.torso:
                b = frames['body_link2']@torso_origin
                delta = a[:3, 3]-b[:3, 3]
                axes = np.r_[self.directions, a[:3, :3].T, b[:3, :3].T,
                    delta[None, :], np.cross(a[:3, 2], b[:3, :3].T)]
                norms = np.linalg.norm(axes, axis=1)
                axes = axes[norms > 1e-9]/norms[norms > 1e-9, None]
                gap = np.abs(axes@delta)-self.radius(arm_spec, a[:3, :3], axes)-self.radius(torso_spec, b[:3, :3], axes)
                gaps.append(float(gap.max()))
        return min(gaps)
