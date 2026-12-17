"""Toy sensor and kinematic checks, independent of simulator success."""

from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / d)
    for d in ("scripts", "tests", "src", "scripts/rua_stream", "scripts/rua_transfer")
]


@unittest.skipUnless(find_spec("mujoco"), "Independent simulation environment")
class ApprovalTests(unittest.TestCase):
    def run_episode(self, reading):
        from test_agent_layout import Toy, menu, reply
        from rua_dojo.records import capture
        from rua_layout.controller import Controller
        from rua_readback.occupants import review
        from verify_rua_glide import replay
        from verify_rua_readback import check_trace

        with (
            TemporaryDirectory() as name,
            patch(
                "rua_stream.decide.complete",
                side_effect=lambda body, model: dict(
                    reply(reading, body), output_tokens=24
                ),
            ) as inference,
        ):
            path = Path(name)
            controller = Controller(
                "27b",
                path,
                select=lambda *a: reply("G", *menu.packet(*a)),
                assign=lambda *a: reply("31J", *menu.goal_packet(*a)),
                authorize=review,
            )
            plant = Toy(False)
            for _ in range(700):
                command = controller.step(plant.sample())
                if command is None:
                    break
                plant.step(command)
            rows = capture(path / "policy.jsonl")
            stats = check_trace(rows, model="27b")
            replay(path, "27b", rows, readback=True)
            inference.assert_called_once()
            self.assertNotIn("31J", str(inference.call_args.args[0]))
            return rows, stats, plant.slots

    def test_match_then_verify_all_transfers(self):
        from verify_rua_readback import check_trace

        rows, stats, slots = self.run_episode(
            "1=B, 2=-, 3=A\nButton: EACH J\nOrder: FREE"
        )
        self.assertTrue(stats["claim"])
        self.assertEqual(slots, [2, 0])
        self.assertEqual(stats["detail"]["seen"], 3)
        for key, value in (
            ("readback", "STOP"),
            ("rejected", "Different ordering"),
            ("text", "N"),
            ("request_sha256", "0" * 64),
            ("output_tokens", 81),
        ):
            copy = deepcopy(rows)
            q = next(
                e for row in copy for e in row["events"] if e["event"] == "approval"
            )
            q["response"][key] = value
            with self.assertRaises(AssertionError):
                check_trace(copy, model="27b")
        with self.assertRaises(AssertionError):
            check_trace(rows, model="4b")

    def test_final_only_does_not_permit_three_presses(self):
        _, stats, slots = self.run_episode(
            "1=B, 2=-, 3=A\nButton: FINAL J\nOrder: FREE"
        )
        self.assertFalse(stats["claim"])
        self.assertEqual(slots, [0, 2])
        self.assertEqual(stats["detail"]["rejected"], "Different confirmation")
        self.assertEqual(stats["detail"]["moved"], 0)
        self.assertEqual(stats["detail"]["pressed"], 0)
