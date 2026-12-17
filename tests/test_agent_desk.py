"""Joint selection can issue one program, never a stale or repeated motion."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
from rua_desk import point  # noqa:E402
from catalog import Feature, Scene  # noqa:E402
from verify_rua_unified import check_desk  # noqa:E402


def packet(frame, scene, words, profile, mode, *, rejected):
    return dict(scene=scene, words=words, rejected=rejected), dict(
        image_sha256="a" * 64, notes=["measured"]
    )


class Desk(unittest.TestCase):
    def setUp(self):
        self.scene = Scene(
            0.80,
            10,
            dict(
                A=Feature(
                    "pull", (0.03, 0.02), 0.91, 0.91, 0.04, 0.03, 0, normal=(1.0, 0.0)
                )
            ),
        )
        self.frame = SimpleNamespace(step=10)
        self.calls = []
        self.applied = []
        self.inputs = []

    def choose(self, answers, run, measure=None):
        def sample(body, profile):
            self.inputs.append(body)
            return dict(text=answers[len(self.inputs) - 1])

        with (
            patch.object(
                point,
                "observe",
                side_effect=measure if measure else lambda *args: self.scene,
            ),
            patch.object(point, "packet", packet),
            patch.object(point, "execute", side_effect=run),
            patch.object(point, "complete", sample),
        ):
            return point.play(
                "open a drawer",
                "27b",
                lambda: [],
                lambda name: self.frame,
                lambda u, phase: self.applied.append(phase),
            )["turns"]

    def test_direct_program_counted_once(self):
        def run(ops, initial, state, photo, act, rec):
            self.calls.append(ops)
            act([0.1] * 7, "pull")

        (a,) = self.choose(["open A"], run)
        check_desk(a)
        self.assertEqual(len(self.inputs), 1)
        self.assertEqual(self.calls, [["OA"]])
        self.assertEqual(a["outcome"]["requests"], [])
        self.assertTrue(a["moved"])
        a["code"] = "CA"
        with self.assertRaises(AssertionError):
            check_desk(a)

    def test_no_repeat_after_preflight_failure(self):
        def run(ops, *args):
            self.calls.append(ops)
            raise point.Refusal("could not match")

        first, second = self.choose(["open A", "open A"], run)
        for turn in (first, second):
            check_desk(turn)
        self.assertEqual(self.calls, [["OA"]])
        self.assertFalse(self.applied)
        self.assertEqual(
            second["feedback"], dict(tool="open A", reason="could not match")
        )
        self.assertEqual(second["outcome"]["reason"], "Repeated rejected proposal")

    def test_one_revision_and_no_motion_after_veto(self):
        def run(ops, *args):
            self.calls.append(ops)
            raise point.Refusal("not reachable")

        first, second = self.choose(["open A", "close A"], run)
        self.assertEqual(self.calls, [["OA"], ["CA"]])
        self.assertFalse(first["moved"] or second["moved"])
        self.assertEqual(len(self.inputs), 2)

    def test_never_offer_a_revision_after_motion(self):
        def run(ops, initial, state, photo, act, rec):
            act([0.1] * 7, "pull")
            raise point.Refusal("released early")

        (a,) = self.choose(["open A"], run)
        self.assertTrue(a["moved"])
        self.assertEqual(len(self.inputs), 1)

    def test_missing_measurements_no_invented_tags(self):
        def measure(*a):
            raise point.Refusal("occlusion")

        (a,) = self.choose(["X"], AssertionError, measure)
        check_desk(a)
        self.assertFalse(a["moved"])
        self.assertEqual(a["measured"]["items"], {})
        self.assertEqual(a["failure"], "occlusion")
        self.assertEqual(a["outcome"]["status"], "abstained")

    def test_picker_refusal_removes_that_picker(self):
        with patch.object(
            point,
            "invoke",
            return_value=dict(status="Refusal", reason="not a vessel", requests=[]),
        ):
            with self.assertRaisesRegex(ValueError, "picker"):
                self.choose(["rim", "rim"], AssertionError)

    def test_unknown_failure_is_not_an_abstention(self):
        with self.assertRaisesRegex(ValueError, "implementation fault"):
            self.choose(["X"], AssertionError, ValueError("implementation fault"))

    def test_refusal_from_picker_before_motion(self):
        with patch.object(
            point, "invoke", side_effect=point.Refusal("invalid surface")
        ):
            a, b = self.choose(["bin", "X"], AssertionError)
        self.assertEqual(a["outcome"]["status"], "Refusal")
        self.assertEqual(b["feedback"], dict(tool="bin", reason="invalid surface"))
        self.assertFalse(a["moved"] or b["moved"])
