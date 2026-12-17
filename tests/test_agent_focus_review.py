"""Blind review of a selected source and a nearby alternative. No physical credit."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from rua_focus import zoom  # noqa:E402
from rua_focus import experiment as reader  # noqa:E402
import verify_rua_focus as audit  # noqa:E402


class TestReview(unittest.TestCase):
    def test_alternate_is_separate_and_prefers_like(self):
        items = {
            k: SimpleNamespace(form=f, xy=xy)
            for k, f, xy in (
                ("A", "rim", (0.0, 0.0)),
                ("B", "tab", (0.01, 0.01)),
                ("C", "rim", (0.1, 0.15)),
                ("D", "rim", (0.0, 0.03)),
            )
        }
        self.assertEqual(zoom.alternate("GAD", items, "ABCD"), "C")
        self.assertIsNone(zoom.alternate("GAD", items, "AD"))
        self.assertIsNone(zoom.candidate(["OA", "CB"]))
        self.assertIsNone(zoom.candidate(["GAB", "RAB"]))
        self.assertEqual(zoom.candidate(["OA", "IBA"]), "IBA")

    def test_no_status_or_truth_in_case_selection(self):
        items = {
            k: dict(form="rim", length=0.07, width=0.045, top=0.04, xy=(i * 0.1, -0.05))
            for i, k in enumerate("ABC")
        }
        rec = dict(program=["GAC"], initial=dict(table=0.0, items=items))
        a = reader.subjects(rec)
        rec.update(status="MotionStop", native=True, wrong_motion=1, task_id=9)
        self.assertEqual(a, reader.subjects(rec))
        self.assertEqual(a, audit.select([rec]))
        self.assertEqual(reader.schedule([a, None]), audit.schedule([a, None]))
        self.assertEqual(a["other"], "B")

    def test_same_point_in_global_and_zooms(self):
        pixels = np.zeros((1344, 1344, 3), np.uint8)
        pixels[310:351, 400:441, 1] = 255
        out = zoom.illustrate(pixels, (420, 330), True)
        self.assertEqual(out.size, (768, 512))
        for xy in ((160, 126), (640, 128), (640, 384)):
            self.assertEqual(out.getpixel(xy), (0, 255, 0))
        with self.assertRaises(ValueError):
            zoom.illustrate(pixels, (1344, 0), True)

    def test_veto_without_positive_evidence_costs_completions(self):
        good = dict(
            native=True,
            complete=True,
            false_confirmation=False,
            wrong_motion=False,
            first_action_ms=1052,
        )
        bad = dict(
            native=False,
            complete=False,
            false_confirmation=True,
            wrong_motion=True,
            first_action_ms=2113,
        )
        t = audit.tradeoff([good, bad, good], {0: "X", 1: "N"})
        self.assertEqual(t["n"], 3)
        self.assertEqual(t["negative"]["complete"]["kept"], 2)
        self.assertEqual(t["require_yes"]["complete"]["kept"], 1)
        self.assertEqual(t["negative"]["wrong_motion"]["removed"], 1)
        self.assertEqual(t["require_yes"]["false_confirmation"]["kept"], 0)
        with self.assertRaises(AssertionError):
            audit.tradeoff([good], {1: "Y"})
