"""Conservative verification must survive duplicated and contradictory rays."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("src", "scripts", "scripts/rua_transfer")]

from rua_support_grid import observe, visibly_empty  # noqa: E402


class GridTests(unittest.TestCase):
    def setUp(self):
        self.piece = SimpleNamespace(
            length=0.04, width=0.04, yaw=0, xy=np.zeros(2), top=0.09
        )
        self.xy = np.mgrid[-4.5:5.5, -4.5:5.5].reshape(2, -1).T * 0.00368
        self.floor = np.column_stack((self.xy, np.zeros(100)))

    def capture(self, cloud):
        frame = SimpleNamespace(step=1, points=lambda: cloud.reshape((-1, 1, 3)))
        return observe(frame, 0, self.piece)

    def test_two_depths_in_a_column(self):
        above = self.floor + [0, 0, 0.41]
        record = self.capture(np.concatenate([self.floor, above]))
        self.assertTrue(visibly_empty(record))
        self.assertEqual(record["high"], 100)
        for height in (0.006, 0.061, 0.25, -0.006, -0.05):
            with self.subTest(height=height):
                extra = above[0].copy()
                extra[2] = height
                self.assertFalse(
                    visibly_empty(self.capture(np.vstack([self.floor, extra])))
                )

    def test_no_interpolation_or_pixel_density_shortcut(self):
        cloud = np.repeat(self.floor[1:], 20, axis=0)
        record = self.capture(cloud)
        self.assertEqual(record["support"], 99)
        self.assertFalse(visibly_empty(record))
        self.assertFalse(visibly_empty(self.capture(self.floor + [0, 0, 0.41])))
        self.assertFalse(visibly_empty(record | {"cells": 10, "support": 10}))

    def test_invalid_footprint_or_depth(self):
        with self.assertRaises(ValueError):
            self.capture(self.floor + [0, 0, np.nan])
        self.piece.length = 0
        with self.assertRaises(ValueError):
            self.capture(self.floor)
