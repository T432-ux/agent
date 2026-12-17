"""Independent size vetoes cannot override the original stop conditions."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "tests", "src")]
from test_agent_identity import surface  # noqa: E402
from rua_dojo.arm import Blocked  # noqa: E402
from rua_vantage.controller import Controller as Parent  # noqa: E402
from rua_size.controller import Controller  # noqa: E402
from rua_size.check import screen  # noqa: E402
from probe_rua_size import classify, variation  # noqa: E402


class RigidSupportTests(unittest.TestCase):
    def test_same_sign_and_absolute_threshold(self):
        a = surface().dump()
        for sign in (-1, 1):
            for mm in (2, 3, 4):
                p = 0.035 + mm * 0.001 * sign
                vote = classify(a, dict(a, width=p, height=p))
                self.assertIsNone(vote["shape"])
                self.assertEqual(vote["joint"] is not None, mm > 2)
        crossed = classify(a, dict(a, width=0.039, height=0.031))
        self.assertIsNotNone(crossed["width"])
        self.assertIsNone(crossed["joint"])

    def test_same_object_may_move_and_replacement_may_be_invisible(self):
        p = surface().dump()
        shifted = surface(0.143).dump()
        self.assertIsNone(screen(p, shifted)["reason"])
        self.assertIsNone(screen(p, p)["reason"])
        self.assertTrue(all(classify(p, None).values()))
        for new in (
            dict(p, hue=38),
            dict(p, width=0.047),
            dict(p, residual=3),
            dict(p, height=float("nan")),
            surface(0.156).dump(),
        ):
            vote = classify(p, new)
            self.assertTrue(vote["shape"])
            self.assertEqual(vote["joint"], vote["shape"])

    def test_history_cannot_move_the_position_reference(self):
        local = surface().dump()
        older = replace(surface(0.338), residual=0.05).dump()
        proof = screen(local, surface(0.121).dump(), (older,))
        self.assertIsNone(proof["reason"])
        self.assertEqual(proof["prior"]["reference"], 1)
        self.assertIsNotNone(screen(local, older, (older,))["reason"])

    def test_pose_and_size_interventions_share_the_same_measurement_units(self):
        shape = dict(xy=[0.12, -0.08], width=0.035, yaw=0.21)
        _, variants = variation(dict(support=shape), 87, 3)
        self.assertEqual(variants["shifted"], variants["moved"] | variants["four"])
        self.assertEqual(variants["turn"]["xy"], variants["moved"]["xy"])
        self.assertNotIn("width", variants["turn"])
        self.assertIsNone(variants["missing"])
        self.assertEqual(variants["still"], {})
        for k, mm in (("two", 2), ("three", 3), ("four", 4), ("six", 6)):
            self.assertAlmostEqual(abs(variants[k]["width"] - 0.035) * 1000, mm)
            self.assertEqual(variants[k]["width"], variants[k]["height"])

    def test_actual_controller_runs_shape_before_scale(self):
        instance = object.__new__(Controller)
        instance.last_placement = ()
        calls = []
        instance.mark = lambda event, **kwargs: calls.append(event)

        def observation(*args):
            yield "updated camera"
            return "new", replace(surface(), width=0.039, height=0.039)

        with patch.object(Parent, "inspect", observation):
            seq = instance.inspect(None, None, surface(), None, 0.4)
            self.assertEqual(next(seq), "updated camera")
            with self.assertRaisesRegex(Blocked, "Coherent"):
                next(seq)
        self.assertEqual(calls, ["same_support", "dimension_check"])
