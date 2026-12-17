"""The mesh oracle checks visibility in the evaluator, never in the controller."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import probe_rua_vantage as probe  # noqa: E402


class ProjectionStudyTests(unittest.TestCase):
    def test_full_denominator_and_one_rescue_only(self):
        data = probe.read(probe.REPORT / "mesh.json")
        self.assertEqual(probe.evaluate(data["items"]), data["results"])
        candidates = data["items"]
        primary = sum(probe.clear(r, "centre") for r in candidates)
        gains = sum(
            "reason" in r["centre"] and probe.clear(r, "bundle") for r in candidates
        )
        self.assertEqual((len(candidates), primary, gains), (240, 206, 10))
        with self.assertRaises(AssertionError):
            probe.evaluate(candidates[:-1])
        with self.assertRaises(AssertionError):
            probe.evaluate([candidates[0], *candidates[:-1]])

    def test_threshold_and_missing_are_different(self):
        rows = [
            dict(
                area=100,
                centre=dict(ms=1, visible=a),
                bundle=dict(ms=2, reason="unsupported"),
            )
            for a in [97, 98, 99]
        ]
        info = probe.summarize(rows)
        self.assertEqual(info["centre"]["clear"], 2)
        self.assertEqual(info["bundle"]["found"], 0)
        self.assertEqual(info["lost"], 2)

    @unittest.skipUnless(find_spec("numba"), "independent CPU rasterizer")
    def test_inverse_depth_is_perspective_correct_and_two_sided(self):
        from rua_x5_optical import raster

        # At (1,1), the projected barycentric coordinates are 1/2, 1/4, 1/4.
        tris = np.array([[[0.0, 0.0, 1.0], [8.0, 0.0, 2.0], [0.0, 16.0, 4.0]]])
        for reverse in (False, True):
            image = np.zeros((5, 5))
            face = tris[:, ::-1, :].copy() if reverse else tris
            raster(face, np.eye(3), np.zeros(3), image, 1.0, 0.0, 0.0)
            self.assertAlmostEqual(image[1, 1], 0.5 + 0.125 + 0.0625)
            self.assertEqual(image[4, 4], 0)
            pixel = image.copy()
            raster(2 * face, np.eye(3), np.zeros(3), image, 1.0, 0.0, 0.0)
            np.testing.assert_allclose(image, pixel)
            raster(0.5 * face, np.eye(3), np.zeros(3), image, 1.0, 0.0, 0.0)
            np.testing.assert_allclose(image, 2 * pixel)
