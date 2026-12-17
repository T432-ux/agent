"""Frame labels, repeated actions, independent contact checks and interruption."""

from copy import deepcopy
from importlib.util import find_spec
from dataclasses import replace
import json
from math import pi
from pathlib import Path
import sys
from time import monotonic_ns
import unittest

import cv2
import numpy as np
from scipy.spatial.transform import Rotation

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_dojo.agent import serial  # noqa: E402
from rua_dojo.arm import Arm, Blocked, TABLE  # noqa: E402
from rua_tap.faces import locate, recover, observe  # noqa: E402
from rua_tap.menu import parse  # noqa: E402
from verify_rua_tap import check_trace, cycle_order  # noqa: E402


HAS_SIM = find_spec("mujoco") is not None
if HAS_SIM:
    from rua_tap.controller import Controller, ZERO, route


def fixture():
    rgb = np.full((480, 640, 3), 146, np.uint8)
    cv2.ellipse(rgb, (241, 260), (15, 14), 0, 0, 360, (232, 65, 40), -1)
    cv2.ellipse(rgb, (373, 249), (16, 14), 0, 0, 360, (15, 22, 230), -1)
    cv2.rectangle(rgb, (319, 239), (329, 266), (26, 200, 29), -1)
    return rgb


def machines():
    return [
        Arm(side, np.array([x, -0.450, TABLE]), pi / 2, np.zeros(6))
        for side, x in (("left", -0.3), ("right", 0.3))
    ]


def setup(state, arm, q):
    pos, r = arm.fk(q)
    state[arm.side + "_ee_pose"] = np.r_[
        pos, np.roll(Rotation.from_matrix(r).as_quat(), 1)
    ]
    state[arm.side + "_arm_joint_state"] = q


class ReadTests(unittest.TestCase):
    def test_tags_move_with_appearance_and_follow_geometric_order(self):
        rgb = fixture()
        old = locate(rgb)
        self.assertEqual(list(old), ["A", "B"])
        for k, v in old.items():
            self.assertEqual(observe(rgb, v)["status"], "visible")
            self.assertEqual(recover(v, {"unrelated-tag": v}), v)
            with self.assertRaises(Blocked):
                recover(v, {"A": v, "B": v})
            for changed in [
                replace(v, hue=v.hue + 42),
                replace(v, diameter=v.diameter * 2),
                replace(v, xy=(0.4, 0.12)),
            ]:
                with self.assertRaises(Blocked):
                    recover(v, {k: changed})
        blank = np.zeros_like(rgb)
        self.assertFalse(locate(blank))
        self.assertEqual(observe(blank, old["A"])["status"], "hidden")
        with self.assertRaises(Blocked):
            locate(rgb[:200, :200])

    def test_profile_does_not_encode_a_particular_order(self):
        visible = locate(fixture())
        self.assertEqual(parse("B4 A3 B1", visible), [("B", 4), ("A", 3), ("B", 1)])
        self.assertEqual(parse("M", visible), [])
        self.assertEqual(parse("A1", visible), [("A", 1)])
        for s in [
            "X",
            "A0",
            "A",
            "A10",
            "B1A1",
            "A1 B2\n",
            "D3",
            "A9 A9 A7",
            "A1 " * 8 + "A1",
            None,
            1,
        ]:
            with self.subTest(text=s), self.assertRaises(Blocked):
                parse(s, visible)

    def test_cycle_counts_each_release_before_the_next_press(self):
        seq = list(cycle_order([("B", 3), ("A", 1)]))
        self.assertEqual(seq[0], ("bind", "B", 0))
        self.assertEqual(seq[-1], ("restored", "A", 1))
        self.assertEqual([k for e, k, i in seq if e == "released"], list("BBBA"))
        self.assertEqual(seq[6], ("released", "B", 2))

    @unittest.skipUnless(HAS_SIM, "Requires the separate simulation environment")
    def test_reach_does_not_depend_on_a_known_control_label(self):
        keys = locate(fixture())
        arms = machines()
        self.assertEqual(
            [route(arms, x)[0].side for x in keys.values()], ["left", "right"]
        )
        with self.assertRaises(Blocked):
            route(arms, replace(keys["A"], xy=(1.1, 0.6)))


def replay(stiffness, program="B1 A2", cancel=0):
    rows = []

    class Test(Controller):
        def sample(self, obs):
            self.snapshots.add(self.t)

        def record(self, row):
            rows.append(json.loads(json.dumps(row, default=serial)))

    def model(rgb, caps, words, profile):
        return dict(
            text=program,
            input_tokens=1,
            output_tokens=3,
            image_sha256="9" * 64,
            request_sha256="8" * 64,
            sent=monotonic_ns(),
            first=monotonic_ns(),
            end=monotonic_ns(),
        )

    view = dict(
        instruction="Use the labelled controls",
        state={},
        vision={
            k: dict(color=fixture())
            for k in ["cam_head", "cam_right_wrist", "cam_left_wrist"]
        },
    )
    arms = machines()
    for arm in arms:
        view["state"][arm.side + "_ee_joint_state"] = [1.0]
        setup(view["state"], arm, arm.home)
    c = Test("27b", Path("."), choose_controls=model)
    for t in range(400):
        if cancel and t == cancel:
            view["instruction"] = "Cancel"
        action = c.step(view)
        if action is None:
            break
        view["state"].update(action)
        for arm in arms:
            q = action[arm.side + "_arm_joint_state"]
            x, y, z = arm.tcp(q)
            if c.phase == "press" and z < ZERO + stiffness:
                q = arm.ik([x, y, ZERO + stiffness], roll=0.0)
            setup(view["state"], arm, q)
    return rows


@unittest.skipUnless(HAS_SIM, "Requires the separate simulation environment")
class ServoTests(unittest.TestCase):
    def test_nominal_contacts_and_audit_corruption(self):
        rows = replay(0.018)
        v = check_trace(rows)
        self.assertEqual(
            [v[k] for k in ["ordered", "presses", "released", "loaded"]], [3] * 4
        )
        self.assertEqual(v["status"], "finished")
        for e, key, val in [
            ("bottom", "contact", False),
            ("bottom", "key", "J"),
            ("released", "height", 0.051),
            ("bind", "group", 4),
        ]:
            changed = deepcopy(rows)
            item = next(q for r in changed for q in r["events"] if q["event"] == e)
            item[key] = val
            with self.subTest(field=key), self.assertRaises(AssertionError):
                check_trace(changed)

    def test_unloaded_strokes_are_not_completion(self):
        v = check_trace(replay(0.0))
        self.assertFalse(v["claim"])
        self.assertEqual(v["loaded"], 0)
        self.assertEqual(v["released"], 3)

    def test_abstain_and_cancel_do_not_complete(self):
        abstain = check_trace(replay(0.025, program="X"))
        self.assertEqual(abstain["steps"], 0)
        self.assertFalse(abstain["claim"])
        change = replay(0.025, cancel=23)
        self.assertEqual(change[-1]["terminal"], "stopped")
        self.assertIsNone(change[-1]["action"])
        self.assertIn("Instruction changed", change[-1]["events"][-1]["reason"])

    def test_blocked_before_first_release(self):
        v = check_trace(replay(0.059))
        self.assertFalse(v["claim"])
        self.assertEqual(v["presses"], 1)
        self.assertIn("Insufficient", v["reason"])
