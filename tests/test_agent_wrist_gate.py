"""Route solely on measured camera disagreement, and check the timing separation."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_wrist_gate import controls, decide, reduce, suspect  # noqa: E402


def reading(a, b, n=4, quality=1.0):
    return reduce([dict(left=a, right=b, confidence=[quality, quality])] * n)


class FingerCheck(unittest.TestCase):
    frames = list(range(9))

    def test_consensus_uses_only_uniform_subsample(self):
        detector = Mock(return_value=reading(7, -6))
        ask = Mock()
        result = decide(self.frames, detector, ask)
        detector.assert_called_once_with([0, 2, 4, 6, 8])
        ask.assert_not_called()
        self.assertEqual((result["route"], result["result"]), ("five", "C"))

    def test_boundary_and_absent_motion_measurements(self):
        self.assertFalse(suspect(reading(16, 16)))
        for r in [reading(17, 16), reading(-110, 110), reading(0, 0, quality=0.1)]:
            self.assertTrue(suspect(r))
        with self.assertRaises(ValueError):
            decide(self.frames[:-1], Mock(), Mock())

    def test_dense_agreement_can_confirm_without_model(self):
        detector = Mock(side_effect=[reading(81, -21), reading(5, -5, n=8)])
        ask = Mock()
        result = decide(self.frames, detector, ask)
        ask.assert_not_called()
        self.assertEqual(result["route"], "dense_check")

    def test_defer_only_original_five_images_on_disagreement(self):
        detector = Mock(side_effect=[reading(81, -21), reading(-5, 5, n=8)])
        ask = Mock(return_value={"text": "S"})
        result = decide(self.frames, detector, ask)
        self.assertEqual((result["route"], result["result"]), ("model", "S"))
        ask.assert_called_once_with([0, 2, 4, 6, 8])

    def test_shadow_control_cannot_enter_the_fast_path(self):
        five = reading(8, -8)
        q = dict(
            text="O",
            features=five,
            input_tokens=10,
            output_tokens=1,
            images=["a" * 64] * 5,
            request_sha256="b" * 64,
            started=6,
            sent=7,
            first=8,
            end=9,
        )
        row = dict(
            start=1,
            end=4,
            five=five,
            nine=reading(5, -5, n=8),
            request=q,
            hashes=["c" * 64] * 9,
            route="five",
            result="C",
        )
        self.assertEqual(controls(row)["cascade"], "C")
        with self.assertRaises(AssertionError):
            controls(dict(row, result="O"))
        with self.assertRaises(AssertionError):
            controls(dict(row, end=7))
