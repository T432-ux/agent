"""Disjoint comparisons, gains, regressions, false claims and conditional cost."""

from pathlib import Path
import sys
import unittest

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / k) for k in ("scripts", "tests")
]
from analyze_rua_feedback import pool  # noqa: E402
from test_agent_dojo_pairs import pair  # noqa: E402

PAIRS = [("a", "b"), ("c", "d")]


def records():
    data = {}
    for seed, (first, second) in enumerate(PAIRS, 1):
        for role, (tag, entry) in enumerate(zip((first, second), pair(), strict=True)):
            plan, attempts, _ = entry
            plan.update(
                seed=seed,
                task="stack_blocks_by_language",
                layouts=[f"{seed}-{i}" for i in range(3)],
            )
            for i, row in enumerate(attempts):
                row.update(
                    steps=i + 1,
                    elapsed_ms=(i + role + 1) * 1000,
                    events={"seek": role},
                    terminal="finished" if row["native"] or role else "stopped",
                    reason=None if row["native"] else "lost",
                    model_calls=i + 1,
                )
            data[tag] = entry
    return data


class ReplicationTests(unittest.TestCase):
    def test_gain_and_loss_never_cancel_in_counts(self):
        v = pool(records(), PAIRS, size=3)["pooled"]
        self.assertEqual(
            v["complete"]["counts"], dict(gained=2, lost=2, both=2, neither=0)
        )
        self.assertEqual(v["complete"]["ids"]["gained"], ["1-02", "2-02"])
        self.assertEqual(v["same_pixels"]["n"], 2)
        self.assertEqual(v["both_orders_matched"]["n"], 4)
        self.assertIsNone(v["both_visible"])
        self.assertEqual(v["all_costs"]["feedback"]["false_finish"], 2)
        self.assertEqual(v["both_passed_costs"]["original"]["median_s"], 1)
        self.assertEqual(v["both_passed_costs"]["feedback"]["median_s"], 2)

    def test_incomplete_or_duplicate_studies(self):
        for pairs in (PAIRS[:1], PAIRS[:1] * 2, [], PAIRS[::-1][:1]):
            with self.assertRaises(ValueError):
                pool(records(), pairs, size=3)
        with self.assertRaises(ValueError):
            pool(records(), PAIRS)

    def test_repeated_layout_or_changed_sources(self):
        for change in (
            {"layouts": ["1-00", "2-01", "2-03"]},
            {"sources": {"x": "y"}},
            {"control": "other"},
        ):
            data = records()
            if "layouts" in change:
                change["layouts"][0] = data["a"][0]["layouts"][0]
            for k in ("c", "d"):
                data[k][0].update(change)
            with self.assertRaises(ValueError):
                pool(data, PAIRS, size=3)


if __name__ == "__main__":
    unittest.main()
