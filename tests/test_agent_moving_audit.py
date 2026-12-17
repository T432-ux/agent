"""Ordering, perturbations and cancellation at a measured decision boundary."""

from copy import deepcopy
from pathlib import Path
import json
import lzma
import math
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_moving as audit  # noqa: E402


class MovingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.case = audit.read(audit.REPORT / "protocol.json")["batches"]["new"][
            "cases"
        ][1]
        with lzma.open(audit.REPORT / audit.ARCHIVE, "rt") as f:
            cls.pair = {
                r["mode"]: r
                for r in next(x[2] for x in map(json.loads, f) if x[:2] == ["new", 1])
            }

    def setUp(self):
        self.record = deepcopy(self.pair["watch"])
        self.p = self.record["plans"][0]

    def score(self):
        return audit.score(self.case, self.record)

    def test_contact_and_freshness_are_different(self):
        original = audit.score(self.case, self.pair["stroke"])
        self.assertTrue(original["stale_any"] and original["physical"])
        new = self.score()
        self.assertTrue(new["revoked_any"] and new["complete"])
        self.assertFalse(new["stale_any"])

    def test_cancellation_is_in_one_cycle(self):
        self.p["revoked_ns"] = self.record["rows"][self.p["revoke"]]["command"] + 1
        with self.assertRaises(AssertionError):
            self.score()

    def test_cannot_revoke_and_descend(self):
        self.p["descent"] = self.p["revoke"]
        with self.assertRaises(AssertionError):
            self.score()

    def test_must_wait_for_plan(self):
        self.p["ready"] = self.record["rows"][self.p["due"]]["command"] + 1000
        with self.assertRaises(AssertionError):
            self.score()

    def test_duplicate_timestamp(self):
        self.record["rows"][1]["before"] = self.record["rows"][0]["before"]
        with self.assertRaises(AssertionError):
            self.score()

    def test_no_missing_motion_samples(self):
        del self.p["polls"][0]
        with self.assertRaises(AssertionError):
            self.score()

    def test_both_appearing_and_disappearing_pixels(self):
        for lost, extra, expected in (
            (0, 0, False),
            (115, 0, False),
            (116, 0, True),
            (5, 116, True),
        ):
            t = dict(area=1000, seen=200, lost=lost, extra=extra, changed=expected)
            self.assertEqual(audit.check_change(t), expected)
            with self.assertRaises(AssertionError):
                audit.check_change({**t, "changed": not expected})

    def test_reject_false_alarm_without_observed_difference(self):
        self.p["conflict"]["lost"] = 0
        self.p["conflict"]["extra"] = 0
        with self.assertRaises(AssertionError):
            self.score()

    def test_angles_wrap_around_pi(self):
        r = dict(
            initial={"object": [0, 0, 0, math.radians(-179)]},
            rows=[{"object": [0, 0, 0, math.radians(179)]}],
        )
        self.assertFalse(audit.displacement(r, 0, 1)["stale"])
        r["rows"][0]["object"][3] = math.radians(165)
        self.assertTrue(audit.displacement(r, 0, 1)["stale"])


if __name__ == "__main__":
    unittest.main()
