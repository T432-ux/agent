"""Image-only pose tests, negative grasps and independent scoring of matched centres."""

from dataclasses import replace
from importlib.util import find_spec
import math
from pathlib import Path
import sys
import unittest

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("scripts", "tests", "src")]
from test_agent_dojo import encode  # noqa: E402
from rua_dojo import vision as v  # noqa: E402
from rua_dojo.arm import Arm, TABLE, Blocked, wrap  # noqa: E402
from rua_dojo.intent import Program  # noqa: E402
from rua_dojo.trajectory import Goal  # noqa: E402
from rua_parallax.grip import polygon  # noqa: E402
from rua_parallax.optics import wrist  # noqa: E402
from rua_surface.menu import checked, packet  # noqa: E402
from rua_surface.motion import check  # noqa: E402
from rua_surface.outline import detect  # noqa: E402
from rua_surface.tracking import fresh  # noqa: E402
from verify_rua_outlines import match  # noqa: E402
from verify_rua_carry import confirm  # noqa: E402


POSES = [
    (-0.23, -0.12, 0.036, 0.3, (237, 238, 233)),
    (0.02, -0.023, 0.032, -0.21, (32, 27, 26)),
    (0.226, 0.073, 0.043, 0.39, (236, 215, 194)),
]


def scene(poses):
    a = np.full((480, 640, 3), (111, 81, 76), np.uint8)
    for x, y, w, theta, colour in poses:
        pts = np.rint(v.edges((x, y, w, w, theta), TABLE)).astype("int32")
        cv2.fillConvexPoly(a, cv2.convexHull(pts), colour)
    return a


class ImageTests(unittest.TestCase):
    def test_no_object_count_or_hue_prior(self):
        for n in range(4):
            with self.subTest(n=n):
                x = scene(POSES[:n])
                items = detect(x)
                self.assertEqual(len(items), n)
                for p, pose in zip(items.values(), POSES[:n], strict=True):
                    self.assertLess(math.dist(p.xy, pose[:2]), 0.003)
                    self.assertAlmostEqual(p.width, pose[2], delta=0.003)
                    self.assertEqual(p.width, p.height)
                    self.assertLess(abs(wrap(p.yaw - pose[3], math.pi / 2)), 0.06)
                    self.assertEqual(p.color, pose[4])

    def test_support_updates_require_visible_appearance(self):
        x, y, w, a, c = POSES[0]
        item = detect(scene(POSES[:1]))["A"]
        shifted = scene([(x + 0.006, y, w, a, c)])
        out = fresh(shifted, item)
        self.assertLess(math.dist(out.xy, (x + 0.006, y)), 0.003)
        self.assertEqual(out.width, item.width)
        self.assertEqual(out.color, item.color)
        for bad in [
            scene([]),
            scene([(x + 0.09, y, w, a, c)]),
            scene([(x, y, w, a, (10, 14, 255))]),
        ]:
            with self.assertRaises(Blocked):
                fresh(bad, item)
        with self.assertRaises(Blocked):
            fresh(shifted, item, base=TABLE - 0.01)
        with self.assertRaises(Blocked):
            fresh(shifted, replace(item, width=0.3))

    def test_uncalibrated_frames_stop(self):
        inp = scene(POSES)
        for bad in (inp.astype(float), inp[:-1], inp[:, :, 0]):
            with self.assertRaises(Blocked):
                detect(bad)

    def test_gate_is_unique_and_optimises_full_assignment(self):
        boxes = [(1, 0, 1, 1), (6, 0, 1, 1)]
        self.assertEqual([p[1] for p in match([[2, 0], [0, 0]], boxes, 4)], [1, 0])
        self.assertEqual(len(match([[1, 0], [1, 1]], boxes[:1], 10)), 1)
        self.assertEqual(match([[17, 0]], boxes, 10), [])
        self.assertEqual(len(match([[16, 0]], boxes, 10)), 1)
        with self.assertRaises(ValueError):
            match([], boxes, 10)


class MenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pic = scene(POSES)
        cls.items = detect(cls.pic)

    def test_cardinality_cannot_choose_missing_items(self):
        words = "Stack three pieces"
        self.assertEqual(
            checked("UBAC", self.items, words, "S"), Program("U", ("B", "A", "C"))
        )
        for op in ["UAB", "TBAA", "TABD", "HA", "X"]:
            with self.assertRaises(Blocked):
                checked(op, self.items, words, "S")
        with self.assertRaises(Blocked):
            checked("UABC", self.items, "Stack from bottom to top", "S")
        with self.assertRaises(Blocked):
            checked("TABC", self.items, words, "H")

    def test_model_sees_labels_and_pixels_without_guessed_colours(self):
        words = "Stack these three in a pile."
        q, pic = packet(self.pic, self.items, words, "27b")
        self.assertEqual(q["messages"][1]["content"][-1]["text"], words)
        self.assertNotIn("layout", str(q))
        self.assertIn('"C"', q["grammar"])
        self.assertNotIn('"D"', q["grammar"])
        review, pic2 = packet(self.pic, self.items, words, "27b", "review")
        self.assertEqual(pic, pic2)
        self.assertNotEqual(q, review)

    @unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
    def test_no_automatic_order_or_member_substitution(self):
        from rua_surface.controller import sequence

        self.assertEqual(
            sequence([], Program("T", ("C", "A", "B")), self.items), ("C", "A", "B")
        )
        arms = [Arm.observe(k, encode(k, np.zeros(6))) for k in ("left", "right")]
        seq = sequence(arms, Program("U", ("B", "A")), self.items)
        self.assertEqual(set(seq), {"A", "B"})
        self.assertEqual(len(seq), 2)


class WristTests(unittest.TestCase):
    def test_no_motion_no_success_even_with_colour(self):
        arm = Arm.observe("left", encode("left", np.zeros(6)))
        item = v.Patch(
            (-0.27, -0.13), 0.035, 0.035, 0.24, 0.0, (), 0.1, 240, (238, 238, 238)
        )
        goal = Goal(item.xy, TABLE, 0.24, 0.0, 0.018, 0.0)
        z = TABLE + 0.105
        state = encode("left", arm.ik([*item.xy, z], normal=item.yaw))
        camera = wrist(state, "left")

        def photo(floor, colour):
            rgb = np.full((480, 640, 3), 105, np.uint8)
            cv2.fillConvexPoly(rgb, polygon(camera, item, floor, item.xy), colour)
            return dict(state=state, vision={"cam_left_wrist": dict(color=rgb)})

        rest = photo(TABLE, item.color)
        raised = photo(z - goal.offset, item.color)
        dark = photo(z - goal.offset, (5, 8, 4))
        for last, valid in [(rest, False), (dark, False), (raised, True)]:
            proof = check(rest, raised, last, "left", item, goal)
            self.assertEqual(confirm(proof), valid)
            with self.assertRaises(AssertionError):
                confirm(dict(proof, held=not valid))
        off = encode(
            "left", arm.ik([item.xy[0] + 0.012, item.xy[1], z], normal=item.yaw)
        )
        with self.assertRaises(Blocked):
            check(rest, raised, dict(raised, state=off), "left", item, goal)
