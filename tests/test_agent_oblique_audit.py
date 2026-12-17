"""Mutate archived exposures, movements and withheld pose independently."""

from copy import deepcopy
import json
import lzma
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_oblique as audit  # noqa: E402


class ObliqueTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = audit.read(audit.REPORT / "protocol.json")["batches"]["new"][
            "cases"
        ]
        with lzma.open(audit.REPORT / audit.ARCHIVE, "rt") as f:
            cls.records = {
                i: r
                for split, i, r in map(json.loads, f)
                if split == "new" and i in (0, 34)
            }

    def setUp(self):
        self.record = deepcopy(self.records[0])
        self.views = self.record["result"]["exposures"]

    def score(self):
        return audit.score(self.cases[0], self.record)

    def test_one_unplannable_surface(self):
        t = audit.score(self.cases[34], self.records[34])
        self.assertTrue(t["parked"])
        self.assertFalse(t["complete"] or t["claimed"])
        self.assertEqual(t["strokes"], 0)

    def test_unparked_measurement_never_controls_motion(self):
        self.assertTrue(self.score()["complete"])
        self.views[0]["plan"] = self.views[1]["plan"]
        with self.assertRaises(AssertionError):
            self.score()

    def test_body_and_mark_must_have_unambiguous_rotation(self):
        self.views[1]["alternative"] = self.views[1]["agreement"] - 0.005
        with self.assertRaises(AssertionError):
            self.score()

    def test_remeasurement_cannot_move_the_mark(self):
        self.views[-1]["pad"][0] += 0.001
        with self.assertRaises(AssertionError):
            self.score()

    def test_camera_requires_physical_clearance(self):
        self.record["rows"][self.views[1]["tick"] - 1]["hand"][0] -= 0.01
        with self.assertRaises(AssertionError):
            self.score()

    def test_one_early_unsettled_frame_counts(self):
        self.record["rows"][-6]["object"][0] = self.cases[0]["goal"][0] + 0.00700001
        t = self.score()
        self.assertFalse(t["physical"])
        self.assertTrue(t["false_confirmation"])

    def test_seven_degrees_is_stricter_than_eight(self):
        self.record["rows"][-1]["object"][3] = self.cases[0]["goal"][2] + math.radians(
            7.5
        )
        self.assertTrue(self.score()["false_confirmation"])

    def test_early_lift_cannot_be_undone(self):
        self.record["rows"][43]["top"] = self.record["initial"]["object"][2] + 0.011
        t = self.score()
        self.assertFalse(t["grounded"] or t["complete"])

    def test_a_missing_push_is_rejected(self):
        next(x for x in self.record["rows"] if x["phase"] == "push")["phase"] = "pause"
        with self.assertRaises(AssertionError):
            self.score()


if __name__ == "__main__":
    unittest.main()
