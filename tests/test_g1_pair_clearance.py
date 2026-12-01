import unittest

import numpy as np

from gpt_g1.desk_marker import ROOT, read
from gpt_g1.g1_kinematics import G1Kinematics
from gpt_g1.g1_pair_clearance import UpperArmTorsoClearance


class ArmPairClearanceTests(unittest.TestCase):
    def test_right_arm_uses_right_geometry_and_frames(self):
        k = G1Kinematics(ROOT / 'assets/g1/model.urdf')
        positions = read(ROOT / 'docs/reference/g1_desk_initialization_20261102.json')['positions']
        frames = k.forward(positions)
        left = UpperArmTorsoClearance(k)
        right = UpperArmTorsoClearance(k, 'right')
        self.assertGreater(right.minimum_gap(frames), .05)
        initial_left = left.minimum_gap(frames)
        displaced = dict(frames)
        displaced['arm_r_link3'] = frames['arm_r_link3'].copy()
        displaced['arm_r_link3'][:3, 3] += [1., 0., 0.]
        self.assertGreater(right.minimum_gap(displaced), right.minimum_gap(frames) + .4)
        self.assertAlmostEqual(left.minimum_gap(displaced), initial_left)
        with self.assertRaises(ValueError):
            UpperArmTorsoClearance(k, 'both')


if __name__ == '__main__':
    unittest.main()
