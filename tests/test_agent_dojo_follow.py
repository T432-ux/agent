"""Test the independent follow-up without importing the simulator or a service."""

from dataclasses import replace
import math
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "scripts/rua_transfer", "scripts/rua_stream", "src")
]

from rua_dojo.arm import Arm, Blocked, TABLE  # noqa: E402
from rua_dojo.vision import Patch  # noqa: E402
from rua_dojo_follow.photometry import highlights  # noqa: E402
from rua_dojo_follow.relay import choose, patches  # noqa: E402
from rua_dojo_follow.controls import mentioned, decode, packet  # noqa: E402
from rua_dojo_follow.agent import Controller, unreliable  # noqa: E402
from rua_dojo.protocol import files  # noqa: E402


def surface(x, y, hue, yaw=0.0):
    return Patch(
        (x, y), 0.035, 0.035, yaw, hue, (200, 170, 23, 28), 0.21, 430, (40, 60, 170)
    )


def buttons():
    return {
        "A": surface(-0.25, 0.07, 0),
        "B": surface(0.12, 0.08, 120),
        "C": surface(0.22, -0.09, 30),
    }


class Review(unittest.TestCase):
    def test_both_directions_and_explicit_permutation(self):
        label = buttons()
        text = "stack blue, yellow and red"
        self.assertEqual(mentioned(label, text), ("B", "C", "A"))
        for key, expected in [
            ("KEEP", "BCA"),
            ("FLIP", "ACB"),
            ("T red blue yellow", "ABC"),
        ]:
            with self.subTest(key=key):
                self.assertEqual(decode(key, label, text).refs, tuple(expected))

    def test_requires_unique_unambiguous_membership(self):
        label = buttons()
        for phrase in (
            "red red blue yellow",
            "red, yellow or blue",
            "avoid blue, yellow and red",
            "blue yellow",
            "red magenta yellow blue",
            "only red, blue and yellow",
        ):
            with self.subTest(words=phrase), self.assertRaises(Blocked):
                decode("KEEP", label, phrase)
        label["D"] = surface(0.1, 0.15, 118)
        self.assertFalse(mentioned(label, "blue red yellow"))

    def test_order_still_chosen_by_model(self):
        first = Mock(return_value={"text": "T yellow blue red"})
        second = Mock(return_value={"text": "FLIP"})
        controller = Controller("4b", None, decide=first, reconsider=second)
        controller.instruction = "Stack from top to bottom blue, yellow, red"
        self.assertEqual(controller.program(None, buttons()).refs, tuple("ACB"))
        self.assertEqual(
            [x["event"] for x in controller.notes], ["decision", "conflict", "review"]
        )
        controller.instruction = "Stack from bottom to top blue, yellow, red"
        with self.assertRaises(Blocked):
            controller.program(None, buttons())
        self.assertEqual(second.call_count, 2)
        first.return_value = {"text": "X"}
        with self.assertRaises(Blocked):
            controller.program(None, buttons())
        self.assertEqual(second.call_count, 2)

    def test_same_picture_and_budget_on_retry(self):
        rgb = np.zeros((480, 640, 3), np.uint8)
        args = (rgb, buttons(), "stack from bottom to top, blue, yellow and red", "27b")
        primary, one = packet(*args)
        retry, two = packet(*args, style="review")
        self.assertEqual(one, two)
        for k in ("temperature", "seed", "max_tokens", "model"):
            self.assertEqual(primary[k], retry[k])
        self.assertNotIn("KEEP", primary["grammar"])
        self.assertIn("KEEP", retry["grammar"])
        self.assertIn("FLIP", retry["grammar"])
        self.assertIn('"X"', retry["grammar"])

    def test_source_isolation(self):
        old = files()
        current = files("AgentFeedback")
        self.assertLess(old.items(), current.items())
        self.assertIn("scripts/rua_dojo_follow/agent.py", current)
        self.assertFalse(any("rua_dojo_follow" in k for k in old))
        with self.assertRaises(ValueError):
            files("missing")


class Feedback(unittest.TestCase):
    def test_enhance_bright_patch_but_keep_original_rgb(self):
        rgb = np.array(
            [[[180, 245, 244], [206, 205, 212], [70, 50, 70], [0, 254, 0]]], np.uint8
        )
        source = rgb.copy()
        other = highlights(rgb)
        np.testing.assert_array_equal(source, rgb)
        np.testing.assert_array_equal(source[:, 1:], other[:, 1:])
        self.assertLess(other[0, 0, 0], source[0, 0, 0])
        np.testing.assert_array_equal(other.max(axis=2), source.max(axis=2))

    def test_occlusion_at_lift(self):
        patch = buttons()["A"]
        self.assertFalse(unreliable(patch, replace(patch, xy=(-0.249, 0.071))))
        for new in [
            replace(patch, width=0.017),
            replace(patch, height=0.013),
            replace(patch, xy=(-0.247, 0.049)),
            replace(patch, residual=2.0),
        ]:
            self.assertTrue(unreliable(patch, new))

    def test_relay_avoids_occupied_region(self):
        arms = [
            Arm(k, np.array([x, -0.45, TABLE]), math.pi / 2, np.zeros(6))
            for k, x in (("left", -0.3), ("right", 0.3))
        ]
        origin = surface(0.277, 0.001, 90, 0.63)
        end = surface(-0.243, -0.118, 30, -0.2)
        occupied = [surface(0.058, -0.133, 60, 0.35)]
        choices = patches(arms, origin, end, occupied)
        self.assertTrue(choices)
        for item in choices:
            self.assertGreater(math.dist(occupied[0].xy, item.xy), 0.12)
        first, via = choose(arms, origin, end, TABLE + end.height, occupied)
        self.assertIsNotNone(via)
        self.assertNotEqual(first.arm.side, via.proposed.arm.side)
        self.assertLessEqual(via.proposed.place.tilt, 0.32)
        with self.assertRaises(Blocked):
            choose(
                arms, replace(origin, height=0.013), end, TABLE + end.height, occupied
            )

    def test_refit_recovers_a_face_cut_by_detection_boundary(self):
        import cv2
        from rua_dojo.vision import edges
        from rua_dojo_follow.photometry import detect, refit

        rgb = np.full((480, 640, 3), 112, np.uint8)
        pos = (-0.171, -0.246)
        vertices = edges([*pos, 0.035, 0.035, -0.07], TABLE)
        hull = cv2.convexHull(np.rint(vertices).astype(np.int32))
        cv2.fillConvexPoly(rgb, hull, (235, 30, 30))
        found = detect(rgb)
        self.assertEqual(list(found), ["A"])
        self.assertLess(math.dist(found["A"].xy, pos), 0.003)
        self.assertAlmostEqual(found["A"].height, 0.035, delta=0.004)
        # A flat view with no usable evidence must not manufacture a new fit.
        incomplete = replace(found["A"], height=0.014, residual=2.0)
        self.assertEqual(refit(np.zeros_like(rgb), incomplete, TABLE), incomplete)
