"""Analytic and image-space invariants for the planar push controller."""

from math import pi, cos, sin
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_dojo.arm import Arm, Blocked, TABLE, wrap  # noqa: E402
from rua_slide.geometry import polygon, rotation, Uncertain  # noqa: E402
from rua_steer.edges import axis, support  # noqa: E402
from rua_steer.curves import join, Leg, trace  # noqa: E402
from rua_steer.trim import central_plane  # noqa: E402
from rua_steer.wrist import approach, SLOPE  # noqa: E402


def shape(turn=0.0, offset=(0, 0)):
    # Distinct scale and aspect from the development images.
    points = np.array(
        [
            [-0.058, -0.013],
            [0.008, -0.013],
            [0.008, -0.039],
            [0.032, -0.039],
            [0.032, 0.039],
            [0.008, 0.039],
            [0.008, 0.013],
            [-0.058, 0.013],
        ]
    )
    return polygon(points @ rotation(turn).T + offset)


class PairTests(unittest.TestCase):
    def test_distinct_edges_can_form_two_level_supports(self):
        for angle in [-0.37, 0.1, 0.55, 1.72, 2.91]:
            g = support(shape(angle, (0.17, -0.126)))
            with self.subTest(angle=angle):
                self.assertLess(abs(wrap(g.heading - angle, pi)), 1.0e-5)
                self.assertAlmostEqual(sum(g.normal), -0.024, places=5)
                self.assertGreater(g.half_span, 0.019)
                self.assertLess(g.half_span, 0.034)

    def test_regular_rectangle_is_supported(self):
        plate = polygon(
            [[-0.039, -0.042], [0.039, -0.042], [0.039, 0.042], [-0.039, 0.042]]
        )
        side = support(plate)
        self.assertGreater(side.half_span, 0.025)
        self.assertLess(abs(side.normal[0] - side.normal[1]), 1.0e-5)

    def test_too_narrow_for_the_pair(self):
        x = polygon(
            [[-0.016, -0.016], [0.016, -0.016], [0.016, 0.016], [-0.016, 0.016]]
        )
        with self.assertRaises(Uncertain):
            support(x)

    def test_cross_motion_needs_a_clear_central_strip(self):
        # A central notch too small for a pair still blocks either pad.
        p = polygon(
            [
                [-0.04, -0.03],
                [-0.004, -0.03],
                [-0.004, -0.01],
                [0.004, -0.01],
                [0.004, -0.03],
                [0.04, -0.03],
                [0.04, 0.03],
                [-0.04, 0.03],
            ]
        )
        self.assertIsNone(central_plane(p, pi / 2))
        self.assertIsNotNone(central_plane(p, -pi / 2))


class CircleTests(unittest.TestCase):
    def test_analytic_paths_close_on_target(self):
        rng = np.random.default_rng(7347)
        bends = reverse = 0
        for _ in range(60):
            start, goal = rng.uniform(-0.13, 0.13, (2, 2))
            a, b = rng.uniform(-pi, pi, 2)
            paths = list(join(start, goal, a, b, 0.082))
            self.assertGreaterEqual(len(paths), 4)
            for p in paths:
                pos, yaw = start, a
                for leg in p:
                    pos, yaw = leg.move(pos, yaw)
                np.testing.assert_allclose(pos, goal, atol=1.0e-10)
                self.assertAlmostEqual(wrap(yaw - b), 0.0)
                bends += int(all(v.turn != 0 for v in p))
                reverse += int(
                    min(v.distance for v in p) < 0 < max(v.distance for v in p)
                )
        self.assertGreater(bends, 0)
        self.assertGreater(reverse, 0)

    def test_sampling_respects_angle_and_translation_in_both_directions(self):
        start = np.array([0.15, -0.11])
        last = start
        a = 0.22
        for q, b, fwd, i in trace(
            start, a, [Leg(-0.013, 0.28), Leg(0.041, 0.0), Leg(0.107, -1.3)]
        ):
            self.assertLessEqual(np.linalg.norm(q - last), 0.004001)
            self.assertLessEqual(abs(b - a), 0.065001)
            self.assertEqual(fwd, i != 0)
            last, a = q, b

    def test_no_division_at_zero_turn(self):
        p = np.zeros(2)
        x, a = Leg(-0.137, 0.0).move(p, 1.54)
        np.testing.assert_allclose(x, -0.137 * axis(1.54))
        self.assertEqual(a, 1.54)


class LeanTests(unittest.TestCase):
    def setUp(self):
        self.arm = Arm("left", np.array([-0.3, -0.45, TABLE]), pi / 2, np.zeros(6))

    def test_downward_lean_is_independent_of_base_azimuth(self):
        poses = 0
        for a in np.linspace(-pi, pi, 21):
            for xy in [[-0.21, -0.165], [-0.29, -0.14], [-0.36, -0.17]]:
                q = approach(self.arm, xy, 0.018, a)
                poses += 1
                p, r = self.arm.fk(q)
                np.testing.assert_allclose(
                    self.arm.tcp(q), [*xy, TABLE + 0.018], atol=0.0001
                )
                np.testing.assert_allclose(
                    r[:, 0],
                    [cos(a) * sin(SLOPE), sin(a) * sin(SLOPE), -cos(SLOPE)],
                    atol=0.0001,
                )
                self.assertGreater(abs(r[:, 1] @ [-sin(a), cos(a), 0]), 0.99999)
                self.assertGreater(self.arm.clearance(q, 0.044), 0.001)
        self.assertEqual(poses, 63)

    def test_chooses_a_continuous_equivalent_roll(self):
        q = approach(self.arm, [-0.25, -0.15], 0.028, 0.2)
        for a in np.linspace(0.2, 2.45, 56):
            nq = approach(self.arm, [-0.25, -0.15], 0.028, a, q[-1])
            self.assertLess(np.max(np.abs(nq - q)), 0.09)
            q = nq

    def test_low_contact_and_distant_point_are_blocked(self):
        for xy, z in [([-0.27, -0.12], 0.006), ([0.47, 0.19], 0.053)]:
            with self.assertRaises(Blocked):
                approach(self.arm, xy, z, 0.43)


if __name__ == "__main__":
    unittest.main()
