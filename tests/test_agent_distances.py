"""Checks that the extra measurement is symmetric and changes only visible text."""

import copy
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "scripts/rua_stream", "scripts/rua_transfer", "src")
]
from rua_distances import distances, packet  # noqa: E402
from verify_rua_distances import groups  # noqa: E402


def scene():
    return dict(
        A=SimpleNamespace(xy=(0, 0)),
        B=SimpleNamespace(xy=(0.03, 0.04)),
        C=SimpleNamespace(xy=(-0.03, -0.04)),
    )


class Distances(unittest.TestCase):
    def test_symmetric_with_ties(self):
        refs = scene()
        expected = [
            "From A to B 50, C 50",
            "From B to A 50, C 100",
            "From C to A 50, B 100",
        ]
        self.assertEqual(distances(refs).splitlines()[1:], expected)
        for r in refs.values():
            x, y = r.xy
            r.xy = (0.12 - y, x - 0.37)
        self.assertEqual(distances(refs).splitlines()[1:], expected)

    def test_unknown_and_incomplete(self):
        items = scene()
        with self.assertRaises(ValueError):
            distances(dict(A=items["A"]))
        items["A"].xy = (0, 0, 0)
        with self.assertRaises(ValueError):
            distances(items)

    def test_prompt_has_only_an_extra_measurement(self):
        refs = scene()

        def build(frame, table, items, language, profile, mode):
            self.assertEqual(mode, "metric")
            return dict(
                messages=[
                    {"content": "system"},
                    {"content": [{"url": "fixed"}, {"text": "sizes\n" + language}]},
                ],
                max_tokens=6,
            ), dict(notes=["sizes"])

        with patch("resolve.packet", side_effect=build):
            a = packet(None, 0, refs, "move", "4b", "metric")
            b = packet(None, 0, refs, "move", "4b", "distances")
        note = distances(refs)
        self.assertEqual(b[1]["notes"], ["sizes", note])
        expected = copy.deepcopy(a[0])
        expected["messages"][1]["content"][1]["text"] = "sizes\n" + note + "\nmove"
        self.assertEqual(b[0], expected)
        self.assertEqual(a[1]["notes"], ["sizes"])

    def test_plan_contains_each_holdout_twice(self):
        self.assertEqual(
            groups("4b"),
            [
                "4b-distances-dev",
                "4b-metric-more-05",
                "4b-metric-more-10",
                "4b-distances-more-05",
                "4b-distances-more-10",
            ],
        )
