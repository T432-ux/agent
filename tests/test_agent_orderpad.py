"""Pressing a control, not parsing the answer out of the request, selects direction."""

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
from rua_dojo.arm import Blocked  # noqa: E402
from rua_dojo.readout import swatch  # noqa: E402
from rua_dojo_follow.photometry import detect, highlights  # noqa: E402
from rua_orderpad.buttons import packet, decode  # noqa: E402
from rua_orderpad.evaluate import ask, order, exercises, PAIRS, STYLES, KINDS  # noqa: E402


class OrderPadTests(unittest.TestCase):
    def setUp(self):
        self.rgb = board()[0]
        self.items = detect(highlights(self.rgb))
        self.names = [swatch(f.hue) for f in self.items.values()]
        self.terms = " ".join(n.replace(" ", "-") for n in self.names)
        self.words = "Build from bottom to top in this order: " + ", ".join(self.names)
        self.cases = exercises(self.words, 0)

    def test_axis_is_not_inferred(self):
        for a in ("forward", "reverse"):
            words = self.cases[a][0]
            top = decode("top list", self.items, words, "list")
            bottom = decode("bottom list", self.items, words, "list")
            self.assertEqual(top.refs, tuple(self.items)[::-1])
            self.assertEqual(bottom.refs, tuple(self.items))
            self.assertEqual(
                top, decode("top " + self.terms, self.items, words, "both")
            )
        for style in STYLES[1:]:
            body, _ = packet(self.rgb, self.items, self.words, "4b", style)
            alt, _ = packet(self.rgb, self.items, self.cases["reverse"][0], "4b", style)
            self.assertEqual(body["grammar"], alt["grammar"])
            self.assertEqual(body["messages"][0], alt["messages"][0])

    def test_no_unavailable_press_or_duplicate(self):
        k = self.terms.split()[0]
        for cmd, mode, words in (
            ("top " + self.terms, "bottom", self.words),
            ("hold list", "list", self.words),
            ("bottom list", "both", self.words),
            ("top list", "list", self.cases["cancel"][0]),
            ("hold " + self.terms, "list", self.words),
            ("top " + k + " " + k, "both", self.words),
            ("bottom " + k, "bottom", self.words),
            ("top  " + self.terms, "both", self.words),
        ):
            with self.subTest(cmd=cmd), self.assertRaises(Blocked):
                decode(cmd, self.items, words, mode)

    def test_all_exposures_and_minimal_pairs(self):
        schedule = order(50)
        self.assertEqual(len(schedule), 50 * len(KINDS) * len(STYLES))
        self.assertEqual(len(schedule), len({tuple(p) for p in schedule}))
        for a, b in PAIRS:
            self.assertNotEqual(self.cases[a][0], self.cases[b][0])
            self.assertEqual(self.cases[a][1][1:][::-1], self.cases[b][1][1:])
        self.assertFalse(any(n in self.cases["missing"][0].split() for n in self.names))

    def test_original_image_every_time_and_replay(self):
        words, expected = self.cases["reverse"]
        frames = []
        for style in STYLES:

            def reply(body, profile):
                raw = json.dumps(
                    body, ensure_ascii=False, separators=(",", ":")
                ).encode()
                return dict(
                    text={
                        "menu": "T " + self.terms,
                        "bottom": "bottom " + self.terms,
                        "both": "top " + self.terms,
                        "list": "top list",
                    }[style],
                    sent=1,
                    first=2,
                    end=3,
                    request_sha256=sha256(raw).hexdigest(),
                    input_tokens=800,
                    output_tokens=6,
                )

            with patch("rua_stream.decide.complete", reply):
                record = ask(self.rgb, self.items, words, style, "4b")
            frames.append(record["photo"])
            self.assertEqual(
                record["accepted"], expected if style in ("both", "list") else ["X"]
            )
            self.assertEqual(
                record, ask(self.rgb, self.items, words, style, "4b", record["reply"])
            )
            invalid = deepcopy(record["reply"])
            invalid["request_sha256"] = "0" * 64
            with self.assertRaises(AssertionError):
                ask(self.rgb, self.items, words, style, "4b", invalid)
        self.assertEqual(len(set(frames)), 1)
