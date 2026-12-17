"""A local edit may not set direction, distance, destination, or completed work."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("src", "scripts")]
from rua_edit import compatible, replacement  # noqa: E402


class TestRemaining(unittest.TestCase):
    def test_one_untouched_motion(self):
        for words, expected in (
            ("Change the second piece to green. Keep everything else.", "green"),
            (
                "Replace the next block with the blue object, retain the rest as is.",
                "blue",
            ),
            ("第二件换成青色物体，其余要求保持。", "cyan"),
            ("第二个积木改为红色，其他保持不变。", "red"),
        ):
            with self.subTest(words=words):
                self.assertEqual(replacement(words), expected)

    def test_multi_field_or_ambiguous_edits_are_not_patches(self):
        for words in (
            "Use red.",
            "Change the second piece to a red tray. Keep everything else.",
            "Change the first piece to red. Keep everything else.",
            "Change the second piece to red or blue. Keep everything else.",
            "Change the second piece to red, 55 mm right. Keep the rest.",
            "Change the second piece to red. Keep everything else. Stop.",
            "第二件改成红色，其他保持。改成上方。",
            "第二件改成非红色，其他保持。",
            "第二件换成红盘，其余要求保持。",
            "取消第二次搬运。",
        ):
            with self.subTest(words=words):
                self.assertIsNone(replacement(words))

    def test_contradictions_and_missing_colors_do_not_authorize(self):
        for role, color in [
            ("container", "blue"),
            ("graspable", None),
            ("graspable", "red"),
        ]:
            self.assertFalse(compatible("blue", dict(role=role, color_hint=color)))
        self.assertTrue(compatible("blue", dict(role="graspable", color_hint="blue")))
