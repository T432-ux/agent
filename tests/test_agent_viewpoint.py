"""Paired photographs and the clearance fallback independent of LIBERO's scoring state."""

from dataclasses import replace
from pathlib import Path
import math
import sys
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_viewpoint",
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]
from sensing import Frame, Patch  # noqa: E402
from products import Paired, region, payload  # noqa: E402
from paired_control import decide  # noqa: E402
from servo import Refusal  # noqa: E402
from sweep import nearest_support  # noqa: E402


def frame(size, tint, x=0.0):
    K = np.array(
        [[5 * size, 0.0, size / 2], [0.0, 5 * size, size / 2], [0.0, 0.0, 1.0]]
    )
    T = np.eye(4)
    T[:3, :3] = np.diag([1.0, -1.0, -1.0])
    T[:3, 3] = [x, 0.0, 1.0]
    return Frame(
        np.full((size, size, 3), tint, dtype=np.uint8),
        np.full((size, size), 0.96),
        K,
        T,
        10,
    )


class PairedCrops(unittest.TestCase):
    def setUp(self):
        self.front = frame(64, [205, 50, 10])
        self.detail = frame(192, [205, 50, 10])
        self.side = frame(128, [22, 190, 30], 0.02)
        self.src = Patch(
            np.array([0.0, 0.0]), 0.04, 0.05, 0.04, 0.0, (22, 22, 42, 42), False
        )
        self.view = Paired(
            self.front,
            0.0,
            {
                "A1": self.src,
                "B1": replace(self.src, xy=np.array([0.08, 0.0]), box=(45, 22, 62, 42)),
            },
            self.side,
        )

    def test_uses_calibration_and_depth_instead_of_box_copy(self):
        self.assertIsNotNone(region(self.side, self.src, 0))
        outside = frame(128, [22, 190, 30], 0.28)
        self.assertIsNone(region(outside, self.src, 0))
        occluded = replace(self.side, depth=np.full_like(self.side.depth, 0.86))
        self.assertIsNone(region(occluded, self.src, 0))

    def test_rejects_stale_and_duplicated_optical_axis(self):
        for f in [self.front, replace(self.side, step=11)]:
            with self.assertRaises(ValueError):
                replace(self.view, side=f).detail(self.detail)
        with self.assertRaises(ValueError):
            self.view.detail(replace(self.detail, step=8))

    def test_only_image_changes_for_same_prompt_control(self):
        def extract(side):
            image, params = payload(
                replace(self.view, side=side),
                self.detail,
                "put the package in the basket",
                "4b",
            )
            params["messages"][1]["content"].pop(0)
            return image, params

        twin, p = extract(None)
        other, q = extract(self.side)
        self.assertNotEqual(twin, other)
        self.assertEqual(p, q)

    def test_no_extra_inference_or_partial_program(self):
        calls = []

        def infer(params, profile):
            calls.append(params)
            return {"text": "A1>B1"}

        result, log = decide(
            self.view, self.detail, "put both in the basket", "27b", infer
        )
        self.assertIsNone(result)
        self.assertFalse(log[0]["valid"])
        self.assertEqual(len(calls), 1)

    def test_free_space_and_observed_blockage(self):
        # Fixture half spaces are independent of the external robot mesh.
        box = np.array(
            [
                [s if i == k else 0 for i in range(3)] + [-margin]
                for k, margin in enumerate((0.024, 0.094, 0.3))
                for s in (-1, 1)
            ]
        )
        with patch("sweep.swept_palm", return_value=box):
            off, yaw = nearest_support(np.empty((0, 3)), self.src, 0.023, 0.0, [])
            self.assertTrue(np.allclose(off, 0))
            self.assertEqual(yaw, 0.0)
            with self.assertRaises(Refusal):
                nearest_support(np.array([[0.0, 0.04, 0.10]]), self.src, 0.023, 0.0, [])

    def test_clearance_cannot_move_grasp_off_support(self):
        box = np.array(
            [
                [s if i == k else 0 for i in range(3)] + [-margin]
                for k, margin in enumerate((0.024, 0.094, 0.3))
                for s in (-1, 1)
            ]
        )
        with patch("sweep.swept_palm", return_value=box):
            off, yaw = nearest_support(
                np.array([[0.023, -0.082, 0.112]]), self.src, 0.023, 0.0, []
            )
            self.assertTrue(np.allclose(off, 0))
            self.assertGreater(abs(yaw), 0.0)
            self.assertLessEqual(abs(yaw), math.radians(32))
            with self.assertRaises(Refusal):
                nearest_support(
                    np.empty((0, 3)),
                    self.src,
                    0.023,
                    0.0,
                    [np.array([0.0, 0.44, 0.10])],
                )
