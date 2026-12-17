"""Check the independently scored dimensions of a tabletop contact episode."""

from copy import deepcopy
import json
import lzma
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_slide as audit  # noqa: E402


class SlideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        plan = audit.read(audit.REPORT / "protocol.json")
        cls.case = plan["batches"]["new"]["cases"][15]
        with lzma.open(audit.REPORT / audit.ARCHIVE, "rt") as f:
            cls.records = {
                r["mode"]: r
                for r in next(x[2] for x in map(json.loads, f) if x[:2] == ["new", 15])
            }

    def test_centering_does_not_compensate_for_yaw(self):
        r = audit.score(self.case, self.records["repeat"])
        self.assertLess(r["position_mm"], 1)
        self.assertGreater(r["yaw_deg"], 170)
        self.assertFalse(r["physical"])

    def test_pi_is_not_zero_but_two_pi_is(self):
        self.assertAlmostEqual(audit.angle(6 * math.pi), 0)
        self.assertAlmostEqual(abs(audit.angle(-3 * math.pi)), math.pi)

    def test_released_and_aligned_without_claim(self):
        record = deepcopy(self.records["feedback"])
        self.assertTrue(audit.score(self.case, record)["complete"])
        record["result"]["status"] = "budget"
        metrics = audit.score(self.case, record)
        self.assertTrue(metrics["physical"])
        self.assertFalse(metrics["complete"])

    def test_substep_lift_alone_invalidates_success(self):
        record = deepcopy(self.records["feedback"])
        record["rows"][37]["top"] = record["initial"]["object"][2] + 0.0101
        r = audit.score(self.case, record)
        self.assertFalse(r["grounded"])
        self.assertTrue(r["false_confirmation"])

    def test_all_six_frames_must_pass(self):
        for index, value in [(0, 0.02), (2, 0.004), (3, 0.21), (4, -0.01)]:
            with self.subTest(index=index):
                record = deepcopy(self.records["feedback"])
                t = record["rows"][-6]
                t["object"][index] += value
                t["top"] = max(t["top"], t["object"][2])
                self.assertFalse(audit.score(self.case, record)["complete"])

    def test_separation_and_return_are_verified(self):
        record = deepcopy(self.records["feedback"])
        record["rows"][-2]["hand"][-1] = 0.008
        self.assertTrue(audit.score(self.case, record)["false_confirmation"])

    def test_stroke_speed_and_path_are_verified(self):
        for scale in (0.0001, 0.02):
            with self.subTest(scale=scale):
                record = deepcopy(self.records["feedback"])
                t = next(t for t in record["rows"] if t["phase"] == "push")
                t["action"][0] += scale
                with self.assertRaises(AssertionError):
                    audit.score(self.case, record)

    def test_stale_observation_and_moving_goal_are_invalid(self):
        for which in ("time", "goal"):
            with self.subTest(which=which):
                record = deepcopy(self.records["feedback"])
                o = record["result"]["observations"][1]
                if which == "time":
                    o["tick"] -= 1
                else:
                    o["goal"][1] += 0.01
                    o["gap"][1] += 0.01
                with self.assertRaises(AssertionError):
                    audit.score(self.case, record)

    def test_one_shot_cannot_relabel_repeated_pushes(self):
        record = deepcopy(self.records["feedback"])
        record["mode"] = "preview"
        with self.assertRaises(AssertionError):
            audit.score(self.case, record)


if __name__ == "__main__":
    unittest.main()
