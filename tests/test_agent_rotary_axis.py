"""Exercise a displaced center using synthetic point geometry, no task metadata."""

import math
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "scripts"),
    str(ROOT / "scripts/rua_rim"),
    str(ROOT / "scripts/rua_transfer"),
]

from rua_axis.geometry import locate, consistent, orbit  # noqa:E402
from verify_rua_axis import measurement  # noqa:E402


class TestRotaryAxis(unittest.TestCase):
    def make(self, yaw, offset=0.01):
        p = SimpleNamespace(
            form="tab",
            length=0.08,
            width=0.023,
            xy=[0.1, -0.14],
            top=0.06,
            level=0.0,
            yaw=yaw,
        )
        center = np.array(p.xy) + offset * np.array([math.cos(yaw), math.sin(yaw)])
        theta = np.linspace(0, 2 * math.pi, 360, endpoint=False)
        circle = center + 0.045 * np.column_stack((np.cos(theta), np.sin(theta)))
        cloud = np.column_stack((circle, np.full(len(circle), 0.025)))
        return p, center, cloud

    def test_transformed_observation(self):
        for a in [-0.75, 0.0, 1.1, 2.9]:
            p, center, cloud = self.make(a)
            result = locate(cloud, p)
            self.assertIsNotNone(result)
            measurement(result, vars(p))
            np.testing.assert_allclose(result["center"], center, atol=1e-6)
            self.assertTrue(consistent(result, locate(cloud[::-1], p)))
            self.assertFalse(consistent(result, dict(result, radius=0.05)))
            self.assertFalse(consistent(result, dict(result, center=[0.1, 0.1])))
            self.assertFalse(consistent(result, dict(result, level=0.016)))

    def test_bad_surface_or_alignment(self):
        p, _, cloud = self.make(0.1)
        self.assertIsNone(locate(cloud[:55], p))
        self.assertIsNone(locate(cloud + [0, 0, 0.04], p))
        self.assertIsNone(locate(cloud + [0, 0, -0.022], p))
        self.assertIsNone(locate(cloud + [0, 0.012, 0], p))
        self.assertFalse(consistent(None, None))
        p.form = "plane"
        self.assertIsNone(locate(cloud, p))

    def test_orbit_sign_and_reversibility(self):
        p, center, _ = self.make(0)
        np.testing.assert_allclose(orbit(p.xy, center, np.pi / 2), [0.11, -0.15])
        for a in (-1.19, 0.0, 0.22, 1.5):
            target = orbit(p.xy, center, a)
            self.assertAlmostEqual(math.dist(target, center), 0.01)
            np.testing.assert_allclose(orbit(target, center, -a), p.xy)
