"""An extra image can check an occlusion, not override contrary evidence."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("src", "scripts", "scripts/rua_transfer")]

from rua_witness import warranted  # noqa: E402
from verify_rua_witness import review  # noqa: E402


class WitnessTests(unittest.TestCase):
    def setUp(self):
        self.front = dict(
            supported=False,
            source_cleared=False,
            visible_support_pixels=80,
            source_footprint_pixels=160,
            raised_cells=60,
            matched_wrist_cells=120,
        )
        self.count = dict(total=160, high=80, support=80)

    def test_require_measured_occlusion_and_receipt(self):
        self.assertTrue(warranted(self.front, self.count))
        for key, value in (("high", 79), ("support", 81), ("total", 180)):
            self.assertFalse(warranted(self.front, self.count | {key: value}))
        for key, value in (
            ("supported", True),
            ("source_cleared", True),
            ("matched_wrist_cells", 39),
            ("raised_cells", 13),
        ):
            self.assertFalse(warranted(self.front | {key: value}, self.count))
        self.assertFalse(warranted(dict(supported=False), self.count))

    def test_same_criteria_and_no_override(self):
        after = self.front | dict(
            supported=True, source_cleared=True, visible_support_pixels=140
        )
        r = dict(
            front=self.front,
            counts=self.count,
            alternate=after,
            step=284,
            accepted=True,
            fingerprint="0" * 64,
        )
        before = dict(
            steps=284,
            native=True,
            stable=True,
            moved=1,
            transferred=1,
            wrong_motion=False,
        )
        meta = dict(
            action=dict(evidence=self.front, after=dict(step=284)),
            before=before,
            wanted=1,
        )
        self.assertTrue(review(meta, r)["strict"])
        self.assertFalse(review(meta | dict(wanted=2), r)["strict"])
        self.assertFalse(
            review(meta | dict(before=before | dict(wrong_motion=True)), r)["strict"]
        )
        self.assertTrue(
            review(meta | dict(before=before | dict(native=False, stable=False)), r)[
                "false"
            ]
        )
        for modified in (
            dict(step=285),
            dict(alternate=after | dict(visible_support_pixels=112)),
            dict(alternate=after | dict(raised_cells=61)),
            dict(counts=self.count | dict(high=79)),
        ):
            with self.subTest(modified=modified), self.assertRaises(AssertionError):
                review(meta, r | modified)
