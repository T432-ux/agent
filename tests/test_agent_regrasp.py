"""Known empty and occupied grasps, stimulus isolation, and independent command auditing."""

from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src"), str(ROOT / "tests")]
from test_agent_dojo import encode  # noqa: E402
from rua_dojo.arm import Arm, Blocked, TABLE  # noqa: E402
from rua_dojo.trajectory import Goal  # noqa:E402
from rua_dojo.vision import Patch, project  # noqa:E402
from rua_parallax.grip import polygon, evidence  # noqa:E402
from rua_parallax.optics import HEAD, wrist  # noqa:E402
from rua_regrasp.AgentRegrasp.stimulus import Lag, DELAY  # noqa:E402
from rua_regrasp.controller import Controller, observe, crop, decide  # noqa:E402
from verify_rua_regrasp import applied, verdict, compare  # noqa:E402


def action(opening):
    return dict(
        left_arm_joint_state=[0.1] * 6,
        right_arm_joint_state=[0.2] * 6,
        left_ee_joint_state=[opening],
        right_ee_joint_state=[1.0],
    )


class Pinch(unittest.TestCase):
    def setUp(self):
        self.home = encode("left", np.zeros(6))
        self.arm = Arm.observe("left", self.home)
        self.item = Patch(
            (-0.27, -0.13), 0.035, 0.035, 0.24, 60.0, (), 0.1, 285, (32, 220, 32)
        )
        self.goal = Goal(self.item.xy, TABLE, 0.24, 0.0, 0.018, 0.0)
        self.z = TABLE + 0.105
        self.q = self.arm.ik([*self.item.xy, self.z], normal=self.item.yaw)
        self.state = encode("left", self.q) | encode("right", np.zeros(6))
        self.camera = wrist(self.state, "left")
        self.rest = self.photo(TABLE)
        self.held = self.photo(self.z - self.goal.offset)
        self.reference = crop(self.rest, "left", self.item, self.goal)

    def photo(self, floor):
        image = np.full((480, 640, 3), 100, dtype=np.uint8)
        poly = polygon(self.camera, self.item, floor, self.item.xy)
        cv2.fillConvexPoly(image, poly, self.item.color)
        return dict(state=self.state, vision={"cam_left_wrist": dict(color=image)})

    def test_calibration(self):
        p = np.array([[-0.3, -0.1, TABLE], [-0.22, -0.11, TABLE]])
        np.testing.assert_allclose(HEAD.project(p), project(p))
        for view in (HEAD, self.camera):
            np.testing.assert_allclose(view.plane(view.project(p), TABLE), p)
            with self.assertRaises(Blocked):
                view.project(view.eye)
        with self.assertRaises(Blocked):
            wrist(self.state, "bad")
        with self.assertRaises(Blocked):
            evidence(
                np.zeros((32, 32, 3), np.uint8),
                self.state,
                "left",
                self.item,
                self.goal,
            )

    def test_status_excludes_aperture_and_collision_with_background(self):
        for state in (self.held, self.rest):
            deltas = []
            for width in (1, 0.32):
                self.state["left_ee_joint_state"] = [width]
                v = observe(state, "left", self.item, self.goal, self.reference)
                deltas.append(v)
                self.assertEqual(verdict(v), "held" if state is self.held else "rest")
            self.assertEqual(*deltas)
        self.rest["vision"]["cam_left_wrist"]["color"][:] = self.item.color
        self.assertEqual(
            observe(self.rest, "left", self.item, self.goal, self.reference)["verdict"],
            "unknown",
        )
        self.assertEqual(
            observe(self.held, "left", self.item, self.goal, None)["verdict"], "unknown"
        )

    def test_conflicts_and_reference_changes(self):
        up = dict(held=dict(share=0.95), rest=dict(share=0.0), margin=0.95)
        down = dict(held=dict(share=0.05), rest=dict(share=0.90), margin=-0.85)
        self.assertEqual(decide([up, down], [0.0, 0.0]), "unknown")
        self.assertEqual(decide([down, down], [0.0, 50.0]), "unknown")
        self.assertEqual(decide([up, up], [90.0, 100.0]), "held")
        s = observe(self.rest, "left", self.item, self.goal, self.reference)
        s["signals"][0]["held"]["hit"] += 1
        with self.assertRaises(AssertionError):
            verdict(s)

    def test_wrong_view_prevents_opening_and_second_descent(self):
        def stay(instance, obs, arm, phase, *args, **kwargs):
            phases.append(phase)
            if False:
                yield
            return obs

        cases = [
            (["unknown"], ["lift"], True),
            (["rest", "unknown"], ["lift", "recheck"], True),
            (["rest", "rest", "unknown"], ["lift", "recheck", "reopen"], True),
            (
                ["rest", "rest", "rest", "held"],
                ["lift", "recheck", "reopen", "relower", "reclose", "relift"],
                False,
            ),
            (
                ["rest", "rest", "rest", "rest"],
                ["lift", "recheck", "reopen", "relower", "reclose", "relift"],
                True,
            ),
        ]
        from rua_dojo_follow.agent import Controller as Base

        with (
            TemporaryDirectory() as tmp,
            patch.object(Base, "straight", stay),
            patch.object(Base, "drive", stay),
        ):
            for events, expected, blocked in cases:
                c = Controller("27b", Path(tmp), recovery="retry")
                phases = []
                with patch.object(c, "inspect_grasp", side_effect=events):
                    stream = c.straight(
                        self.rest, self.arm, "lift", self.goal, self.z, 0.35
                    )
                    with self.assertRaises(Blocked if blocked else StopIteration):
                        next(stream)
                self.assertEqual(phases, expected)
                if c.retried:
                    phases = []
                    with patch.object(c, "inspect_grasp", return_value="rest"):
                        with self.assertRaises(Blocked):
                            next(
                                c.straight(
                                    self.rest, self.arm, "lift", self.goal, self.z, 0.35
                                )
                            )
                    self.assertEqual(phases, ["lift"])


class Fault(unittest.TestCase):
    def test_perturbation_replay(self):
        history = [
            dict(tick=i, action=action(1.0 if i < 4 else 0.34)) for i in range(22)
        ]
        for mode in ("delay", "normal"):
            lag = Lag(mode)
            records = []
            for row in history:
                u, k = lag.apply(row["action"])
                records.append(
                    dict(
                        tick=row["tick"],
                        action={q: list(x) for q, x in u.items()},
                        changed=k,
                    )
                )
            self.assertEqual(
                applied(mode, history, records),
                list(range(4, 4 + DELAY)) if mode == "delay" else [],
            )
            for tick, field in (
                (3, "left_ee_joint_state"),
                (6, "left_arm_joint_state"),
                (9, "right_ee_joint_state"),
                (21, "left_ee_joint_state"),
            ):
                changed = deepcopy(records)
                changed[tick]["action"][field][0] = 0.23
                with self.assertRaises(AssertionError):
                    applied(mode, history, changed)

    def test_pair_requires_unchanged_conditions(self):
        configs = dict(
            x=dict(recovery="watch", seed=0), y=dict(recovery="retry", seed=0)
        )
        data = {
            k: dict(rows=[dict(id=0, goal="match", native=k == "y")]) for k in configs
        }
        self.assertEqual(compare(data, configs, [("x", "y")])["x/y"]["delta_pp"], 100)
        configs["y"]["seed"] = 1
        with self.assertRaises(AssertionError):
            compare(data, configs, [("x", "y")])
