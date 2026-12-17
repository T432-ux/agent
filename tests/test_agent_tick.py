"""Check publication, servo hold and distinct scheduling effects."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "scripts/rua_voice",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts",
        "src",
    )
]


@unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
class DeviceTests(unittest.TestCase):
    def setUp(self):
        from rua_tick.servo import Servo

        self.old = [0.05, 0.04, 0.155, 0.0, 0.0, 0.0, 0.019]
        self.obs = [0.039, 0.049, 0.161, 0.1, 0.1, 0.1, 0.03]
        self.next = [0.06, 0.05, 0.14, 0.0, 0.0, 0.0, 0.019]
        self.gate = Servo

    def test_proposal_between_detection_and_next_frame(self):
        msg = dict(frame=0, hold=False, proposal=self.next)
        for mode in ("frame", "tick", "capture"):
            gate = self.gate(mode, self.old)
            self.assertEqual(gate.apply(None, False, self.obs), self.old)
            sent = gate.apply(msg, True, self.obs)
            expected = {
                "frame": self.next,
                "tick": self.old,
                "capture": self.obs[:2] + self.old[2:],
            }
            self.assertEqual(sent, expected[mode])
            self.assertEqual(gate.held, mode != "frame")
            gate.apply(dict(frame=1, hold=True, proposal=self.next), True, self.obs)
            self.assertTrue(gate.held)
            self.assertEqual(
                gate.apply(
                    dict(frame=2, hold=False, proposal=self.old), False, self.next
                ),
                sent,
            )

    def test_retain_grasp_and_bound_the_adjustment(self):
        gate = self.gate("capture", self.old)
        q = [-0.25, 0.19, 0.2, 0.2, 0.1, 0.2, 0.04]
        out = gate.apply(None, True, q)
        self.assertEqual(out[2:], self.old[2:])
        self.assertAlmostEqual(out[0], self.old[0] - 0.014)
        self.assertAlmostEqual(out[1], self.old[1] + 0.014)
        out[0] = 0.21
        self.assertNotEqual(out, gate.apply(None, False, q))

    def test_rejected_before_motion(self):
        gate = self.gate("frame", self.old)
        msg = dict(frame=1, hold=False, proposal=self.next)
        gate.apply(msg, False, self.obs)
        with self.assertRaises(ValueError):
            gate.apply(dict(msg, frame=0), False, self.obs)
        for values in (
            self.next[:-1],
            [float("nan"), *self.next[1:]],
            [1.0, *self.next[1:]],
        ):
            with self.assertRaises(ValueError):
                gate.apply(dict(msg, proposal=values), False, self.obs)
        with self.assertRaises(ValueError):
            self.gate("clock", self.old)

    def test_groups(self):
        import run_rua_tick as exp
        from collections import Counter

        batch = exp.schedule("held")
        self.assertEqual(len(batch), 70)
        self.assertEqual(sum(v["quiet"] for v in batch), 10)
        live = [v for v in batch if not v["quiet"]]
        self.assertEqual(Counter(x["stall"] for x in live), {0: 20, 120: 20, 300: 20})
        self.assertEqual(Counter(x["offset"] for x in live), {0: 30, 25: 30})
        self.assertTrue(all(set(row["order"]) == set(exp.MODES) for row in batch))
