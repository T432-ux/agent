"""Analytical support geometry for the offline contour hypothesis."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts", "src", "scripts/rua_transfer", "scripts/rua_stream")
]


@unittest.skipUnless(
    find_spec("cv2") and find_spec("mujoco"), "Use the simulation environment"
)
class RimTests(unittest.TestCase):
    def setUp(self):
        import numpy as np
        from rua_layout import board
        from rua_visible_arc.measure import rim

        self.measure = rim
        self.reject = board.Blocked
        y, x = np.indices((480, 640))
        self.background = np.full((480, 640, 3), (130, 77, 48), np.uint8)

        def target(offset):
            field = self.background.copy()
            field[((x - 320 - offset) / 20) ** 2 + ((y - 284) / 19) ** 2 <= 1] = [
                230,
                210,
                175,
            ]
            return field

        self.target = target
        (self.pad,) = board.circles(target(0))

    def test_estimate_moves_with_evidence(self):
        from math import dist

        recovered, rays, sectors = self.measure(self.target(2), self.pad)
        self.assertGreaterEqual(rays, 60)
        self.assertGreaterEqual(sectors, 12)
        self.assertGreater(dist(recovered.xy, self.pad.xy), 0.002)
        self.assertLess(dist(recovered.xy, self.pad.xy), 0.008)

    def test_absent_or_displaced_site_is_not_accepted(self):
        for test in (self.background, self.target(9)):
            with self.assertRaises(self.reject):
                self.measure(test, self.pad)

    def test_reject_half_support_and_wrong_calibration(self):
        sample = self.target(0)
        sample[:, :320] = self.background[:, :320]
        for test in (sample, self.target(0)[:350]):
            with self.assertRaises(self.reject):
                self.measure(test, self.pad)


if __name__ == "__main__":
    unittest.main()
