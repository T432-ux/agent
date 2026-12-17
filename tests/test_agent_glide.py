"""Check sensor measurements, command units, independent grades and resume boundaries."""

from copy import deepcopy
import json
import lzma
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_span.actuator import scalar, opening  # noqa: E402
import rua_wrist_spacing as wrist  # noqa: E402
import verify_rua_glide as audit  # noqa: E402


class ApertureTests(unittest.TestCase):
    def test_inverse_uses_the_negative_lower_limit(self):
        self.assertAlmostEqual(opening(0.28), 0.011044)
        self.assertAlmostEqual(scalar(0.01232), 0.41333333333333333)
        self.assertAlmostEqual(opening(scalar(0.01232)), 0.025444)
        self.assertAlmostEqual(opening(scalar(0)), 0.000804)
        self.assertAlmostEqual(scalar(0.044), 1.0)

    def test_no_extrapolation(self):
        for v in (-0.0001, 0.0441, np.nan, np.inf):
            with self.assertRaises(ValueError):
                scalar(v)
        for v in (-0.0001, 1.0001, np.nan):
            with self.assertRaises(ValueError):
                opening(v)

    def test_camera_estimates_inside_gap(self):
        img = np.full((480, 640, 3), 220, dtype=np.uint8)
        img[259:264, 240:262] = 0
        img[259:264, 378:400] = 0
        v = wrist.value(wrist.sample(img))
        self.assertEqual(v["pixels"], 116)
        self.assertAlmostEqual(v["mm"], 25.4, delta=0.2)
        img[259:262, 378:400] = 255
        self.assertIsNone(wrist.value(wrist.sample(img)))

    def test_occluder_or_wrong_scale(self):
        img = np.full((480, 640, 3), 180, dtype=np.uint8)
        img[:, 220:260] = 0
        img[:, 375:400] = 0
        img[:, 313:318] = 0
        self.assertIsNone(wrist.value(wrist.sample(img)))
        with self.assertRaises(ValueError):
            wrist.sample(img[::2, ::2])
        with self.assertRaises(ValueError):
            wrist.sample(img.astype(float))

    def test_duplicated_row(self):
        with self.assertRaises(AssertionError):
            wrist.value([[259, 50], [259, 50], [261, 50]])


class ContactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with lzma.open(audit.REPORT / "episodes.jsonl.xz", "rt") as f:
            cls.record = json.loads(f.readline())
        assert cls.record[1]["protocol"]["adapter"] == "AgentGlide"

    def setUp(self):
        self.rows = deepcopy(self.record[3][0])
        self.cameras = deepcopy(self.record[5][0])
        self.events = [e for r in self.rows for e in r["events"]]
        self.stroke = next(e for e in self.events if e["event"] == "propose")

    def test_cannot_silently_reinterpret_commands(self):
        v = audit.check_trace(self.rows)
        self.assertEqual(v["selection"], "P")
        self.assertGreater(v["slides"], 0)
        with self.assertRaises(AssertionError):
            audit.check_trace(self.rows, span=True)

    def test_switch_actuator_mid_stroke(self):
        step = next(r for r in self.rows if r["phase"] == "slide")
        step["action"][self.stroke["side"] + "_ee_joint_state"][0] = scalar(0.01232)
        with self.assertRaises(AssertionError):
            audit.check_trace(self.rows)

    def test_move_target_with_new_frame(self):
        frames = [e for e in self.events if e["event"] == "measure"]
        frames[1]["pad"][0] += 0.02
        frames[1]["gap"][0] += 0.02
        with self.assertRaises(AssertionError):
            audit.check_trace(self.rows)

    def test_stroke_must_have_full_displacement(self):
        self.stroke["end"][1] += 0.01
        with self.assertRaises(AssertionError):
            audit.check_trace(self.rows)

    def test_mismatched_sensor_fingerprint(self):
        self.cameras[0]["sha256"] = "f" * 64
        with self.assertRaises(AssertionError):
            wrist.inspect(self.rows, self.cameras)

    def test_no_switch_to_other_hand(self):
        original = wrist.inspect(self.rows, self.cameras)
        self.assertGreater(original["usable"], 30)
        self.assertAlmostEqual(original["mm"], 11.044, delta=0.25)
        self.cameras[0]["camera"] = "cam_right_wrist"
        with self.assertRaises(AssertionError):
            wrist.inspect(self.rows, self.cameras)

    def test_missing_wrist_frame_is_not_an_exclusion(self):
        with self.assertRaises(ValueError):
            wrist.inspect(self.rows, self.cameras[:-1])

    def test_resume_prefix_is_locked_to_original(self):
        _, study, official, raw, history, _ = self.record
        changed = deepcopy(history)
        changed["checkpoints"][0]["prefix"][0] = "f" * 64
        with self.assertRaises(AssertionError):
            audit.check_resume(changed, study["protocol"], official, raw)

    def test_no_claim_after_final_return_without_pose_evidence(self):
        self.rows[-1]["terminal"] = "finished"
        with self.assertRaises(AssertionError):
            audit.check_trace(self.rows)


if __name__ == "__main__":
    unittest.main()
