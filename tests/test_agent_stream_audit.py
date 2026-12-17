"""Negative controls for the simulation evidence. No GPU, model, or robot required."""

from copy import deepcopy
import json
import lzma
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from verify_rua_stream import (  # noqa: E402
    REPORT,
    ARCHIVE,
    audit_batch,
    inside,
    outcome,
    stats,
    timing,
)


class StreamAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with lzma.open(REPORT / ARCHIVE, "rt", encoding="utf8") as f:
            for line in f:
                name, manifest, records = json.loads(line)
                if name == "live-dev-4b-v3":
                    cls.m, cls.rs = manifest, records
                    return
        raise AssertionError("The registered development control is missing")

    def sample(self, family):
        i = next(i for i, c in enumerate(self.m["cases"]) if c["family"] == family)
        return deepcopy(self.m["cases"][i]), deepcopy(self.rs[i]), self.m["version"]

    def test_empty_stats_and_nearest_rank(self):
        self.assertEqual(stats([None]), {"n": 0})
        self.assertEqual(stats(range(1, 21)), dict(n=20, p50=10.5, p95=19, max=20))

    def test_identical_endpoints_require_matching_rgbd_and_pixels(self):
        self.assertEqual(audit_batch(self.m, self.rs)["paired_end_images"], 2)
        for key in ("png", "rgbd"):
            with self.subTest(key=key):
                altered = deepcopy(self.rs)
                pic = altered[1]["requests"][0]["images"][-1]
                pic[key] = "0" * 64
                with self.assertRaises((AssertionError, ValueError)):
                    audit_batch(self.m, altered)

    def test_operator_arrival_not_rounded_to_the_poll(self):
        c, r, v = self.sample("cancel")
        t = timing(c, r, v)
        self.assertGreater(t["reaction_ms"], 0)
        self.assertIsNone(t["replan_ms"])
        r["change"]["at"] = r["change"]["due"] - 1
        with self.assertRaises(AssertionError):
            outcome(c, r, v)

    def test_earlier_request_cannot_be_dispatched_after_language_replacement(self):
        c, r, v = self.sample("inflight")
        self.assertTrue(outcome(c, r, v)["passed"])
        self.assertEqual(outcome(c, r, v)["stale_replies"], 1)
        event = next(e for e in r["events"] if e["kind"] == "dispatch")
        event["request"] = 0
        with self.assertRaises(AssertionError):
            outcome(c, r, v)

    def test_grasp_cannot_be_replayed_under_new_epoch(self):
        c, r, v = self.sample("redirect")
        row = next(k for k in r["ticks"] if k["phase"] == "descend")
        row["action_epoch"] -= 1
        with self.assertRaises(AssertionError):
            outcome(c, r, v)

    def test_held_item_is_not_a_second_pick(self):
        c, r, v = self.sample("carry")
        good = outcome(c, r, v)
        self.assertTrue(good["passed"])
        self.assertEqual((good["close"], good["dispatches"]), (1, 2))
        q = r["requests"][-1]
        self.assertTrue(q["holding"])
        self.assertEqual(q["pair"], "H" + q["text"])
        q["holding"] = False
        with self.assertRaises(AssertionError):
            outcome(c, r, v)

    def test_wrong_tray_is_a_false_confirmation_even_with_correct_source(self):
        c, r, v = self.sample("static")
        c["tray"] = 1 - c["tray"]
        row = outcome(c, r, v)
        self.assertFalse(row["passed"])
        self.assertTrue(row["wrong_tray"])
        self.assertTrue(row["false_confirmation"])

    def test_one_unrelated_early_motion_counts_even_after_return(self):
        c, r, v = self.sample("static")
        index = (c["pick"] + 1) % 3
        r["ticks"][v["start"] + 1]["poses"][index][1] += 0.02
        row = outcome(c, r, v)
        self.assertTrue(row["wrong_motion"])
        self.assertFalse(row["passed"])

    def test_still_in_gripper_or_on_edge_is_not_placed(self):
        item = {"shape": "box", "half": [0.02, 0.03, 0.02]}
        room = {"xy": [0.0, 0.0]}
        self.assertTrue(inside([0, 0, 0.025, 1, 0, 0, 0], item, room))
        self.assertFalse(inside([0, 0, 0.15, 1, 0, 0, 0], item, room))
        self.assertFalse(
            inside([0.049, 0, 0.025, 0.9238795, 0, 0, 0.3826834], item, room)
        )
        self.assertFalse(inside([0, 0.029, 0.025, 1, 0, 0, 0], item, room))

    def test_blocked_stop_cannot_count_as_proactive_abstention(self):
        c, r, v = self.sample("absent")
        self.assertTrue(outcome(c, r, v)["passed"])
        r["status"] = "budget"
        r["events"][-1]["status"] = "budget"
        self.assertFalse(outcome(c, r, v)["passed"])

    def test_timestamps_cannot_precede_image_capture(self):
        c, r, v = self.sample("history")
        r["requests"][0]["sent"] = r["requests"][0]["captured"] - 1
        with self.assertRaises(AssertionError):
            outcome(c, r, v)


if __name__ == "__main__":
    unittest.main()
