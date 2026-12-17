"""Sampling and measurement contracts. No HDF5 or access to either robot interface."""

from copy import deepcopy
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import verify_rua_wrist as audit  # noqa: E402
from windows import changes, indices, LONG, SHORT, schedule  # noqa: E402
from gaps import opinion, reduce  # noqa: E402


class WindowTests(unittest.TestCase):
    def test_natural_windows_have_identical_last_frame(self):
        xs = [0.8] * 60 + [0.2] * 70 + [0.8] * 70
        group = [{"states": {"left": xs}}]
        pairs = changes(xs)
        self.assertEqual([code for _, code in pairs], ["C", "O"])
        ts = schedule(group)
        self.assertEqual(len(ts), 4)
        for end, _ in pairs:
            self.assertEqual(indices(end, LONG)[-1], indices(end, SHORT)[-1])
            self.assertEqual(len(indices(end, SHORT)), 5)
            self.assertEqual(len(indices(end, LONG)), 5)
            self.assertEqual({t["span"] for t in ts if t["end"] == end}, {SHORT, LONG})

    def test_unsettled_tail_cannot_become_a_still_window(self):
        self.assertEqual(changes([0.7] * 80 + [0.3] * 19), [])
        self.assertEqual(changes([0.45] * 120), [])
        self.assertEqual(changes([0.59] * 60 + [0.45] * 70), [])

    def test_sign_and_missing_measurements(self):
        def sample(a, b, confidence=(0.8, 0.8)):
            return reduce([dict(left=a, right=b, confidence=confidence)])

        self.assertEqual(opinion(sample(10, -10)), "C")
        self.assertEqual(opinion(sample(-10, 10)), "O")
        self.assertEqual(opinion(sample(3, -2)), "S")
        self.assertEqual(opinion(sample(8, -12, (0.1, 0.1))), "X")

    def test_pair_credit_requires_change_and_stillness(self):
        selection = dict(
            records=[dict(task="A", robot="demo")],
            windows=[
                dict(file=0, side="left", end=61, target=label) for label in ("C", "S")
            ],
        )
        a = audit.summarize(selection, ["S", "S"])
        self.assertEqual((a["correct"], a["both"], a["pairs"]), (1, 0, 1))
        b = audit.summarize(selection, ["O", "C"])
        self.assertEqual((b["reversed"], b["false_motion"]), (1, 1))


class RecordingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel = audit.read_archive(audit.REPORT)["panels"]["dev"]

    def test_same_last_pose_does_not_receive_distinct_last_only_answers(self):
        copy = deepcopy(self.panel)
        reuse = next(q for q in copy["batches"]["4b-last"]["rows"] if "reused" in q)
        reuse["text"] = "C" if reuse["text"] != "C" else "O"
        with self.assertRaises(AssertionError):
            audit.score(copy)

    def test_mismatched_sensor_frame_is_detected(self):
        copy = deepcopy(self.panel)
        copy["batches"]["27b-clip"]["rows"][0]["images"][2] = "0" * 64
        with self.assertRaises(AssertionError):
            audit.score(copy)

    def test_cannot_change_holdout_labels(self):
        panel = deepcopy(self.panel)
        panel["windows"][0]["target"] = "X"
        with self.assertRaises(AssertionError):
            audit.check_protocol(panel, "dev", panel["protocol"]["version"], False)

    def test_geometric_result_must_follow_raw_estimates(self):
        copy = deepcopy(self.panel)
        copy["batches"]["27b-measured"]["rows"][2]["features"]["gaps"] = [99] * 4
        with self.assertRaises(AssertionError):
            audit.score(copy)
