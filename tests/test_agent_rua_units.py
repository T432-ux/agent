"""Quantity evidence must be explicit and independent of the private goal."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from rua_units.listening import magnitude, permits, number, NUMBERS, VOCABULARY  # noqa: E402
from rua_units.phrases import batch  # noqa: E402


class QuantityTests(unittest.TestCase):
    def test_explicit_quantity(self):
        for words, cm in (
            ("按它第一次的移动放十一厘米", 11),
            ("最后一次，距离是二十公分", 20),
            ("第一次一百一十毫米", 11),
            ("最后一次，280 毫米", 28),
            ("二百零八毫米", None),
            ("改成100毫米", 10),
            ("十四厘米", 14),
            ("十厘米", 10),
        ):
            self.assertEqual(magnitude(words), cm)
        self.assertTrue(permits("十五厘米", "last 15"))
        self.assertFalse(permits("十五厘米", "last 16"))
        self.assertFalse(permits("十五厘米", "up 15"))
        self.assertFalse(permits("十字里你", "first 10"))
        self.assertFalse(permits("十字厘米", "last 10"))

    def test_discard_uncertainty(self):
        for words in (
            "放十四",
            "沿着第一次移动",
            "一百一十",
            "3.14厘米",
            "2.10厘米",
            "负十二厘米",
            "先别放十四公分",
            "十厘米或十四厘米",
            "十二或十六厘米",
            "十到二十厘米",
            "十一厘米左右",
            "十厘米取消",
            "改成七厘米",
            "三十一厘米",
            "一分米",
            "距离改成零九厘米",
            "放一百二十一毫米",
            "第十次运动",
            "零厘米",
            "十二厘米和三十毫米",
        ):
            with self.subTest(words=words):
                self.assertIsNone(magnitude(words))

    def test_no_omitted_measurements(self):
        self.assertEqual(len(NUMBERS), 999)
        self.assertTrue({number(n) for n in range(1, 100)}.issubset(VOCABULARY))
        self.assertEqual(number(109), "一百零九")
        self.assertEqual(number(120), "一百二十")
        cases = batch()
        self.assertEqual(len(cases), 178)
        self.assertEqual(sum(x.cm is None for x in cases), 40)
        for x in cases:
            self.assertEqual(magnitude(x.words), x.cm, x.words)


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class MovementTests(unittest.TestCase):
    def test_held_inputs(self):
        import run_rua_units

        group = run_rua_units.groups("held")
        self.assertEqual(len(group), 12)
        self.assertEqual(len({repr(s[0].case.layout) for s in group}), 12)
        known = {repr(s[0].case.layout) for s in run_rua_units.bearing.unit("novel")}
        for g in group:
            self.assertNotIn(repr(g[0].case.layout), known)
            v = {s.variant: s for s in g}
            self.assertEqual(set(v), {"out", "mirror", "reword", "pause", "single"})
            self.assertEqual(v["out"].case.edit, v["mirror"].case.edit)
            self.assertEqual(v["out"].motion, v["reword"].motion)
            for s in g:
                self.assertEqual(
                    magnitude(s.case.edit),
                    s.case.changed[-1] if s.which != "pause" else None,
                )
