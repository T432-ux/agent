"""Visual selection must not be sufficient for a physical transfer score."""

from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "src",
        "scripts",
        "scripts/rua_rim",
        "scripts/rua_transfer",
        "scripts/rua_stream",
    )
]
from rings import Rim, circles  # noqa: E402
from resolve import selection, match  # noqa: E402
from servo import Refusal  # noqa: E402
from verify_rua_rim import judge  # noqa: E402


def item(x):
    return Rim((x, 0.08), 0.053, 0.865, 0.812, 30, 0.0003, (100, 200))


class TestRim(unittest.TestCase):
    def test_arc_and_straight_edge(self):
        rng = np.random.default_rng(123)
        angles = np.linspace(0.6, 5.36, 127)
        pts = np.column_stack(
            (
                0.13 + 0.055 * np.cos(angles),
                -0.032 + 0.055 * np.sin(angles),
                0.92 + angles * 0,
            )
        )
        noise = rng.normal(0, 0.0004, pts.shape)
        center, r, _, coverage, _ = next(circles(pts + noise, rng))
        np.testing.assert_allclose(center, [0.13, -0.032], atol=0.0004)
        self.assertAlmostEqual(r, 0.055, delta=0.0004)
        self.assertGreaterEqual(coverage, 25)
        pts[:, 0] = 0
        self.assertEqual(list(circles(pts, rng)), [])

    def test_rebind_not_key_reuse(self):
        before = {"A": item(0.10), "B": item(0.20)}
        after = {"A": item(0.201), "C": item(0.098)}
        src, _ = selection("AB", before)
        self.assertEqual(match(after, src)[0], "C")
        self.assertIsNone(selection("X", before))
        for text in ("AA", "AX", "A", None, "AB\n", "CAB"):
            with self.subTest(text=text), self.assertRaises(Refusal):
                selection(text, before)
        for now in ({"A": item(0.115)}, {"A": item(0.10), "B": item(0.103)}):
            with self.assertRaises(Refusal):
                match(now, src)

    def test_transient_success_and_disturbed_distractor(self):
        states = [
            dict(
                step=i,
                native=i == 25,
                poses=dict(
                    first_pos=[0, 0, 0.9 + 0.06 * (i == 20)],
                    second_pos=[0, 0.18, 0.9],
                    third_pos=[0.2, 0.2 + 0.03 * (i == 16), 0.9],
                ),
            )
            for i in range(37)
        ]
        controls = [dict(phase="lift") for _ in range(36)]
        row = judge(states, ("first", "second"), controls)
        self.assertTrue(row["ever"] and row["lift"] and row["wrong_motion"])
        self.assertFalse(row["stable"] or row["native"])
        self.assertEqual(row["others"], ["third_pos"])
