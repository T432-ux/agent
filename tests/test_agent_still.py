"""A late single image cannot verify the history of a surface."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path[:0] = [str(SCRIPTS / p) for p in (".", "../src", "rua_transfer", "rua_stream")]
from rua_still.witness import View, confirm, match  # noqa: E402

WORDS = "MOVE A right 16 FROM self\nMOVE B above 14 FROM last"


def picture(t, *, span=0.14, offset=0, other=0.2):
    def piece(x, y, hue):
        return dict(xy=[x, y], top=0.045, width=0.043, length=0.043, hue=hue)

    parts = [piece(offset, 0.0, 2), piece(offset, span, 90), piece(other, 0.13, 125)]
    if t == 0:
        parts[0]["xy"] = [-0.16, 0.0]
        parts[1]["xy"] = [-0.16, -0.14]
    return View(t, str(t), dict(zip("CAB" if t % 2 else "ABC", parts, strict=True)))


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.history = [picture(t) for t in range(20, 30)]
        self.start = picture(0)

    def check(self):
        return confirm(self.start, 20, self.history, WORDS, history=True)

    def test_changed_letter_order_has_no_effect(self):
        self.assertIsNone(self.check())
        self.assertIsNone(
            confirm(self.start, 20, self.history[-1:], WORDS, history=False)
        )

    def test_motion_in_the_middle(self):
        self.history[4] = picture(24, offset=0.003)
        self.assertIsNone(
            confirm(self.start, 20, self.history[-1:], WORDS, history=False)
        )
        self.assertEqual(self.check(), "Reference still moving")
        self.history[4] = picture(24, span=0.115)
        self.assertEqual(self.check(), "Unsupported final placement")
        self.history[4] = picture(24, other=0.22)
        self.assertEqual(self.check(), "Other object moved")

    def test_minimum_identity_and_time_requirements(self):
        self.history[4] = self.history[3]
        with self.assertRaises(ValueError):
            self.check()
        self.history[4] = replace(self.history[3], tick=24, pieces={})
        self.assertIn("number", self.check())
        view = picture(24)
        view.pieces["A"]["hue"] = view.pieces["B"]["hue"]
        with self.assertRaises(ValueError):
            match(self.start.pieces, view.pieces)
        view = picture(24)
        view.pieces["A"]["top"] = float("nan")
        with self.assertRaises(ValueError):
            match(self.start.pieces, view.pieces)

    def test_only_supported_plans(self):
        for bad in (
            "STOP",
            "MOVE A right 18 FROM self",
            "MOVE A right 18 FROM self\nMOVE B below 10 FROM C",
        ):
            self.assertIsNotNone(
                confirm(self.start, 20, self.history, bad, history=True)
            )
