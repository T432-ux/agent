"""Changing text may discard an approach. It cannot apply another stale command."""

import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src"), str(ROOT / "tests")]
from test_agent_dojo import encode  # noqa: E402
from rua_dialog.supervisor import Supervisor, hold  # noqa:E402
from rua_dialog.AgentDialog.stimulus import present, SWITCH, STOP  # noqa:E402
from rua_dojo.arm import Arm, TABLE  # noqa:E402

BASE = "stack the blocks from bottom to top in the order of blue, spring green, and orange, then reset the robot arm."


def observe(state, words):
    return dict(
        instruction=words,
        state=state,
        vision={"cam_head": {"color": np.zeros((8, 8, 3), np.uint8)}},
    )


def state_at(q):
    return encode("left", q) | encode("right", np.zeros(6))


class Stub:
    def __init__(self, release, folder):
        self.phase = "approach"
        self.t = 0
        self.terminal = None
        self.words = []

    def step(self, obs):
        self.t += 1
        self.words.append(obs["instruction"])
        act = hold(obs["state"])
        act["left_arm_joint_state"][0] += 0.065
        return act


class TestDialogue(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name)
        arm = Arm.observe("left", state_at(np.zeros(6)))
        self.start = arm.ik([-0.25, -0.12, TABLE + 0.142])
        self.current = self.start.copy()
        self.current[0] += 0.24
        self.active = Supervisor("27b", self.output, "refresh", factory=Stub)
        self.early = present(BASE, "correct", 0)

    def test_intervention_presents_only_one_live_turn(self):
        self.assertIn(
            "top to bottom in the order of orange, spring green, and blue",
            present(BASE, "opposite", 0),
        )
        self.assertEqual(present(BASE, "correct", SWITCH - 1), self.early)
        self.assertNotEqual(self.early, BASE)
        self.assertEqual(present(BASE, "correct", SWITCH), BASE)
        self.assertEqual(present(BASE, "cancel", SWITCH), STOP)
        with self.assertRaises(ValueError):
            present(BASE.replace("orange", "blue"), "opposite", 0)

    def test_freeze_retract_refresh(self):
        self.active.step(observe(state_at(self.start), self.early))
        old = self.active.child
        env = state_at(self.current)
        act = self.active.step(observe(env, BASE))
        for k, vec in act.items():
            np.testing.assert_array_equal(vec, env[k])
        while self.active.child is None:
            env = state_at(act["left_arm_joint_state"])
            act = self.active.step(observe(env, BASE))
            self.assertIsNone(self.active.terminal)
            self.assertLess(self.active.tick, 18)
        self.assertEqual(old.words, [self.early])
        self.assertEqual(self.active.child.words, [BASE])
        self.assertEqual(self.active.part, 1)
        np.testing.assert_allclose(env["left_arm_joint_state"], self.start, atol=0.009)
        log = [
            json.loads(x)
            for x in (self.output / "supervisor.jsonl").read_text().splitlines()
        ]
        self.assertEqual(log[1]["event"], "freeze")
        self.assertTrue(all(q["event"] == "withdraw" for q in log[2:-1]))
        self.assertIsNone(self.active.step(observe(env, self.early)))
        self.assertEqual(self.active.terminal, "stopped")

    def test_close_cancel_and_no_refresh(self):
        for j, (action, phase, words, opening) in enumerate(
            (
                ("refresh", "approach", STOP, 1.0),
                ("refresh", "approach", "暂停动作", 1.0),
                ("refresh", "approach", "先等一等，再继续", 1.0),
                ("refresh", "approach", "Please stop immediately.", 1.0),
                ("refresh", "approach", "Please don't move!", 1.0),
                ("refresh", "transport", BASE, 1.0),
                ("refresh", "approach", BASE, 0.1),
                ("brake", "approach", BASE, 1.0),
            )
        ):
            path = self.output / str(j)
            path.mkdir()
            run = Supervisor("4b", path, action, factory=Stub)
            run.step(observe(state_at(self.start), self.early))
            old = run.child
            old.phase = phase
            run.step(observe(state_at(self.start), self.early))
            state = state_at(self.current)
            state["left_ee_joint_state"] = [opening]
            with self.subTest(phase=phase, words=words):
                self.assertIsNone(run.step(observe(state, words)))
                self.assertEqual(old.t, 2)
                self.assertEqual(run.terminal, "stopped")
                with self.assertRaises(RuntimeError):
                    run.step(observe(state, words))
