"""Verify a renumbered visual menu with explicit order and contact obligations."""

from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "tests", "src", "scripts/rua_stream", "scripts/rua_transfer")
]
from test_agent_compose import setup  # noqa: E402
from rua_anchor.binding import decode  # noqa: E402
from rua_options.actions import expand  # noqa: E402
from rua_turns.review import combine  # noqa: E402


def answer(text):
    return dict(
        text=text,
        input_tokens=1,
        output_tokens=1,
        sent=1,
        first=2,
        end=3,
        request_sha256="a" * 64,
        image_sha256="b" * 64,
    )


class Resolve(unittest.TestCase):
    def test_distinguish_path_preference_from_imposed_order(self):
        b = setup()
        a = decode(b, expand(b, "5 EJ", inverse=False))
        for obligation, expected in (
            ("A", "Y"),
            ("B", "N"),
            ("FREE", "Y"),
            ("STOP", "N"),
        ):
            result = combine(b, a, answer("1 EJ"), answer(obligation))
            self.assertEqual(result["text"], expected)
        for other in ("1 -", "2 FJ", "1 EK"):
            self.assertEqual(combine(b, a, answer(other), answer("FREE"))["text"], "N")
        self.assertEqual(combine(b, a, answer("3 EJ"), None)["text"], "N")
        self.assertEqual(combine(b, a, answer("X"), None)["text"], "N")
        with self.assertRaises(AssertionError):
            combine(b, a, answer("1 EJ"), None)


@unittest.skipUnless(find_spec("mujoco"), "Run in the simulation environment")
class TurnTests(unittest.TestCase):
    def episode(self, replies):
        from test_agent_layout import Toy, reply
        from rua_turns.controller import Controller
        from rua_dojo.records import capture
        from verify_rua_turns import check_trace
        from verify_rua_glide import replay

        script = iter(replies)
        with (
            TemporaryDirectory() as name,
            patch(
                "rua_stream.decide.complete",
                side_effect=lambda body, model: reply(next(script), body),
            ) as calls,
        ):
            root = Path(name)
            agent = Controller("27b", root)
            toy = Toy(False)
            for _ in range(700):
                obs = toy.sample()
                obs["instruction"] = (
                    "Swap these two blocks. Press the button only after the exchange."
                )
                action = agent.step(obs)
                if action is None:
                    break
                toy.step(action)
            self.assertEqual(calls.call_count, len(replies))
            self.assertNotEqual(
                calls.call_args_list[1].args[0], calls.call_args_list[2].args[0]
            )
            rows = capture(root / "policy.jsonl")
            q = check_trace(rows, model="27b")
            replay(root, "27b", rows, turns=True)
            return rows, q

    def test_independent_renumbering_full_replay(self):
        from verify_rua_turns import check_trace

        rows, q = self.episode(["G", "5 FJ", "1 FJ", "No"])
        self.assertTrue(q["claim"])
        self.assertEqual(q["calls"], 4)
        self.assertEqual(q["detail"]["seen"], 1)
        self.assertEqual(q["detail"]["constraint"], "FREE")
        for key in ("destination", "scope", "choice", "key", "timing"):
            bad = deepcopy(rows)
            events = {e["event"]: e for r in bad for e in r["events"]}
            approval = events["approval"]["response"]
            if key == "destination":
                approval["readback"] = "STOP"
            elif key == "scope":
                approval["order"]["scope"]["text"] = "Yes"
            elif key == "choice":
                events["decision"]["response"]["choice"] = "6 FJ"
            elif key == "key":
                approval["panel"]["text"] = "1 EJ"
            elif key == "timing":
                approval["order"]["scope"]["end"] = 0
            with self.assertRaises(AssertionError):
                check_trace(bad, model="27b")

    def test_refuse_order_or_confirmation_disagreement(self):
        for replies in (["G", "5 EJ", "1 FJ", "No"], ["G", "5 FJ", "1 FJ", "Yes", "B"]):
            _, q = self.episode(replies)
            self.assertFalse(q["claim"])
            self.assertEqual(q["detail"]["moved"], 0)
            self.assertEqual(q["detail"]["pressed"], 0)
