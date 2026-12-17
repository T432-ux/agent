"""Check uniqueness and the split between descriptive and new measurements."""

from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("src", "scripts")]
from verify_rua_coverage import cohort, compare  # noqa: E402


def grid(suite, indices, minimum):
    return [
        dict(suite=suite, index=i, state=k, complete=k >= minimum, language=f"Task {i}")
        for i in indices
        for k in range(50)
    ]


def summarize(rows):
    return dict(n=len(rows), ok=sum(t["complete"] for t in rows))


class TestCoverage(unittest.TestCase):
    def test_distinct_grids(self):
        for group, suite, ids, start, n in (
            ("objects", "libero_object", range(10), 13, 370),
            ("pairs", "libero_10", (0, 1, 7), 7, 129),
        ):
            rows = grid(suite, ids, start)
            scores = cohort(rows, group, summarize)
            self.assertEqual(scores["fresh"]["n"], n)
            self.assertEqual(scores["full"]["n"], 50 * len(ids))
            self.assertEqual(scores["full"]["ok"], n)
            self.assertEqual(scores["fresh"]["ok"], n)
            for bad in (
                rows[:-1],
                rows + [rows[0]],
                rows[:-1] + [rows[0]],
                rows[:-1] + [dict(rows[-1], state=50)],
            ):
                with (
                    self.subTest(group=group, bad_length=len(bad)),
                    self.assertRaises(ValueError),
                ):
                    cohort(bad, group, summarize)

    def test_compare_same_images_and_distinguish_model_aliases(self):
        objects = grid("libero_object", range(10), 13)
        pairs = grid("libero_10", (0, 1, 7), 7)
        data = dict(objects=objects, pairs=pairs)
        a = ({0: ("frame", "q")}, data)
        b = ({0: ("frame", "other")}, data)
        self.assertEqual(compare(a, b, False)["objects"]["fresh"], {"11": 370})
        with self.assertRaises(AssertionError):
            compare(a, b, True)
        with self.assertRaises(AssertionError):
            compare(a, ({0: ("other", "q")}, data), False)
