"""Exercise races without an inference server or simulator."""

from concurrent.futures import Future
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / p) for p in ("scripts", "src", "tests")]
from test_agent_dialog import BASE, Stub, observe, state_at  # noqa: E402
from rua_dojo.arm import Arm, Blocked, TABLE  # noqa: E402
from rua_duplex.AgentDuplex.stimulus import present, STOP  # noqa: E402
from rua_duplex.plan import match  # noqa: E402
from rua_duplex.scheduler import Scheduler  # noqa: E402


class TestDuplex(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.home = Arm.observe("left", state_at(np.zeros(6))).ik(
            [-0.25, -0.12, TABLE + 0.142]
        )
        self.start = self.home.copy()
        self.start[0] += 0.24
        self.sent = []
        self.got = []
        self.future = Future()

    def begin(self, mode):
        def request(folder, tick, rgb, words, release, display):
            self.sent.append((tick, rgb, words))
            return self.future

        def child(release, folder, reply):
            self.got.append(reply)
            return Stub(release, folder)

        self.loop = Scheduler(
            "27b", self.path, mode, "full", submit=request, factory=Stub, commit=child
        )
        self.loop.step(observe(state_at(self.home), present(BASE, "correct", 0)))
        obs = observe(state_at(self.start), BASE)
        self.active = self.loop.step(obs)
        obs["vision"]["cam_head"]["color"][:] = 255
        self.assertTrue(self.loop.revised)

    def ready(self):
        while self.loop.arm is not None:
            self.active = self.loop.step(
                observe(state_at(self.active["left_arm_joint_state"]), BASE)
            )
            self.assertLess(self.loop.tick, 20)
        self.assertIsNone(self.loop.child)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(self.sent[0][1].any())
        self.assertEqual(self.sent[0][2], BASE)

    def test_serial_waits_then_checks(self):
        self.begin("serial")
        self.assertFalse(self.sent)
        self.ready()
        self.assertGreater(self.sent[0][0], 1)
        self.assertFalse(self.got)
        self.future.set_result(dict(words=BASE))
        self.loop.step(observe(state_at(self.home), BASE))
        self.assertEqual(self.got, [dict(words=BASE)])
        self.assertEqual(self.loop.child.words, [BASE])

    def test_early_result_cannot_bypass_withdrawal(self):
        self.begin("overlap")
        self.assertEqual(self.sent[0][0], 1)
        self.future.set_result(dict(words=BASE))
        for _ in range(2):
            self.active = self.loop.step(
                observe(state_at(self.active["left_arm_joint_state"]), BASE)
            )
        self.assertIsNone(self.loop.child)
        self.assertFalse(self.got)

    def test_stop_beats_ready_result(self):
        self.begin("overlap")
        self.ready()
        self.future.set_result(dict(words=BASE))
        self.assertIsNone(self.loop.step(observe(state_at(self.home), STOP)))
        self.assertFalse(self.got)
        self.assertEqual(self.loop.terminal, "stopped")

    def test_late_future_is_discarded(self):
        self.begin("overlap")
        self.assertIsNone(self.loop.step(observe(state_at(self.start), STOP)))
        self.future.set_result(dict(words=BASE))
        self.assertFalse(self.got)
        with self.assertRaises(RuntimeError):
            self.loop.step(observe(state_at(self.home), BASE))

    def test_wrong_request_does_not_move(self):
        self.begin("overlap")
        self.ready()
        self.future.set_result(dict(words="different plan"))
        self.assertIsNone(self.loop.step(observe(state_at(self.home), BASE)))
        self.assertFalse(self.got)

    def test_passive_arm_drift_during_wait(self):
        self.begin("overlap")
        self.ready()
        state = state_at(self.home)
        state["right_arm_joint_state"][1] += 0.06
        self.future.set_result(dict(words=BASE))
        self.assertIsNone(self.loop.step(observe(state, BASE)))
        self.assertFalse(self.got)

    def test_rebind_not_by_letter(self):
        p = dict(
            words="lift blue",
            measurements={"A": dict(hue=121, width=0.04, height=0.04, xy=[0, 0])},
            proposal=dict(operator="H", refs=["A"]),
        )

        def patch(x, hue=120):
            return SimpleNamespace(hue=hue, width=0.04, height=0.04, xy=[x, 0])

        self.assertEqual(
            match(p, p["words"], {"A": patch(0, 45), "G": patch(0.006)}).refs, ("G",)
        )
        for items in (
            {},
            {"A": patch(0.020)},
            {"B": patch(0.009), "A": patch(0.003)},
            {"A": patch(0.0, 60)},
        ):
            with self.subTest(items=items), self.assertRaises(Blocked):
                match(p, p["words"], items)
        with self.assertRaises(Blocked):
            match(p, "other", {"G": patch(0)})

    def test_independent_second_event(self):
        self.assertEqual(present(BASE, "interrupt", 7), BASE)
        self.assertEqual(present(BASE, "interrupt", 8), STOP)
        self.assertEqual(present(BASE, "correct", 8), BASE)
