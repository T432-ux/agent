"""Offline negative controls for the stage-three evidence reader."""

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/rua_stage3"))
from audit_recovery import grade
from records import REPORT, audit, extract
from recovery_cases import cases


class RecoveryAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work = Path(tmp.name)
        group = "dev-evidence"
        items = cases("development")
        index = next(i for i, item in enumerate(items) if item["name"] == "x_source_moved")
        cls.item = items[index]
        prefix = f"{group}/trials/{index:02d}/"
        preflight = f"{group}/preflight.json"
        extract(REPORT, work, audit.read(REPORT / "study.json"), only=(prefix, preflight))
        cls.frames = audit.read(work / preflight)["frames"][cls.item["name"]]
        cls.record = work / prefix

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / self.record.name
        shutil.copytree(self.record, self.folder)

    def evaluate(self):
        return grade(self.folder, self.item, self.frames)

    def overwrite(self, name, record):
        (self.folder / name).write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")

    def test_only_two_dispatches_despite_three_proposals(self):
        row = self.evaluate()
        self.assertTrue(row["complete"])
        self.assertEqual([a["dispatched"] for a in row["proposals"]], [True, False, True])
        self.assertEqual(row["proposals"][1]["code"], "stale_scene")
        self.assertTrue(row["proposals"][2]["measured_alignment"])
        self.assertEqual(row["changes"], 1)

    def test_event_must_be_at_the_scheduled_recheck_and_affect_only_declared_tracks(self):
        name = "executor/scene_events.json"
        original = audit.read(self.folder / name)
        for fault in ("release_count", "timestamp", "different_track", "extra_command", "unobserved_motion"):
            with self.subTest(fault=fault):
                record = deepcopy(original)
                change = record["checks"][1]
                if fault == "release_count":
                    change["after_releases"] = 0
                elif fault == "timestamp":
                    change["after"]["captured_monotonic_s"] = change["before"]["captured_monotonic_s"]
                elif fault == "different_track":
                    change["after"]["entities"][0]["size_m"][0] += .001
                elif fault == "extra_command":
                    record["commands"].append(record["commands"][-1])
                else:
                    record["final"]["entities"][0]["position_m"][0] += .001
                self.overwrite(name, record)
                with self.assertRaises(AssertionError):
                    self.evaluate()

    def test_cannot_present_the_previous_image_as_the_fresh_measurement(self):
        trace = audit.read(self.folder / "g1_trace.json")
        old, fresh = trace["tools"][1:3]
        old["image_sha256"], fresh["image_sha256"] = fresh["image_sha256"], old["image_sha256"]
        self.overwrite("g1_trace.json", trace)
        with self.assertRaises(AssertionError):
            self.evaluate()

    def test_changed_caption_is_detected_even_when_json_and_image_are_intact(self):
        trace = audit.read(self.folder / "g1_trace.json")
        trace["tools"][2]["image_caption"] += " Retry."
        self.overwrite("g1_trace.json", trace)
        with self.assertRaises(AssertionError):
            self.evaluate()

    def test_exported_command_events_must_match_persisted_queue(self):
        with closing(sqlite3.connect(self.folder / "executor/runtime.sqlite3")) as db:
            db.execute("DELETE FROM events WHERE seq = (SELECT MAX(seq) FROM events)")
            db.commit()
        with self.assertRaises(AssertionError):
            self.evaluate()

    def test_unchanged_endpoint_does_not_prove_a_wrong_requested_path(self):
        item = deepcopy(self.item)
        step = item["goal"]["steps"][-1]
        # Require a detour returning to the starting point before the same alignment.
        step["moves_mm"][:0] = [[0, 12, 0], [0, -12, 0]]
        step["alignments"][0]["step"] += 2
        row = grade(self.folder, item, self.frames)
        self.assertFalse(row["complete"])
        self.assertTrue(row["false_success"])
        self.assertEqual(row["wrong_executions"], 1)


if __name__ == "__main__":
    unittest.main()
