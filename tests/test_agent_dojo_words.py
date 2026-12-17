"""Opposite language interventions must share images, never answers."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / "scripts"),
    str(ROOT / "src"),
    str(ROOT / "scripts/rua_transfer"),
    str(ROOT / "scripts/rua_stream"),
    str(Path(__file__).parent),
]
from test_agent_dojo import board  # noqa: E402
from rua_dojo.readout import swatch  # noqa: E402
from rua_dojo_follow.photometry import detect, highlights  # noqa: E402
from rua_dojo_words import FAMILIES, suite, decision, summarize  # noqa: E402


class WordTests(unittest.TestCase):
    def setUp(self):
        self.rgb = board()[0]
        self.items = detect(highlights(self.rgb))
        self.names = [swatch(v.hue) for v in self.items.values()]
        self.words = "Stack from bottom to top in this order: " + ", ".join(self.names)
        self.cases = suite(self.words, 2)

    def test_literal_order_is_not_enough(self):
        p = dict(rows=[{"tasks": self.cases}], order=[[0, k] for k in FAMILIES])
        logs = []
        for k in FAMILIES:
            guess = self.cases["forward" if k == "reverse" else k][1]
            logs.append(dict(index=0, kind=k, first=guess, accepted=guess, calls=[]))
        table = summarize(p, logs, [0])
        self.assertEqual(table["cases"]["forward"]["accepted"], 1)
        self.assertEqual(table["paired"]["accepted"], 0)
        self.assertEqual(table["all_four"], 0)
        self.assertEqual(self.cases["hold"][1], ["H", self.names[2]])

    def test_replay_uses_the_actual_request_and_review(self):
        answers = iter(
            ["T " + " ".join(n.replace(" ", "-") for n in self.names), "FLIP"]
        )
        events = iter([1, 4])

        def respond(body, deployment):
            n = next(events)
            payload = json.dumps(
                body, ensure_ascii=False, separators=(",", ":")
            ).encode()
            return dict(
                text=next(answers),
                sent=n,
                first=n + 1,
                end=n + 2,
                request_sha256=sha256(payload).hexdigest(),
                output_tokens=1,
            )

        msg, target = self.cases["reverse"]
        with patch("rua_stream.decide.complete", respond):
            out = decision(self.rgb, self.items, msg, "4b")
        self.assertNotEqual(out["first"], target)
        self.assertEqual(out["accepted"], target)
        self.assertEqual(len(out["calls"]), 2)
        replayed = decision(self.rgb, self.items, msg, "4b", out["calls"])
        self.assertEqual(replayed, out)
        other = deepcopy(out["calls"])
        other[1]["image_sha256"] = "0" * 64
        with self.assertRaises(AssertionError):
            decision(self.rgb, self.items, msg, "4b", other)

    def test_no_inferred_direction_or_repeated_name(self):
        for msg in ("stack blue green", "from bottom to top red red green"):
            with self.subTest(msg=msg), self.assertRaises(ValueError):
                suite(msg, 0)


if __name__ == "__main__":
    unittest.main()
