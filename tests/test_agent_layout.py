"""Unit and kinematic integration tests for the observed vacancy planner.

The toy renderer uses a deterministic attachment rule without contact physics.
A passing test never contributes to an environment success count.
"""

from copy import deepcopy
from hashlib import sha256
from importlib.util import find_spec
from itertools import permutations
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest

import numpy as np
import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "tests", "src")]
from test_agent_tap import machines, setup  # noqa: E402
from rua_layout import board, menu, schedule  # noqa: E402
from rua_dojo.vision import project, edges, Patch  # noqa: E402
from rua_dojo.arm import TABLE, Blocked, TIP, PAD  # noqa: E402
from rua_dojo.records import capture  # noqa: E402
from rua_parallax.grip import polygon  # noqa: E402
from rua_parallax.optics import wrist  # noqa: E402
from verify_rua_layout import check_trace  # noqa: E402
from verify_rua_glide import replay  # noqa: E402


def synthetic(
    n=3,
    slots=(0, 2),
    hue=(216, 68, 61),
    dz=0.025,
    pitch=0.115,
    button=True,
    shift=(0.0, 0.0),
):
    background = np.full((480, 640, 3), (123, 73, 53), dtype=np.uint8)

    def circle(x, y, z, r, c):
        t = np.linspace(0, 2 * np.pi, 100)
        p = np.column_stack(
            [x + r * np.cos(t), y + r * np.sin(t), np.full_like(t, TABLE + z)]
        )
        uv = np.rint(project(p)).astype(np.int32)
        cv2.fillConvexPoly(background, uv, c, lineType=cv2.LINE_AA)

    for i in range(n):
        x, y = (i - (n - 1) * 0.5) * pitch + shift[0], -0.17 + shift[1]
        circle(x, y, 0.002, 0.039, (235, 217, 181))
        if i in slots:
            a = np.rint(
                edges((x, y, 0.036, 0.036, 0.31 if i == 1 else -0.23), TABLE + 0.002)
            ).astype(np.int32)
            cv2.fillConvexPoly(background, cv2.convexHull(a), hue, lineType=cv2.LINE_AA)
    if button:
        circle(0.0 + shift[0], -0.28 + shift[1], dz, 0.032, (251, 90, 38))
    return background


class AssignmentTests(unittest.TestCase):
    def test_three_moves_and_no_full_pad_transition(self):
        for initial in permutations(range(3), 2):
            goal = initial[::-1]
            route = schedule.route(initial, goal, [(-0.11, 0), (0, 0), (0.11, 0)])
            self.assertEqual(len(route), 3)
            at = initial
            for step in route:
                self.assertNotIn(step.destination, at)
                at = step.apply(at)
            self.assertEqual(at, goal)

    def test_replan_with_extra_vacancies_or_longer_cycles(self):
        for n in (4, 5):
            xy = [(0.12 * i, 0.0) for i in range(n)]
            for count in range(1, n):
                start = tuple(range(count))
                for final in permutations(range(n), count):
                    r = schedule.route(start, final, xy)
                    at = start
                    for step in r:
                        at = step.apply(at)
                    self.assertEqual(at, final)

    def test_refusal_rules(self):
        for wrong in (
            "11J",
            "13J",
            "31",
            "31Z",
            "34J",
            "31JJ",
            "31;",
            "X",
            "0-J",
            None,
        ):
            with self.assertRaises(ValueError):
                schedule.parse(wrong, (0, 2), 3, {"J"})
        self.assertEqual(schedule.parse("31-", (0, 2), 3, {}).positions, (2, 0))
        for coords in [[(0.0, 0.0), (0.01, 0.0)], [(0.0, 0.0), (0.1, float("nan"))]]:
            with self.assertRaises(ValueError):
                schedule.route((0,), (1,), coords)
        with self.assertRaises(ValueError):
            schedule.route((0, 2), (2, 0), [(-0.11, 0), (0, 0), (0.11, 0)], limit=2)

    def test_permutation_is_grounded_in_measured_locations(self):
        v = board.perceive(synthetic())
        self.assertEqual(v.state, (0, 2))
        self.assertEqual(list(v.switches), ["J"])
        for n in (2, 3, 4):
            for empty in range(n):
                seq = tuple(j for j in range(n) if j != empty)
                rgb = synthetic(n=n, slots=seq)
                self.assertEqual(board.perceive(rgb).state, seq)
        for seq in [(), (0, 1, 2)]:
            with self.assertRaises(Blocked):
                board.perceive(synthetic(slots=seq))

    def test_decline_missing_or_mismatched_observation(self):
        board0 = board.perceive(synthetic())
        now = synthetic(slots=(0, 1))
        board.verify(now, board0, (0, 1))
        for changed in (
            synthetic(),
            synthetic(slots=(0, 1), hue=(30, 30, 175)),
            synthetic(slots=(0, 1), shift=(0.02, 0.0)),
        ):
            with self.assertRaises(Blocked):
                board.verify(changed, board0, (0, 1))
        with self.assertRaises(Blocked):
            board.button(synthetic(button=False), board0.switches["J"])

    def test_goal_packet_is_not_an_action_script(self):
        image = synthetic()
        b = board.perceive(image)
        words = "move the block on the left to the spare pad"
        prompt, _ = menu.goal_packet(image, b, words, "27b")
        self.assertNotIn("swap_blocks", str(prompt))
        self.assertNotIn("31J", str(prompt))
        self.assertIn(words, prompt["messages"][1]["content"][1]["text"])
        self.assertEqual(prompt["grammar"], 'root ::= "X" | [123] [123] ("J" | "-")\n')
        self.assertEqual(
            menu.packet(image, words, "27b")[0]["grammar"], "root ::= [HSPKGX]\n"
        )


class Toy:
    """Only joints and commands update the fixture. No controller events are read."""

    xy = ((-0.115, -0.17), (0.0, -0.17), (0.115, -0.17))

    def __init__(self, drop):
        self.arms = machines()
        self.state = {}
        self.held = None
        self.slots = [0, 2]
        self.drop = drop
        self.blocked = False
        for arm in self.arms:
            setup(self.state, arm, arm.home)
            self.state[arm.side + "_ee_joint_state"] = [1.0]
        self.zero = TABLE + TIP - PAD

    def step(self, commands):
        next_state = dict(self.state)
        self.blocked = False
        for arm in self.arms:
            grip = arm.side + "_ee_joint_state"
            opening = commands[grip][0]
            q = commands[arm.side + "_arm_joint_state"]
            pos = arm.tcp(q)
            if (
                np.linalg.norm(pos[:2] - [0.0, -0.28]) < 0.015
                and pos[2] < self.zero + 0.018
            ):
                self.blocked = True
                q = arm.ik([*pos[:2], self.zero + 0.018], roll=0.0)
            if self.held and self.held[0] == arm.side and opening > 0.84:
                side, idx, offset = self.held
                dest = int(
                    np.argmin(np.linalg.norm(np.asarray(self.xy) - pos[:2], axis=1))
                )
                if not self.drop and np.linalg.norm(pos[:2] - self.xy[dest]) < 0.012:
                    self.slots[idx] = dest
                self.held = None
            elif (
                self.held is None
                and self.state[grip][0] > 0.74
                and opening < 0.56
                and pos[2] < TABLE + 0.04
            ):
                for idx, slot in enumerate(self.slots):
                    if np.linalg.norm(pos[:2] - self.xy[slot]) < 0.012:
                        self.held = arm.side, idx, pos[2] - board.PLANE
            next_state[grip] = commands[grip]
            setup(next_state, arm, q)
        self.state = next_state

    def photo(self, arm):
        image = np.full((480, 640, 3), 88, dtype=np.uint8)
        centre = arm.tcp(self.state[arm.side + "_arm_joint_state"])
        if centre[2] > TABLE + 0.25:
            return image
        cam = wrist(self.state, arm.side)
        for i, pos in enumerate(self.slots):
            if self.held and self.held[1] == i:
                if self.held[0] != arm.side:
                    continue
                xy = centre[:2]
                floor = centre[2] - self.held[2]
            else:
                xy = self.xy[pos]
                floor = board.PLANE
            if np.linalg.norm(centre[:2] - xy) > 0.065:
                continue
            piece = Patch(
                xy,
                0.036,
                0.036,
                0.31 if pos == 1 else -0.23,
                0.0,
                (0, 0, 0, 0),
                0.0,
                1,
                (216, 68, 61),
            )
            try:
                hull = polygon(cam, piece, floor, xy)
            except Blocked:
                continue
            cv2.fillConvexPoly(image, hull, piece.color)
        return image

    def sample(self):
        frame = synthetic(slots=self.slots)
        if self.blocked:
            # A fingertip masks the upper part of the depressed control.
            frame[296:316, 297:343] = [80, 80, 80]
        frames = {"cam_head": {"color": frame}}
        for arm in self.arms:
            frames["cam_" + arm.side + "_wrist"] = dict(color=self.photo(arm))
        return dict(
            vision=frames,
            state=self.state,
            instruction="Swap the objects. Press once after every move.",
        )


def reply(text, body, picture=None):
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    answer = dict(
        text=text,
        request_sha256=sha256(raw).hexdigest(),
        sent=monotonic_ns(),
        first=monotonic_ns(),
        end=monotonic_ns(),
        input_tokens=12,
        output_tokens=1,
    )
    if picture:
        answer["image_sha256"] = picture
    return answer


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class TransferTests(unittest.TestCase):
    def run_controller(self, *, drop=False, allow=True):
        from rua_layout.controller import Controller

        with TemporaryDirectory() as name:
            path = Path(name)
            agent = Controller(
                "27b",
                path,
                select=lambda *a: reply("G", *menu.packet(*a)),
                assign=lambda *a: reply("31J", *menu.goal_packet(*a)),
                authorize=lambda *a: reply(
                    "Y" if allow else "N", menu.review_packet(*a)
                ),
            )
            plant = Toy(drop)
            for _ in range(700):
                q = agent.step(plant.sample())
                if q is None:
                    break
                plant.step(q)
            rows = capture(path / "policy.jsonl")
            stats = check_trace(rows)
            replay(path, "27b", rows, layout=True)
            return rows, stats, plant

    def test_complete_including_rebound_and_reacquisition(self):
        rows, stats, plant = self.run_controller()
        self.assertTrue(stats["claim"], stats)
        self.assertEqual(plant.slots, [2, 0])
        for k in ("planned", "moved", "placed", "pressed", "released", "seen"):
            self.assertEqual(stats["detail"][k], 3)
        for kind, key, val in [
            ("assignment", "goals", [0, 2]),
            ("approval", "response", {"text": "N"}),
            ("occupancy", "locations", [2, 0]),
            ("bottom", "contact", False),
            ("released", "visible", False),
        ]:
            bad = deepcopy(rows)
            e = next(e for r in bad for e in r["events"] if e["event"] == kind)
            if kind == "approval":
                e[key].update(val)
            else:
                e[key] = val
            with self.assertRaises(AssertionError):
                check_trace(bad)

    def test_no_confirmation_after_failed_placement(self):
        rows, stats, plant = self.run_controller(drop=True)
        self.assertFalse(stats["claim"])
        self.assertEqual(stats["detail"]["moved"], 1)
        self.assertEqual(stats["detail"]["pressed"], 0)
        self.assertEqual(plant.slots, [0, 2])

    def test_declined_assignment(self):
        _, stats, plant = self.run_controller(allow=False)
        self.assertFalse(stats["claim"])
        self.assertEqual(stats["detail"]["moved"], 0)
        self.assertEqual(stats["detail"]["pressed"], 0)
        self.assertEqual(plant.slots, [0, 2])


if __name__ == "__main__":
    unittest.main()
