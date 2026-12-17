"""Check ordered placement and counterexamples to credit for a plausible final image."""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "src",
        "scripts",
        "scripts/rua_sequence",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts/rua_console",
    )
]
from observe import Region, Shot  # noqa: E402
from program import parse, compile_motion, Term, current_ref  # noqa: E402
from verify_rua_sequence import physical  # noqa: E402


def patch(x, y, hue):
    return Region((x, y), 0.044, 0.044, 0.048, 0, hue, (10, 20, 30, 40), "piece")


class ProgramTests(unittest.TestCase):
    def setUp(self):
        self.shot = Shot(
            32,
            7,
            np.zeros((1, 1, 3)),
            {"A": patch(-0.114, 0, 0), "B": patch(0.122, 0.09, 80)},
            "f",
        )

    def test_full_and_update_are_disjoint_languages(self):
        self.assertEqual(parse("AL080,BU125", "AB")[1], Term("B", "U", 125))
        self.assertEqual(parse("BU125", "AB", True), (Term("B", "U", 125),))
        self.assertEqual(parse("X", "AB"), ())
        for bad in (
            "AL080",
            "AL080,AU125",
            "AL063,BU125",
            "AL080,BU192",
            "AL080,CU125",
            "AL080,BU125\n",
            "AL080,BU125,CD080",
        ):
            with self.subTest(text=bad), self.assertRaises(ValueError):
                parse(bad, "AB")
        with self.assertRaises(ValueError):
            parse("AL080,BU125", "AB", True)

    def test_contract_binds_current_reference_then_moves_signed_distance(self):
        result = compile_motion(self.shot, "B", Term("B", "D", 120), "A")
        req = result["request"]
        self.assertEqual(req["observation_id"], "frame32")
        self.assertEqual(
            req["alignments"], ({"step": 1, "axis": "x", "landmark_id": "A"},)
        )
        self.assertEqual(req["moves_mm"], ((-236, 0, 0), (0, -210, 0)))
        np.testing.assert_allclose(result["goal"], [-0.114, -0.12])
        changed = replace(
            self.shot, regions={"B": patch(-0.073, 0, 0), "C": patch(0.122, 0.09, 80)}
        )
        tag = current_ref(changed, self.shot.regions["A"])
        self.assertEqual(tag, "B")
        self.assertAlmostEqual(
            compile_motion(changed, "C", Term("C", "D", 120), tag)["goal"][0], -0.073
        )

    def test_ambiguous_occupied_and_outside_are_rejected(self):
        for new in (patch(-0.114, 0.125, 130), patch(0.124, 0.01, 80)):
            shot = replace(self.shot, regions={**self.shot.regions, "C": new})
            with self.assertRaises(ValueError):
                compile_motion(shot, "B", Term("B", "U", 125), "A")
        with self.assertRaises(ValueError):
            compile_motion(self.shot, "A", Term("A", "U", 160), "B")
        with self.assertRaises(ValueError):
            compile_motion(self.shot, "A", Term("A", "D", 120), "A")


class PrivateScoreTests(unittest.TestCase):
    def setUp(self):
        self.c = dict(
            first=0,
            second=1,
            family="pushed",
            desired_mm=[100, 0],
            relation_mm=[0, -110],
            force=[0.5, 0],
            layout={"pieces": [{"half": [0.02] * 3}] * 3},
        )

        def state(x, y, phase="hold"):
            return dict(
                phase=phase,
                actual=[0] * 6 + [0.052],
                poses=[
                    [*x, 1, 0, 0, 0],
                    [*y, 1, 0, 0, 0],
                    [0.2, 0.2, 0.02, 1, 0, 0, 0],
                ],
            )

        a, b = (-0.1, 0, 0.02), (0.1, 0.1, 0.02)
        self.rows = [
            state(a, b),
            state((0, 0, 0.14), b, "lift"),
            state((0, 0, 0.02), b),
            state((0, 0, 0.02), b, "close"),
            state((0.04, 0, 0.02), (0.1, 0.1, 0.14), "lift"),
        ]
        self.rows.extend(state((0.04, 0, 0.02), (0.04, -0.11, 0.02)) for _ in range(6))

    def check(self):
        return physical(self.c, self.rows, 2, start=0)

    def test_live_anchor_must_hold_through_six_samples(self):
        self.assertTrue(self.check()["physical"])
        self.rows[-6]["poses"][1][0] = 0.0
        self.assertFalse(self.check()["physical"])
        self.assertEqual(self.check()["final_error_mm"], 40)

    def test_no_credit_for_shortcut_or_touching_a_third_piece(self):
        initial = deepcopy(self.rows)
        for tick, piece, axis, val in (
            (4, 1, 2, 0.02),
            (2, 0, 0, 0.04),
            (1, 1, 0, 0.13),
            (4, 2, 1, 0.16),
            (-1, 0, 2, 0.08),
        ):
            self.rows = deepcopy(initial)
            self.rows[tick]["poses"][piece][axis] = val
            with self.subTest(change=(tick, piece, axis)):
                self.assertFalse(self.check()["physical"])

    def test_cancel_needs_preserved_first_and_no_second_grip(self):
        self.c.update(force=None, family="cancel")
        self.rows = self.rows[:3] + [deepcopy(self.rows[2]) for _ in range(7)]
        self.assertTrue(self.check()["physical"])
        self.rows[4]["phase"] = "close"
        self.assertFalse(self.check()["physical"])


if __name__ == "__main__":
    unittest.main()
