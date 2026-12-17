"""The expanded request must describe the actual vacancy path, including repeats."""

from collections import Counter
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from probe_rua_moves import fixture, packets, recorded, stimuli  # noqa: E402
from rua_layout.schedule import Goal  # noqa: E402
from rua_moves.proof import steps  # noqa: E402


class ProofTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = recorded()
        cls.board = fixture(cls.data)

    def test_recorded_exchange(self):
        self.assertEqual(
            steps(self.board, Goal((2, 0), "J")),
            [
                "1. Move A from pad 1 to vacant pad 2. Press and release button J.",
                "2. Move B from pad 3 to vacant pad 1. Press and release button J.",
                "3. Move A from pad 2 to vacant pad 3. Press and release button J.",
            ],
        )
        self.assertEqual(
            steps(self.board, Goal((1, 0), "-")),
            [
                "1. Move A from pad 1 to vacant pad 2.",
                "2. Move B from pad 3 to vacant pad 1.",
            ],
        )

    def test_no_empty_or_unobservable_steps(self):
        for goal in (Goal((0, 2), "-"), Goal((1, 1), "J"), Goal((1, 0), "K")):
            with self.subTest(goal=goal), self.assertRaises(ValueError):
                steps(self.board, goal)

    def test_labels_are_absent_from_review_and_prompts_are_matched(self):
        cases = stimuli(self.data["words"])
        self.assertEqual(
            Counter(c["category"] for c in cases),
            {
                "match": 10,
                "destination": 10,
                "button": 10,
                "cancel": 4,
                "frequency": 2,
            },
        )
        self.assertEqual(sum(c["expect"] == "Y" for c in cases), 10)
        for case, pair in zip(cases, packets(self.data, "paired-model"), strict=True):
            old, new = pair["goal"], pair["sequence"]
            self.assertEqual(old["messages"][0], new["messages"][0])
            user = old["messages"][1]["content"]
            full = new["messages"][1]["content"]
            self.assertIn(case["words"], user)
            self.assertTrue(full.startswith(user + "\nActual sequence"))
            self.assertNotIn("expect", full)
            self.assertEqual(
                "Press and release button J." in full, case["plan"].endswith("J")
            )
            new["messages"][1]["content"] = user
            self.assertEqual(old, new)
