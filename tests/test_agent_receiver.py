"""Bounded, real-time corrections must not loosen the initial preflight."""

import copy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_repair",
        "scripts/rua_viewpoint",
        "scripts/rua_compact",
        "scripts/rua_transfer",
        "scripts/rua_stream",
    )
]
import receiver  # noqa: E402
from verify_rua_receiver import should_ask, combined  # noqa: E402


def sample():
    return dict(
        status="Refusal",
        reason="Insufficient measured opening",
        choice=["A1", "B1"],
        instruction="move the peach into the pot",
        holds=[[110, 115]],
        actions=[dict(step=11, marks=[], dispatched=None)],
        initial=dict(
            objects=[
                dict(ref=k, span_mm=[130, w])
                for k, w in zip(
                    ["A1", "B1", "C1", "D1", "E1"], [50, 39, 65, 66, 80], strict=True
                )
            ]
        ),
    )


def packet():
    return dict(
        messages=[dict(content="system"), dict(content=[{}, dict(text="query")])]
    )


class ReceiverTests(unittest.TestCase):
    def test_eligibility(self):
        p = sample()
        self.assertTrue(receiver.eligible(p))
        self.assertEqual(should_ask(p), (True, ["D1", "E1"]))
        for k, v in [
            ("choice", ["A1", "D1", "B1"]),
            ("actions", []),
            ("choice", None),
            ("status", "MotionStop"),
            ("reason", "No supported vertical approach"),
            ("holds", []),
            ("actions", 2 * p["actions"]),
        ]:
            with self.subTest(k=k, v=v):
                self.assertFalse(receiver.eligible(p | {k: v}))
                self.assertFalse(should_ask(p | {k: v})[0])
        for k, v in [("dispatched", 1), ("marks", ["released"]), ("step", 19)]:
            q = copy.deepcopy(p)
            q["actions"][0][k] = v
            self.assertFalse(receiver.eligible(q))
            self.assertFalse(should_ask(q)[0])

    def test_grammar(self):
        p = sample()
        query = receiver.amend(packet(), p["initial"], p["choice"])
        self.assertEqual(query["grammar"], 'root ::= "X" | "A1>D1" | "A1>E1"\n')
        self.assertNotIn("A1>C1", query["grammar"])
        p["initial"]["objects"] = p["initial"]["objects"][:3]
        with self.assertRaises(ValueError):
            receiver.amend(packet(), p["initial"], p["choice"])
        self.assertIsNone(receiver.reconsider(p, [], None, None, None, None))

    def test_response_restrictions_independent_of_decoding(self):
        p = sample()
        p["requests"] = [
            dict(
                image_sha256=sha256(b"x").hexdigest(),
                request_sha256=receiver.digest(packet()),
            )
        ]
        obj = type(
            "View", (), dict(patches={r["ref"]: None for r in p["initial"]["objects"]})
        )

        def call(text):
            return receiver.reask(
                p,
                obj,
                None,
                "local",
                lambda data, _: dict(text=text, request_sha256=receiver.digest(data)),
            )

        with patch.object(receiver, "payload", side_effect=lambda *_: (b"x", packet())):
            self.assertEqual(call("A1>E1")[0], ("A1", "E1"))
            self.assertIsNone(call("X")[0])
            for text in ["A1>B1", "A1>C1", "C1>D1", "A1,B1>E1", "A1>D1.", "A1>D1\n"]:
                with self.subTest(text=text), self.assertRaises(ValueError):
                    call(text)
            p["requests"][0]["image_sha256"] = "0" * 64
            with self.assertRaises(ValueError):
                call("A1>D1")

    def test_original_and_new_time(self):
        first = sample() | dict(
            begin=1,
            submitted=2,
            end=200,
            requests=[dict(image_sha256="a", request_sha256="0")],
        )
        change = dict(
            instruction=first["instruction"],
            initial=first["initial"],
            begin=203,
            submitted=210,
            answer=60_000_500,
            holds=[[50_000_230, 50_000_232]],
            requests=[
                dict(
                    image_sha256="a",
                    request_sha256="1",
                    sent=220,
                    first=312,
                    end=60_000_001,
                )
            ],
        )
        record = dict(first=first, restored=None, edit=change)
        original = json.dumps(record)
        merged = combined(record)
        self.assertEqual(merged["holds"], first["holds"] + change["holds"])
        self.assertEqual(json.dumps(record), original)
        change["submitted"] = 199
        with self.assertRaises(AssertionError):
            combined(record)
