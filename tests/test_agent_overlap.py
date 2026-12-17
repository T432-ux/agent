"""Concurrent checks can decline a picker before motion, never create a new action."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")] + [
    str(ROOT / "scripts" / ("rua_" + p))
    for p in (
        "unified",
        "affordance",
        "rim",
        "viewpoint",
        "compact",
        "stream",
        "transfer",
    )
]
from rua_overlap.agent import reason, CONFLICT, STALE  # noqa:E402
from verify_rua_overlap import timing, contract, reader, LEAD, MAX_AGE  # noqa:E402


def sample():
    body = contract.packet("on the shelf", reader.ALIAS)
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    scope = dict(
        text="S",
        input_tokens=100,
        output_tokens=1,
        request_sha256=sha256(raw).hexdigest(),
        sent=LEAD + 4,
        first=LEAD + 110,
        end=LEAD + 150,
    )
    turn = dict(
        tool="R",
        begin=LEAD + 1,
        end=LEAD + 201,
        moved=False,
        steps=0,
        dispatched=None,
        outcome=dict(status="Refusal", reason=CONFLICT, requests=[]),
        request=dict(sent=LEAD + 56, end=LEAD + 175),
    )
    meta = dict(
        scope=scope,
        stamp=1,
        ready=LEAD + 55,
        verified_at=LEAD + 188,
        accepted=LEAD + 190,
        expired=False,
    )
    return dict(begin=0, preview=meta, instruction="on the shelf", turns=[turn])


class BeforeMotion(unittest.TestCase):
    def test_only_picker_needs_matching_receiver(self):
        for k in contract.LETTERS:
            q = dict(text=k)
            self.assertIsNone(reason("X", q, True))
            self.assertIsNone(reason("A", q, False))
            self.assertEqual(reason("A", q, True), STALE)
            for tool in ("B", "R"):
                self.assertEqual(
                    reason(tool, q, False), None if tool == k else CONFLICT
                )
                self.assertEqual(reason(tool, None, True), STALE)
                self.assertIsNone(reason(tool, None, False))

    def test_no_movement_on_veto(self):
        item = sample()
        self.assertTrue(timing(item, "checked")["vetoed"])
        for invalid in (
            dict(moved=True),
            dict(steps=1),
            dict(dispatched=2),
            dict(outcome={"status": "verified"}),
        ):
            modified = deepcopy(item)
            modified["turns"][0].update(invalid)
            with self.assertRaises(AssertionError):
                timing(modified, "checked")

    def test_overlap_and_second_attempt_veto(self):
        item = sample()
        first = item["turns"][0]
        first["request"].update(sent=LEAD + 56_000_000, end=LEAD + 175_000_000)
        first["end"] = LEAD + 201_000_000
        item["preview"]["scope"].update(
            first=LEAD + 110_000_000, end=LEAD + 150_000_000
        )
        item["preview"].update(
            verified_at=LEAD + 188_000_000, accepted=LEAD + 190_000_000
        )
        item["turns"].append(deepcopy(first) | dict(tool="B"))
        result = timing(item, "checked")
        self.assertEqual(result["conflicts"], [0, 1])
        self.assertEqual(result["overlap_ms"], 94.0)
        self.assertIsNone(result["first_motion_ms"])
        item["turns"][1]["dispatched"] = LEAD + 380_000_000
        with self.assertRaises(AssertionError):
            timing(item, "checked")

    def test_bad_scope_cannot_be_silently_used(self):
        for invalid in (
            dict(text="?"),
            dict(request_sha256="0" * 64),
            dict(sent=0),
            dict(end=LEAD + 199),
        ):
            item = sample()
            item["preview"]["scope"].update(invalid)
            with self.assertRaises(AssertionError):
                timing(item, "checked")
        with self.assertRaises(AssertionError):
            timing(sample(), "ahead")
        with self.assertRaises(AssertionError):
            timing(sample() | dict(instruction="on the plate"), "checked")

    def test_age_check_runs_after_both_replies(self):
        bad = sample()
        bad["preview"].update(verified_at=MAX_AGE + 10, accepted=MAX_AGE + 21)
        bad["turns"][0]["end"] = MAX_AGE + 22
        with self.assertRaises(AssertionError):
            timing(bad, "checked")
        bad["preview"]["expired"] = True
        bad["turns"][0]["outcome"]["reason"] = STALE
        self.assertTrue(timing(bad, "checked")["expired"])
