"""Check bounded second contact, view currency and non-motor evidence."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")] + [
    str(ROOT / "scripts" / ("rua_" + name))
    for name in ("affordance", "rim", "compact", "stream", "transfer")
]

import rua_early as early  # noqa:E402
import rua_reseat as late  # noqa:E402
from catalog import Feature  # noqa:E402
from servo import Refusal  # noqa:E402


class TestReleaseFeedback(unittest.TestCase):
    def setUp(self):
        self.p = Feature("tab", (0.09, -0.1), 0.06, 0.0, 0.075, 0.024, 0.4)
        self.hand = np.array([0.1, 0.2, 0.3, 1.0, 0.0, 0.0, 0.0, 0.08])
        self.start = SimpleNamespace(
            step=26, rgb=np.zeros((24, 24, 3)), points=lambda: None
        )
        self.end = SimpleNamespace(step=133, rgb=self.start.rgb)

    def test_change_never_proves_off(self):
        for k in [0, 1, 12, 20, 998]:
            self.assertFalse(early.positive("F", k, 0, 1000))
        self.assertFalse(early.positive("T", 7, 8, 1000))
        self.assertTrue(early.positive("T", 7, 9, 1000))
        for args in (("F", -1, 0, 2), ("T", 3, 0, 1), ("X", 0, 1, 100)):
            with self.assertRaises(ValueError):
                early.positive(*args)

    def test_predicted_pose_has_a_bound(self):
        axis = dict(center=[0.1, -0.1])
        a = early.prediction(self.p, axis, 1)
        b = early.prediction(a, axis, -1)
        self.assertAlmostEqual(np.linalg.norm(np.asarray(a.xy) - axis["center"]), 0.01)
        np.testing.assert_allclose(b.xy, self.p.xy, atol=1e-8)
        self.assertAlmostEqual(b.yaw, self.p.yaw)
        with self.assertRaises(Refusal):
            early.prediction(self.p, None, 1)
        with self.assertRaises(ValueError):
            early.plan_action(
                "predicted", "F", self.p, self.start, self.end, lambda: self.hand
            )

    def test_stale_frame_and_closed_gripper(self):
        with self.assertRaises(Refusal):
            early.plan_action(
                "early", "F", self.p, self.end, self.start, lambda: self.hand
            )
        self.hand[7] = 0.001
        with self.assertRaises(Refusal):
            early.plan_action(
                "early", "F", self.p, self.start, self.end, lambda: self.hand
            )
        history = []
        r = late.second(
            "medium",
            "F",
            self.p,
            self.end,
            lambda: self.hand,
            lambda *args: history.append(args),
        )
        self.assertFalse(history)
        self.assertEqual(r["status"], "Refusal")

    def test_positive_cue_defers_without_motion(self):
        history = []
        current = early.Scene(0.0, self.end.step, dict(A=self.p))
        with (
            patch.object(early, "observe", return_value=current),
            patch.object(early, "indicator", side_effect=[0, 20]),
        ):
            r = early.respond(
                "early",
                "T",
                self.p,
                self.start,
                self.end,
                None,
                lambda: self.hand,
                lambda *args: history.append(args),
            )
        self.assertFalse(history)
        self.assertEqual(r["status"], "deferred")
        self.assertFalse(r["decision"]["repeat"])

    def test_wait_only_branch(self):
        cs = []

        def step(u, phase):
            cs.append((u, phase))
            return self.hand

        r = late.second("wait", "F", self.p, None, lambda: self.hand, step)
        self.assertEqual(r["status"], "returned")
        self.assertEqual(
            cs, [(late.WAIT, "wait")] * 160 + [(late.WAIT, "settle_after")] * 20
        )
        with self.assertRaises(ValueError):
            late.second("medium", "G", self.p, None, lambda: self.hand, step)
