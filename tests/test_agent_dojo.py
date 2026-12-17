"""Simulation policy contracts without a GPU, network connection or installation of Isaac Sim."""

from pathlib import Path
import sys
import unittest

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_dojo.arm import Arm, Blocked, TABLE, STEP, controls, link, rz, wrap  # noqa: E402
from rua_dojo.vision import detect, edges, project, surface, remeasure  # noqa: E402
from rua_dojo.intent import parse  # noqa: E402
from rua_dojo.trajectory import plan, schedule, Servo  # noqa: E402


def encode(side, q):
    p, r = link(q)
    base = [-0.3 if side == "left" else 0.3, -0.45, TABLE]
    r0 = rz(np.pi / 2)
    quat = np.roll(Rotation.from_matrix(r0 @ r).as_quat(), 1)
    return {
        side + "_arm_joint_state": q,
        side + "_ee_pose": np.r_[base + r0 @ p, quat],
        side + "_ee_joint_state": [1.0],
    }


def board():
    im = np.full((480, 640, 3), 85, np.uint8)
    objects = [
        (-0.302, -0.143, 0.042, 0.042, 0.31),
        (-0.17, -0.09, 0.045, 0.045, -0.59),
        (0.22, -0.11, 0.04, 0.04, 0.15),
    ]
    for params, color in zip(
        objects, [(200, 10, 20), (24, 110, 210), (12, 161, 50)], strict=True
    ):
        hull = cv2.convexHull(np.rint(edges(params, TABLE)).astype(np.int32))
        cv2.fillConvexPoly(im, hull, color)
    return im, objects


class CalibrationTests(unittest.TestCase):
    def test_observed_mount_and_joint_solutions(self):
        state = encode("left", np.array([0.1, 1.6, 0.8, -0.23, 0.1, -0.29]))
        arm = Arm.observe("left", state)
        np.testing.assert_allclose(arm.base, [-0.3, -0.45, TABLE], atol=1e-12)
        for tilt in (0, 0.18, 0.45):
            for xy in ((-0.26, -0.14), (-0.10, -0.12)):
                goal = [*xy, TABLE + 0.032]
                q = arm.ik(goal, normal=0.32, tilt=tilt)
                np.testing.assert_allclose(arm.tcp(q), goal, atol=1e-5)
                _, r = arm.fk(q)
                self.assertLess(
                    abs(wrap(np.arctan2(r[1, 1], r[0, 1]) - 0.32, np.pi)), 2e-5
                )
        with self.assertRaises(Blocked):
            arm.ik([0.62, 0.38, 0.82])
        state["left_ee_pose"][1] += 0.04
        with self.assertRaises(Blocked):
            arm.measured(state)

    def test_static_support_and_fresh_correspondence(self):
        im, objects = board()
        found = detect(im)
        self.assertEqual(list(found), ["A", "B", "C"])
        for item, p in zip(found.values(), objects, strict=True):
            np.testing.assert_allclose(
                surface(project([*p[:2], TABLE])), p[:2], atol=1e-8
            )
            np.testing.assert_allclose(item.xy, p[:2], atol=0.0035)
            self.assertAlmostEqual(item.width, p[2], delta=0.004)
        self.assertEqual(remeasure(im, found["A"]), found["A"])
        with self.assertRaises(Blocked):
            remeasure(np.zeros_like(im), found["A"])

    def test_colour_background_and_touching_faces(self):
        im = np.zeros((480, 640, 3), np.uint8)
        im[:] = [151, 87, 59]
        obj = (0.06, -0.12, 0.036, 0.036, 0.19)
        for height, color in [(0, (43, 44, 242)), (0.036, (244, 242, 19))]:
            hull = cv2.convexHull(np.rint(edges(obj, TABLE + height)).astype(np.int32))
            cv2.fillConvexPoly(im, hull, color)
            if height == 0:
                self.assertEqual(len(detect(im)), 1)
        template = np.zeros_like(im)
        cv2.fillConvexPoly(template, hull, color)
        expected = detect(template, TABLE + height)["A"]
        top = remeasure(im, expected, TABLE + height)
        np.testing.assert_allclose(top.xy, obj[:2], atol=0.0035)


class IntentTests(unittest.TestCase):
    def setUp(self):
        self.state = encode("left", np.zeros(6)) | encode("right", np.zeros(6))
        self.items = detect(board()[0])
        self.arms = [Arm.observe(k, self.state) for k in ("left", "right")]

    def test_roles_and_invalid_replies(self):
        self.assertEqual(
            schedule(self.arms, parse("TABC", self.items), self.items), ("A", "B", "C")
        )
        self.assertCountEqual(
            schedule(self.arms, parse("UABC", self.items), self.items), ("A", "B", "C")
        )
        for bad in ("TH", "HAA", "TAAB", "TACZ", "H0", "X", "TBA\n", None):
            with self.subTest(bad=bad), self.assertRaises(Blocked):
                parse(bad, self.items)

    def test_colour_consistency_is_a_veto(self):
        from dataclasses import replace
        from rua_dojo.consistency import contradiction
        from rua_dojo.membership import constrain

        items = {
            k: replace(value, hue=hue)
            for (k, value), hue in zip(
                self.items.items(), (0.0, 120.0, 30.0), strict=True
            )
        }
        cmd = parse("TABC", items)
        self.assertFalse(
            contradiction(cmd, items, "from top to bottom yellow blue red")
        )
        self.assertTrue(contradiction(cmd, items, "from bottom to top yellow blue red"))
        self.assertFalse(contradiction(cmd, items, "stack any three"))
        params = {
            "grammar": "root ::= ref\nref ::= [ABC]\n",
            "messages": [{"content": ""}],
        }
        self.assertTrue(constrain(params, items, "put yellow on blue on red"))
        self.assertEqual(params["grammar"].splitlines()[1].count("|"), 5)
        self.assertFalse(constrain(params, items, "red or yellow or blue"))

    def test_controls_are_named_by_the_camera(self):
        from dataclasses import replace
        from rua_dojo.menu import buttons, resolve
        from rua_dojo.intent import packet

        items = {
            k: replace(value, hue=hue)
            for (k, value), hue in zip(
                self.items.items(), (0.0, 120.0, 120.0), strict=True
            )
        }
        self.assertEqual(buttons(items), {"red": "A", "blue-B": "B", "blue-C": "C"})
        self.assertEqual(resolve("T blue-C red blue-B", items), "TCAB")
        self.assertEqual(parse("H red", items).refs, ("A",))
        for line in ("T red red", "H blue", "T blue-B yellow", "T blue-B", "H red "):
            with self.subTest(command=line), self.assertRaises(Blocked):
                parse(line, items)
        request, _ = packet(board()[0], items, "Hold the red piece.", "4b")
        self.assertIn("blue-C", request["grammar"])
        self.assertIn("blue-B (B)", request["messages"][1]["content"][-1]["text"])

    def test_reveal_keeps_the_held_piece_above_support(self):
        from dataclasses import replace
        from rua_dojo.visibility import optical_margin, reveal

        arm = self.arms[0]
        support = replace(self.items["B"], xy=(-0.298, -0.023), height=0.035)
        floor = TABLE + 0.070
        q = arm.ik([0.035, -0.175, 0.897], roll=0.15)
        target, gap = reveal(arm, q, support, floor)
        point = np.r_[support.xy, floor - 0.5 * support.height]
        self.assertGreater(gap, optical_margin(arm, q, point))
        self.assertTrue(
            all(arm.tcp(s)[2] >= floor + 0.040 for s in np.linspace(q, target, 8))
        )
        self.assertEqual(q[-1], target[-1])

    def test_handoff_uses_two_measured_reaches(self):
        from dataclasses import replace
        from rua_dojo.relay import select_route
        from rua_dojo.readout import swatch

        src = replace(self.items["A"], xy=(-0.32, -0.08))
        dst = replace(self.items["B"], xy=(0.31, -0.09))
        floor = TABLE + dst.height
        with self.assertRaises(Blocked):
            plan(self.arms, src, dst, floor)
        leg, relay = select_route(self.arms, src, dst, floor, [])
        self.assertEqual(leg.arm.side, "left")
        self.assertEqual(relay.proposed.arm.side, "right")
        self.assertEqual(leg.place.floor, TABLE)
        self.assertEqual(leg.place.xy, relay.proposed.pick.xy)
        self.assertEqual(relay.proposed.place.xy, dst.xy)
        self.assertEqual(swatch(179.9), "red")
        self.assertEqual(swatch(60.1), "green")
        self.assertEqual(swatch(121.8), "blue")
        with self.assertRaises(Blocked):
            select_route(
                self.arms, src, dst, floor, [replace(src, xy=(0, -0.15), width=0.31)]
            )

    def test_controls_never_use_action_history_as_position_measurement(self):
        q = np.ones(6) * 0.05
        action = controls(self.state, "left", q, 0.4)
        np.testing.assert_array_equal(action["right_arm_joint_state"], np.zeros(6))
        with self.assertRaises(Blocked):
            controls(self.state, "left", np.array([0.3, 0, 0, 0, 0, 0]), 0.8)

    def test_hold_claim_needs_image_evidence(self):
        r = plan(self.arms, self.items["A"])
        self.assertEqual(r.arm.side, "left")
        obs = {
            "state": self.state,
            "vision": {
                k: {"color": np.zeros((480, 640, 3), np.uint8)}
                for k in ("cam_head", "cam_left_wrist", "cam_right_wrist")
            },
        }
        servo = Servo()
        gen = servo.transfer(obs, r)
        step = next(gen)
        with self.assertRaisesRegex(Blocked, "Lift unconfirmed"):
            for _ in range(110):
                q = step["left_arm_joint_state"]
                self.assertLessEqual(
                    np.max(np.abs(q - obs["state"]["left_arm_joint_state"])),
                    STEP + 1e-7,
                )
                obs["state"].update(encode("left", q))
                step = gen.send(obs)


if __name__ == "__main__":
    unittest.main()
