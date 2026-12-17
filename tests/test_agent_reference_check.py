"""A semantic veto may decline a proposal but cannot fix it or introduce a new one."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_reference_check import conflict, direction, terms  # noqa: E402


class TestReferences(unittest.TestCase):
    def setUp(self):
        self.seen = ["spring green", "red", "azure"]

    def test_whole_names(self):
        self.assertEqual(
            terms("spring green and red, 粉红色、天蓝色、黄绿色"),
            ["spring green", "red", "pink", "azure", "chartreuse"],
        )
        self.assertEqual(terms("infrared"), [])
        self.assertEqual(
            terms("天蓝色、蓝色、春绿色、绿色、黄绿色、玫红色"),
            ["azure", "blue", "spring green", "green", "chartreuse", "rose"],
        )

    def test_direction_needs_evidence(self):
        self.assertIsNone(direction("highest quality"))
        self.assertIsNone(direction("from bottom to top going downwards"))
        self.assertTrue(direction("from base to highest"))
        self.assertFalse(direction("from the top to the table"))
        self.assertTrue(direction("由低向上"))
        self.assertFalse(direction("从顶到底"))
        self.assertIsNone(direction("pick any two"))

    def test_never_replace_a_choice(self):
        chosen = ["T", "red", "azure", "spring green"]
        before = chosen.copy()
        words = "from top to bottom, red, azure, spring green"
        self.assertEqual(conflict(words, self.seen, chosen), "direction")
        self.assertEqual(before, chosen)
        self.assertIsNone(conflict(words, self.seen, ["X"]))
        self.assertIsNone(conflict(words, self.seen, ["T", *chosen[:0:-1]]))
        self.assertEqual(
            conflict("叠放，顺序从底到顶是红色、春绿色、天蓝色", self.seen, chosen),
            "direction",
        )
        self.assertIsNone(
            conflict("任意顺序叠放红色、天蓝色、春绿色", self.seen, ["U", *chosen[1:]])
        )

    def test_negation_missing_duplicate_and_inventory(self):
        hold = ["H", "red"]
        self.assertIsNone(
            conflict("You see red, azure. Lift only red.", self.seen, hold)
        )
        for words, seen in (
            ("Hold the violet object", self.seen),
            ("拿起粉红色的积木", self.seen),
            ("lift the purple red block", self.seen),
            ("Don't lift the red one", self.seen),
            ("lift red or azure", self.seen),
            ("lift red", self.seen + ["red"]),
            ("停止，别动红色那个", self.seen),
            ("Pick up the red item", ["azure"]),
        ):
            with self.subTest(words=words, seen=seen):
                self.assertTrue(conflict(words, seen, hold))
