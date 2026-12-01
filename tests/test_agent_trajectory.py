import math
import unittest

from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_trajectory import interpolate


class TrajectoryTests(unittest.TestCase):
    def test_endpoints_and_nonstop_transit(self):
        path = interpolate([(0., 0.), (.2, .1), (.4, .3)])
        for actual, expected in ((path.sample(0), (0, 0)), (path.sample(path.duration_s), (.4, .3)),
                                 (path.sample(path.segment_duration_s), (.2, .1))):
            for a, b in zip(actual, expected):
                self.assertAlmostEqual(a, b)
        self.assertGreater(path.sample(path.segment_duration_s, 1)[0], 0)
        for time in (0, path.duration_s):
            for order in (1, 2):
                self.assertTrue(all(abs(v) < 1e-10 for v in path.sample(time, order)))

    def test_c2_at_transit_and_derivative_bounds(self):
        path = interpolate([(0, .4, -.1), (.2, .3, .2), (.5, .1, .15), (.6, .5, .3)],
                           velocity=.1, acceleration=.2, jerk=.6)
        for knot in (1, 2):
            t = knot * path.segment_duration_s
            for order in (0, 1, 2):
                for a, b in zip(path.sample(t-1e-7, order), path.sample(t+1e-7, order)):
                    self.assertAlmostEqual(a, b, places=6)
        for i in range(1001):
            for order, limit in enumerate((.1, .2, .6), 1):
                self.assertLessEqual(max(abs(v) for v in path.sample(path.duration_s * i / 1000, order)), limit+1e-10)

    def test_stationary_and_direction_reversal(self):
        stationary = interpolate([(1., 2.), (1., 2.)])
        self.assertEqual(stationary.sample(stationary.duration_s/2), (1., 2.))
        path = interpolate([(0.,), (.2,), (.1,)])
        self.assertAlmostEqual(path.sample(path.segment_duration_s, 1)[0], 0)
        for i in range(501):
            self.assertTrue(-1e-10 <= path.sample(path.duration_s * i/500)[0] <= .2+1e-10)

    def test_malformed_path_and_units_are_rejected(self):
        for points in ([], [(0,)], [(0,), (1, 2)], [(0,), (float("nan"),)], [None, (1,)]):
            with self.subTest(points=points), self.assertRaises(AgentError):
                interpolate(points)
        for kwargs in ({"velocity": 0}, {"jerk": float("inf")}, {"coordinate_unit": "mm"}):
            with self.assertRaises(AgentError):
                interpolate([(0,), (1,)], **kwargs)

    def test_path_is_never_claimed_as_collision_checked(self):
        summary = interpolate([(0,), (1,)], coordinate_unit="radian").summary()
        self.assertEqual(summary["coordinate_unit"], "radian")
        self.assertFalse(summary["collision_checked"])
        self.assertFalse(summary["hardware_execution_ready"])

    def test_tightened_timing_preserves_geometry_and_derivative_limits(self):
        for points in ([(0.,), (1.,)], [(0., .3), (.4, -.2), (.1, .5)],
                       [(0.,), (.001,), (.0011,), (.6,)], [(2.,), (2.,)]):
            old = interpolate(points, velocity=.1, acceleration=.15, jerk=.6)
            new = old.tightened()
            self.assertEqual(old.coefficients, new.coefficients)
            self.assertEqual(old.derivative_limits, new.derivative_limits)
            for i in range(501):
                ratio = i/500
                for a, b in zip(old.sample(old.duration_s*ratio), new.sample(new.duration_s*ratio)):
                    self.assertAlmostEqual(a, b, places=10)
                for order, limit in enumerate(new.derivative_limits, 1):
                    self.assertLessEqual(max(abs(v) for v in new.sample(new.duration_s*ratio, order)), limit+1e-9)
        self.assertLess(interpolate([(0.,), (1.,)], velocity=.1).tightened().duration_s, 21)

    def test_tightened_rejects_missing_safety_margin(self):
        path = interpolate([(0.,), (1.,)])
        for margin in (0., 1., float('nan')):
            with self.assertRaises(AgentError):
                path.tightened(margin)


if __name__ == "__main__":
    unittest.main()
