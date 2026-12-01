"""URDF forward kinematics using the robot's actual tool link transforms."""
import xml.etree.ElementTree as ET
import numpy as np
from scipy.spatial.transform import Rotation


def forward(path, positions, link):
    tree = ET.parse(path).getroot()
    transforms = {'base_link': np.eye(4)}
    remaining = list(tree.findall('joint'))
    while remaining:
        progress = False
        for joint in remaining[:]:
            parent, child = joint.find('parent').get('link'), joint.find('child').get('link')
            if parent not in transforms:
                continue
            origin = joint.find('origin')
            attrs = origin.attrib if origin is not None else {}
            transform = np.eye(4)
            transform[:3, 3] = np.fromstring(attrs.get('xyz', '0 0 0'), sep=' ')
            transform[:3, :3] = Rotation.from_euler('xyz', np.fromstring(attrs.get('rpy', '0 0 0'), sep=' ')).as_matrix()
            if joint.get('type') in ('revolute', 'continuous'):
                axis = np.fromstring(joint.find('axis').get('xyz'), sep=' ')
                axis /= np.linalg.norm(axis)
                rotation = np.eye(4)
                rotation[:3, :3] = Rotation.from_rotvec(axis * positions[joint.get('name')]).as_matrix()
                transform = transform @ rotation
            transforms[child] = transforms[parent] @ transform
            remaining.remove(joint)
            progress = True
        if not progress:
            raise ValueError('Disconnected URDF')
    matrix = transforms[link]
    return {'coordinate_frame': 'base_link', 'link': link,
            'position_m': matrix[:3, 3].tolist(),
            'quaternion_xyzw': Rotation.from_matrix(matrix[:3, :3]).as_quat().tolist(),
            'physical_tcp_verified': False}
