"""The mixed chooser never receives suite keys, object poses or the expected tool."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_unified",
        "scripts/rua_transfer",
        "scripts/rua_stream",
    )
]

import controller  # noqa: E402
from select_tool import packet, permitted  # noqa: E402
from verify_rua_unified import order, score, SMALL  # noqa: E402


class TestUnified(unittest.TestCase):
    def setUp(self):
        self.raw = np.zeros((50, 80, 3), dtype=np.uint8)
        self.frame = SimpleNamespace(
            rgb=self.raw, step=10, index="forbidden", depth="unused", identity="test"
        )
        self.words = "put the small vessel onto the plate"

    def test_pixels_and_language_only(self):
        expected, photo = packet(self.frame, self.words, "27b")
        other = SimpleNamespace(
            rgb=self.raw, step=36, index="other", language="do not use"
        )
        self.assertEqual((expected, photo), packet(other, self.words, "27b"))
        self.assertNotIn("forbidden", repr(expected))
        self.assertEqual(expected["grammar"], "root ::= [BRAX]\n")
        self.raw[0, 0, 0] = 1
        self.assertNotEqual(photo, packet(other, self.words, "27b")[1])
        self.assertIn(self.words, expected["messages"][1]["content"][1]["text"])

    def test_one_retry_only_before_motion(self):
        calls = []

        def refuse(tool, *args):
            calls.append(tool)
            return dict(
                status="Refusal", reason="no contour", requests=[dict(text="AC")]
            )

        answers = iter(["R", "A"])
        with (
            patch.object(
                controller,
                "complete",
                side_effect=lambda *_args: dict(text=next(answers)),
            ),
            patch.object(controller, "invoke", refuse),
        ):
            result = controller.play(
                self.words, "4b", None, lambda _: self.frame, lambda *_: None
            )
        self.assertEqual(calls, ["R", "A"])
        a, b = result["turns"]
        self.assertIsNone(a["feedback"])
        self.assertEqual(b["feedback"], dict(tool="R", reason="no contour"))
        body, _ = packet(self.frame, self.words, "4b", b["feedback"])
        self.assertEqual(body["grammar"], "root ::= [BAX]\n")
        for invalid in ("R", "AA", None, "", {}, 1, "A\n"):
            with self.subTest(invalid=invalid):
                self.assertFalse(permitted(invalid, b["feedback"]))

    def test_never_retry_motion_or_veto(self):
        for status, text, phase in (
            ("Refusal", "X", None),
            ("abstained", "X", None),
            ("MotionStop", "AB", "approach"),
            ("Refusal", "AB", "carry"),
        ):

            def invoke(tool, words, profile, state, photo, act):
                if phase:
                    act([0.1] + [0.0] * 6, phase)
                return dict(status=status, reason="blocked", requests=[dict(text=text)])

            with (
                self.subTest(status=status, text=text, phase=phase),
                patch.object(controller, "complete", return_value=dict(text="R")),
                patch.object(controller, "invoke", invoke),
            ):
                record = controller.play(
                    self.words, "27b", None, lambda _: self.frame, lambda *_: None
                )
                self.assertEqual(len(record["turns"]), 1)
                self.assertEqual(record["turns"][0]["moved"], bool(phase))

    def test_cancel_cannot_call_tool(self):
        with (
            patch.object(controller, "complete", return_value=dict(text="X")),
            patch.object(controller, "invoke", side_effect=AssertionError),
        ):
            record = controller.play(
                "cancel", "27b", None, lambda _: self.frame, lambda *_: None
            )
        self.assertEqual(record["turns"][0]["outcome"]["status"], "abstained")

    def test_full_grid_and_disjoint_transfer(self):
        grid = [c for i in range(0, 50, 5) for c in order(f"mixed-{i:02}")]
        self.assertEqual(len(grid), 2000)
        self.assertEqual(
            set(grid), {(s, i, k) for s in SMALL for i in range(10) for k in range(50)}
        )
        self.assertEqual(len(set(order("dev")) & set(grid)), 8)
        self.assertEqual(len(set(order("transfer"))), 67)
        self.assertFalse(set(order("transfer")) & (set(order("dev")) | set(grid)))

    def test_native_or_local_only_cannot_certify(self):
        t = dict(suite=SMALL[0], index=2, state=0, language=self.words)
        q = dict(
            text="X",
            sent=11,
            first=14,
            end=20,
            output_tokens=1,
            input_tokens=101,
            request_sha256="a" * 64,
        )
        a = dict(
            step=10,
            feedback=None,
            begin=10,
            end=21,
            finished=23,
            tool="X",
            request=q,
            holds=[],
            picture="a" * 64,
            steps=0,
            moved=False,
            dispatched=None,
            outcome=dict(
                status="abstained", reason="No suitable capability", requests=[]
            ),
        )
        p = dict(instruction=t["language"], begin=1, end=25, turns=[a])
        tr = dict(
            controls=[
                dict(phase="settle", action=[0] * 6 + [-1], proprio=[0] * 8, step=i + 1)
                for i in range(10)
            ],
            frames=[
                dict(
                    step=10, name="frame-00.npz", reason="survey", fingerprint="b" * 64
                )
            ],
        )
        j = dict(
            identity=t,
            native_trace=[
                dict(step=i, poses={"cup_pos": [0.0, 0.0, 0.0]}, native=True)
                for i in range(11)
            ],
        )
        row = score(t, [p, tr, j], ["cup"])
        self.assertTrue(row["native"])
        self.assertFalse(row["complete"])
        a["outcome"]["status"] = "verified"
        with self.assertRaises(AssertionError):
            score(t, [p, tr, j], ["cup"])
