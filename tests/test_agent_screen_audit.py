"""Checks for the simulation screen safeguards and action records. No GPU."""

import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_screen.receipt import parse, reject, hold_count, axis_record, field_record  # noqa: E402
from verify_rua_screen import HOME, keyboard, press, pose_ok  # noqa: E402


class ScreenTests(unittest.TestCase):
    def test_keys_and_hit_rectangles_are_bijective(self):
        a, b = keyboard(1), keyboard(2)
        self.assertEqual(set(a), set(b))
        self.assertEqual(len(set(action for action, _ in a.values())), 16)
        self.assertEqual(len(set(tuple(c) for _, c in a.values())), 16)
        self.assertNotEqual(a, b)

    def test_single_button_respects_units_and_workspace(self):
        eq = self.assertAlmostEqual
        p = press(HOME, "x+", 3)
        eq(p[0], 0.045)
        eq(press(p, "yaw-", 4)[5], math.radians(-20))
        eq(press(p, "y-", 6)[1], -0.238)
        self.assertTrue(pose_ok(p, [45, -212, 155, 0, 0, 0]))
        self.assertFalse(pose_ok(p, [45, -212, 155, 0, 0, 5]))

    def test_correction_cannot_replace_different_button(self):
        p = parse("NOW -15 -212 155 0 0 0\nAIM -15 -122 125 0 0 0\nKEY F6")
        visible = p["seen"][:]
        self.assertIsNotNone(reject(p, visible, "x+"))
        self.assertIsNotNone(reject(p, visible, "y-"))
        self.assertIsNone(reject(p, visible, "y+"))
        self.assertEqual(p["key"], "F6")
        self.assertIsNotNone(reject(p, visible, "done"))
        self.assertIsNone(reject(p, visible, "stop"))
        self.assertEqual(p["seen"], visible)

    def test_misread_encoder_does_not_authorize_motion(self):
        p = parse("NOW 10 0 100 0 0 0\nAIM 25 0 100 0 0 0\nKEY A1")
        self.assertIsNotNone(reject(p, [0, 0, 100, 0, 0, 0], "x+"))
        self.assertIsNone(reject(p, [0, 0, 100, 0, 0, 0], "stop"))

    def test_hold_uses_one_selected_axis_and_limits_duration(self):
        p = parse("NOW 0 -212 155 0 0 0\nAIM 90 -10 155 0 12 -13\nKEY G1")
        visible = p["seen"][:]
        for action, n in [
            ("x+", 6),
            ("y+", 9),
            ("pitch+", 2),
            ("yaw-", 3),
            ("close", 1),
        ]:
            self.assertEqual(hold_count(p, visible, action), n)
        self.assertIsNotNone(reject(p, visible, "x-"))
        self.assertIsNotNone(reject(p, visible, "z+"))
        self.assertEqual(p["key"], "G1")
        self.assertEqual(p["seen"], visible)

    def test_axis_receipt_cannot_alter_any_unselected_channel(self):
        current = [0, -212, 155, 10, 5, 3]
        record = axis_record("F -212 -107", current, "y+")
        self.assertEqual(record["aim"], [0, -107, 155, 10, 5, 3])
        self.assertEqual(hold_count(record, current, "y+"), 7)
        self.assertIsNotNone(reject(record, current, "x+"))
        wrong = axis_record("F -212 -107", current, "roll+")
        self.assertIsNotNone(reject(wrong, current, "roll+"))
        self.assertEqual(axis_record("A 1 100", current, "stop")["aim"], current)
        with self.assertRaises(ValueError):
            axis_record("F -212 -107\\nA 0 0", current, "y+")

    def test_field_is_checked_independently_of_the_hotkey(self):
        current = [0, -212, 155, 0, 0, 0]
        item = field_record("Y -212 -107 J", current)
        self.assertIsNone(reject(item, current, "y+"))
        self.assertEqual(hold_count(item, current, "y+"), 7)
        for mismatch in ("y-", "x+", "close", "done"):
            self.assertTrue(reject(item, current, mismatch))
        self.assertIsNone(reject(item, current, "stop"))
        for wrong in ("J -212 -107", "X 0 15 A2", "DONE F\nCLOSE A", "PITCH 0 1000 A"):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                field_record(wrong, current)
        hold = field_record("CLOSE F", current)
        self.assertIsNone(reject(hold, current, "close"))
        self.assertTrue(reject(hold, current, "done"))
        self.assertEqual(current, [0, -212, 155, 0, 0, 0])

    def test_malformed_or_executable_reply_is_not_a_click(self):
        for item in (
            "G0",
            "A1\nB2",
            "KEY A1",
            "open()",
            "NOW 0 0 0 0 0 0\nAIM 0 0 0 0 0 0\nKEY B1\nKEY J9",
        ):
            with self.subTest(item=item), self.assertRaises(ValueError):
                parse(item)
