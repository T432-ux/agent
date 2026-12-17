"""Preserve the original transcript and user intent across display conditions."""

from dataclasses import dataclass
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_listen.domain import colour, panel, VOCABULARY  # noqa: E402
from verify_rua_listen import requests  # noqa: E402


@dataclass(frozen=True)
class Query:
    instruction: tuple
    feedback: str
    current: object


class TestListening(unittest.TestCase):
    def test_hue_wrap_and_missing(self):
        self.assertEqual(colour(179), colour(0))
        for value in [-1, 180, float("nan")]:
            with self.assertRaises(ValueError):
                colour(value)
        self.assertNotEqual(colour(80), colour(90))

    def test_update_only_visible_options(self):
        q = Query(
            ("something else", "选择第二个"),
            "A previous attempt returned",
            SimpleNamespace(
                regions={
                    "V": SimpleNamespace(kind="piece", hue=2.0),
                    "L": SimpleNamespace(kind="tray", hue=26.0),
                }
            ),
        )
        result = panel(q)
        self.assertEqual(result.instruction, q.instruction)
        self.assertTrue(result.feedback.startswith(q.feedback))
        self.assertIn("V = red 红色", result.feedback)
        self.assertIn("L = yellow 黄色", result.feedback)
        self.assertNotIn("green", result.feedback)
        self.assertIs(result.current, q.current)
        self.assertNotIn("red", q.feedback)
        changed = panel(Query(("different",), q.feedback, q.current))
        self.assertEqual(result.feedback, changed.feedback)

    def test_single_words_only(self):
        self.assertEqual(len(set(VOCABULARY)), len(VOCABULARY))
        self.assertTrue(all(len(term) <= 3 for term in VOCABULARY))
        self.assertTrue({"停止", "取消"} <= set(VOCABULARY))
        self.assertIn("棕色", VOCABULARY)

    def test_audio_deduplication(self):
        c = [dict(clips=["a", "b"]), dict(clips=["a", "c"])]
        rows = [
            dict(transcripts=["蓝", "停"], exact=[True, True]),
            dict(transcripts=["蓝"], exact=[True]),
        ]
        self.assertEqual(
            requests(c, rows), dict(first=2, follow=1, unique=2, unique_exact=2)
        )
        rows[1]["transcripts"][0] = "青"
        with self.assertRaises(AssertionError):
            requests(c, rows)
