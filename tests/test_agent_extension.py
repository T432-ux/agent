"""A mixed benchmark must have 6500 different task/state pairs per deployment."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from verify_rua_suites import combine, coverage, version  # noqa:E402
from verify_rua_unified import order, SMALL  # noqa:E402


def entries(part):
    return [dict(suite=s, index=i, state=j) for s, i, j in order(part)]


class Extra(unittest.TestCase):
    def test_full_grid(self):
        parts = (
            ["dev", "transfer"]
            + [f"mixed-{i:02}" for i in range(0, 50, 5)]
            + [f"extra-{i:02}" for i in range(50)]
        )
        cells = combine({k: entries(k) for k in parts})
        self.assertEqual(len(cells), 6500)
        for key, counts in coverage(cells).items():
            n = 10 if key in SMALL else 90
            self.assertEqual(counts["complete_states"], list(range(50)))
            self.assertEqual(counts["complete_tasks"], list(range(n)))

    def test_development_repeats_excluded(self):
        parts = ["dev", "transfer", "extra-00"]
        cells = combine({k: entries(k) for k in parts})
        self.assertEqual(len(cells), 90)
        self.assertEqual(coverage(cells)["libero_90"]["complete_states"], [0])
        self.assertFalse(coverage(cells)["libero_90"]["complete_tasks"])
        self.assertEqual(len(order("extra-00")), 9)
        self.assertEqual(len(order("transfer")), 67)

    def test_missing_or_replaced_state(self):
        for bad in ["extra-50", "extra-0", "extra-01x", "mixed-19", "extra--1"]:
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                order(bad)
        rows = entries("extra-06")
        for broken in [rows[1:], rows[::-1], rows[:-1] + rows[:1]]:
            with self.assertRaises(AssertionError):
                combine({"extra-06": broken})

    def test_controller_and_environment_preserved(self):
        a = dict(sources={"control": "old"}, profile="27b")
        b = dict(
            sources=a["sources"]
            | {"scripts/rua_extension.py": "a", "scripts/rua_mix_runner.py": "b"},
            profile="27b",
        )
        self.assertEqual(version(a, False), version(b, True))
        b["sources"]["control"] = "another"
        self.assertNotEqual(version(a, False), version(b, True))
        self.assertNotEqual(version(a, False), version(b | {"profile": "4b"}, True))
        with self.assertRaises(KeyError):
            version(a, True)
