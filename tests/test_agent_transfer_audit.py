"""No robot, simulator, downloaded assets, or model service required."""

from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_transfer as audit  # noqa: E402


class TransferEvidenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.root = Path(tmp.name)
        study = audit.read(audit.REPORT / "study.json")
        audit.unpack(audit.REPORT, study, cls.root)
        cls.goals = audit.read(cls.root / "predicates.json")
        cls.task = audit.read(cls.root / "paired-4b/manifest.json")["tasks"][0]
        cls.sample = {
            f: audit.read(cls.root / "paired-4b/000" / f) for f in audit.FILES
        }

    def setUp(self):
        self.data = deepcopy(self.sample)

    def check(self):
        with TemporaryDirectory() as temp:
            p = Path(temp)
            for f, d in self.data.items():
                (p / f).write_text(json.dumps(d))
            return audit.grade(p, self.task, self.goals[self.task["bddl_sha256"]])

    def test_matching_camera_inputs_can_lead_to_different_grasps(self):
        a = self.check()
        self.assertTrue(a["complete"] and a["depth_supported"])
        b = audit.grade(
            self.root / "paired-27b/000",
            self.task,
            self.goals[self.task["bddl_sha256"]],
        )
        self.assertTrue(b["false_success"] and b["depth_supported"])
        self.assertFalse(b["complete"])
        self.assertTrue(b["other_moved"])

    def test_one_late_bounce_prevents_stability_credit(self):
        self.data["judge.json"]["native_trace"][-9]["native"] = False
        r = self.check()
        self.assertTrue(r["native"])
        self.assertFalse(r["stable"] or r["complete"])

    def test_peak_motion_includes_non_goal_object_that_returned(self):
        states = self.data["judge.json"]["native_trace"]
        target = self.goals[self.task["bddl_sha256"]][1] + "_pos"
        states[-18]["poses"][target][0] += 0.08
        r = self.check()
        self.assertIn(target, r["other_moved"])
        self.assertFalse(r["complete"])

    def test_disallow_private_state_in_reasoning(self):
        self.data["public.json"]["native_trace"] = True
        with self.assertRaises(AssertionError):
            self.check()

    def test_dropped_control_cannot_be_hidden_by_success(self):
        self.data["trace.json"]["controls"].pop(104)
        with self.assertRaises(AssertionError):
            self.check()

    def test_forbid_oversized_control(self):
        self.data["trace.json"]["controls"][25]["action"][3] = 1.4
        with self.assertRaises(AssertionError):
            self.check()

    def test_inventory_must_use_the_saved_optical_frame(self):
        self.data["public.json"]["calls"][0]["inventory_frame"] = "0" * 64
        with self.assertRaises(AssertionError):
            self.check()
