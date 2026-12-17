"""A late voice event cannot change the most recently issued target."""

from importlib.util import find_spec
from pathlib import Path
import sys
from threading import Lock
from types import SimpleNamespace as Obj
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from rua_latch.commit import Latch  # noqa: E402


class InterruptionTests(unittest.TestCase):
    def test_response_arrived_between_poll_and_send(self):
        x, y = [0] * 7, [0.15] * 7
        channel = Obj(lock=Lock(), error=None, inbox=[("onset", "", 50)])
        for mode in ("poll", "commit"):
            gate = Latch(mode)
            stamp, late, frame = gate.issue(channel, False, x, y)
            self.assertGreater(stamp, 50)
            self.assertTrue(late)
            self.assertEqual(frame, x if mode == "commit" else y)
            self.assertEqual(gate.select(True, False, frame, [0.3] * 7), frame)
            self.assertEqual(gate.select(False, False, frame, [0.2] * 7), frame)
            self.assertFalse(channel.lock.locked())

    def test_no_synthetic_or_partial_detection(self):
        c = Obj(lock=Lock(), error=None, inbox=[("partial", "暂停", 20)])
        gate = Latch("commit")
        sent = gate.issue(c, False, [0] * 7, [1] * 7)
        self.assertEqual(sent[1:], (False, [1] * 7))
        c.error = RuntimeError("decoder")
        with self.assertRaises(RuntimeError):
            gate.issue(c, False, [0] * 7, [1] * 7)
        self.assertFalse(c.lock.locked())

    @unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
    def test_clock_components_are_paired_only_on_success(self):
        from analyze_rua_interruptions import pair, parts

        def row(key, passed, moment):
            w = (
                parts(0, dict(sent=3, first=4, end=5), moment * 1000000)
                if passed
                else None
            )
            return dict(id=["test", key], kind="slide", passed=passed, waits=w)

        pairs = [
            dict(a=row(0, True, 33), b=row(0, True, 12)),
            dict(a=row(1, True, 45), b=row(1, False, 0)),
        ]
        scores = pair(pairs, "a", "b")
        self.assertEqual(
            (scores["both"], scores["earlier"], scores["median_ms"]), (1, 1, 21.0)
        )
        self.assertEqual(scores["lost"], [["test", 1]])
        with self.assertRaises(ValueError):
            parts(1, dict(sent=2, first=4, end=10), 9)
        pairs[0]["a"]["id"] = ["test", 1]
        with self.assertRaises(ValueError):
            pair(pairs, "a", "b")
