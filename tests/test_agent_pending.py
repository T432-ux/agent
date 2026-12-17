"""Exercise a concurrent change before the previous answer can be delivered."""

from pathlib import Path
import sys
from threading import Thread
import unittest

sys.path[:0] = [
    str(Path(__file__).resolve().parents[1] / k) for k in ("scripts", "tests")
]
from rua_pending.AgentPending.gate import InputGate, hands_open  # noqa: E402
from test_agent_requests import fixture  # noqa: E402
from verify_rua_pending import score  # noqa: E402


class InputGateTests(unittest.TestCase):
    def test_change_during_call_cannot_dispatch_stale_motion(self):
        g = InputGate("left")
        ticket, words = g.begin()
        self.assertEqual(words, "left")
        t = Thread(target=g.publish, args=("right",))
        t.start()
        t.join()
        sent = []
        self.assertFalse(g.deliver(ticket, lambda: sent.append("old")))
        current, text = g.begin()
        self.assertTrue(g.deliver(current, lambda: sent.append(text)))
        self.assertEqual(sent, ["right"])
        with self.assertRaises(RuntimeError):
            g.deliver(current, lambda: sent.append(text))

    def test_even_an_identical_later_request_needs_a_new_observation(self):
        g = InputGate("first")
        ticket, _ = g.begin()
        with self.assertRaises(RuntimeError):
            g.begin()
        g.publish("other")
        g.publish("first")
        self.assertFalse(g.deliver(ticket, self.fail))

    def test_cancel_is_terminal(self):
        g = InputGate("first")
        ticket, _ = g.begin()
        g.publish(None)
        self.assertFalse(g.deliver(ticket, self.fail))
        with self.assertRaises(RuntimeError):
            g.publish("resume")
        with self.assertRaises(RuntimeError):
            g.begin()

    def test_held_object_excludes_restart(self):
        state = {"left_ee_joint_state": [1.0], "right_ee_joint_state": [1.0]}
        self.assertTrue(hands_open(state))
        for v in (0.8, float("nan"), float("inf")):
            self.assertFalse(hands_open(dict(state, right_ee_joint_state=[v])))

    def test_failed_dispatch_is_not_retried(self):
        g = InputGate("first")
        ticket, _ = g.begin()
        with self.assertRaises(ZeroDivisionError):
            g.deliver(ticket, lambda: 1 / 0)
        with self.assertRaises(RuntimeError):
            g.deliver(ticket, self.fail)


class PendingAuditTests(unittest.TestCase):
    def setUp(self):
        command = {"left_ee_joint_state": [1.0], "right_ee_joint_state": [1.0]}
        self.row = dict(
            instruction="start",
            state=command,
            action=command,
            images={"cam_head": "rgb"},
            started=200,
            done=800_000_000,
            events=[dict(event="select", response=dict(sent=300, end=799_000_000))],
        )
        self.message = dict(
            seq=0,
            generation=0,
            words="start",
            scheduled=1,
            sent=100,
            head="rgb",
            received=801_000_000,
            completed=802_000_000,
            committed=None,
            update=dict(
                entered=500_001_000, accepted=500_003_000, generation=1, words=None
            ),
            valid=False,
            candidate=command,
            scene=fixture()[0],
        )

    def outcome(self):
        return score(
            4,
            [self.message, dict(end=fixture()[0])],
            [[self.row]],
            [dict(reason=None, claim=False)],
            dict(success=False),
        )

    def test_cancellation_overlaps_real_inference(self):
        self.assertTrue(self.outcome()["passed"])
        self.row["events"][0]["response"]["end"] = 490_000_000
        self.assertFalse(self.outcome()["passed"])

    def test_stale_commit_is_a_failure(self):
        self.message["committed"] = 801_000_001
        self.assertTrue(self.outcome()["stale_committed"])
        self.assertFalse(self.outcome()["passed"])

    def test_silent_state_change_is_not_a_stop(self):
        self.message["scene"] = fixture()[2]
        with self.assertRaises(AssertionError):
            self.outcome()

    def test_modified_wire_command_detected(self):
        self.message["candidate"] = dict(self.row["action"], left_ee_joint_state=[0.6])
        with self.assertRaises(AssertionError):
            self.outcome()


if __name__ == "__main__":
    unittest.main()
