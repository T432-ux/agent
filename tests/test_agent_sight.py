"""Independent checks for the visible contact response and its event log."""

from copy import deepcopy
from pathlib import Path
import sys
from types import SimpleNamespace as Box
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_sight.adapt import Response, progress, stage, update  # noqa: E402
from rua_sight.contact import compare, outline, stamp  # noqa: E402
from rua_slide.geometry import polygon  # noqa: E402
from verify_rua_glide import check_watch  # noqa: E402


def match(mm=9.0):
    return dict(
        status="seen",
        colour=300,
        area=350,
        turn=0.0,
        pixels=[1, 3],
        covered=280,
        cross_mm=mm,
        along_mm=1.0,
        gain=0.1,
    )


def turn():
    return dict(
        path=[[0.0, 0.003 * i, 0.055 * i] for i in range(19)],
        planes=[-0.02, 0.01],
        forward=True,
        ticks=18,
        tick=7,
    )


class AdaptTests(unittest.TestCase):
    def test_only_exterior_turn_can_recenter(self):
        plan = turn()
        self.assertEqual(stage(plan, 6, "bend"), "adjust")
        self.assertEqual(stage(plan, 16, "bend"), "record")
        self.assertEqual(stage(plan, 16, "outer"), "adjust")
        self.assertEqual(stage({**plan, "trim": "along"}, 6, "bend"), "record")
        plan["forward"] = False
        self.assertEqual(stage(plan, 6, "bend"), "record")
        self.assertEqual(stage(plan, 6, "adjust"), "adjust")
        self.assertEqual(stage(plan, 6, "record"), "record")

    def test_rate_and_displacement_are_bounded(self):
        state = Response()
        value = 0.0
        for _ in range(5):
            state = update(state, match(), "adjust", 8)
            for j in range(4):
                nxt = progress(value, state.target_mm)
                self.assertLessEqual(abs(nxt - value), 1.1500001)
                value = nxt
        self.assertEqual(state.target_mm, 13.0)
        self.assertEqual(value, 13.0)
        self.assertEqual(state.evidence, 5)
        newer = update(state, match(-8.0), "adjust", 8)
        self.assertEqual(newer.evidence, -1)
        self.assertEqual(newer.target_mm, 9.0)
        self.assertAlmostEqual(progress(value, newer.target_mm), 11.85)

    def test_insufficient_evidence_never_shifts_contact(self):
        for m in [
            dict(status="edge"),
            dict(status="unknown"),
            match(3.99),
            dict(match(), gain=0.01),
            dict(match(), covered=211),
            dict(status="lost", area=100, colour=31),
        ]:
            self.assertEqual(update(Response(), m, "adjust", 17), Response())
        self.assertFalse(update(Response(), match(18.0), "record", 8).release)
        self.assertFalse(update(Response(), match(18.0), "adjust", 2).release)

    def test_withdrawal_ends_this_contact(self):
        for q, mode in [
            (match(14.0), "adjust"),
            (match(), "withdraw"),
            (dict(status="lost", area=500, colour=160), "adjust"),
        ]:
            cmd = update(Response(), q, mode, 6)
            self.assertTrue(cmd.release)
            with self.assertRaises(ValueError):
                update(cmd, q, mode, 5)
        with self.assertRaises(ValueError):
            update(Response(), match(), "other", 6)

    def test_partial_path_permitted_only_with_evidence(self):
        plan = turn()
        seq = ["above", "lower"] + ["slide"] * 10 + ["separate", "rise", "reveal"]
        watches = [
            dict(
                tick=15,
                index=6,
                contact=match(),
                offset_mm=0.0,
                aim_mm=4.0,
                leave=False,
                elapsed_ms=2.1,
            ),
            dict(
                tick=19,
                index=10,
                contact=match(14.0),
                offset_mm=4.0,
                aim_mm=4.0,
                leave=True,
                elapsed_ms=2.8,
            ),
        ]
        self.assertTrue(check_watch(plan, seq, watches, True))
        for field, val in [
            ("index", 11),
            ("tick", 18),
            ("aim_mm", 6.0),
            ("offset_mm", 2.0),
            ("leave", False),
            ("elapsed_ms", 0.0),
        ]:
            altered = deepcopy(watches)
            altered[1][field] = val
            with self.subTest(field=field), self.assertRaises(AssertionError):
                check_watch(plan, seq, altered, True)
        with self.assertRaises(AssertionError):
            check_watch(plan, seq, [], True)
        with self.assertRaises(AssertionError):
            check_watch(plan, seq + ["settle"], watches, True)
        with self.assertRaises(AssertionError):
            check_watch({**plan, "trim": "cross"}, seq, watches, True)

    def test_partial_contact_without_actions_is_rejected(self):
        with self.assertRaises(AssertionError):
            check_watch(turn(), ["above", "lower"], [{}], False)
        self.assertFalse(check_watch(turn(), ["above", "lower"], [], False))


class VisibleTests(unittest.TestCase):
    def setUp(self):
        part = polygon(
            [[-0.045, -0.021], [0.045, -0.021], [0.045, 0.021], [-0.045, 0.021]]
        )
        self.frame = Box(object=Box(hue=0), pad=Box(shape=part), pose=Box(height=0.024))
        self.c = np.array([0.085, -0.10])
        self.bg = np.full((480, 640, 3), 137, np.uint8)

    def test_neutral_or_unobservable_pixels_do_not_invent_motion(self):
        result = compare(self.bg, self.frame, self.c, 0.0, 0.0)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["colour"], 0)
        self.assertEqual(
            compare(self.bg, self.frame, [1.1, 0.0], 0.0, 0.0), {"status": "edge"}
        )

    def test_opposite_visible_displacements_have_opposite_signs(self):
        for sign in [-1, 1]:
            # Place an independently translated mask on an untextured table.
            xy = self.c + [0.0, sign * 0.012]
            bits = stamp(
                outline(self.frame.pad.shape, xy, 0.0, 0.024),
                np.zeros(2),
                self.bg.shape[:2],
            )
            image = self.bg.copy()
            image[bits > 0] = [240, 18, 32]
            result = compare(image, self.frame, self.c, 0.0, 0.0)
            self.assertEqual(result["status"], "seen")
            self.assertGreater(result["gain"], 0.035)
            self.assertGreater(sign * result["cross_mm"], 7.0)
            self.assertLess(abs(result["along_mm"]), 4.0)
