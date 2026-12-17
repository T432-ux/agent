"""Program, replay and interruption checks. Toy observations are not simulator scores."""

from copy import deepcopy
from importlib.util import find_spec
from itertools import permutations
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in ("scripts", "tests", "src", "scripts/rua_stream", "scripts/rua_transfer")
]
from rua_compose.program import compare, compile_plan  # noqa: E402
from rua_compose import menu  # noqa: E402


def setup(state=(0, 2), n=3):
    return SimpleNamespace(
        state=state,
        pads=tuple(range(n)),
        switches={"J": None, "K": None},
        centres=lambda: [(i * 0.12, 0.1) for i in range(n)],
    )


def proposal(mode, order="FREE", positions="A=3, B=1"):
    return f"{positions}\nButton: {mode}\nOrder: {order}"


def reading(mode, order="FREE"):
    return proposal(mode, order, "1=B, 2=-, 3=A")


class ProgramTests(unittest.TestCase):
    def test_frequency_and_order_are_constraints(self):
        board = setup()
        for kind, expected in (("EACH J", (0, 1, 2)), ("NONE", ()), ("FINAL J", (2,))):
            for order in ("FREE", "A2 B1 A3", "B2 A3 B1"):
                p = compile_plan(board, proposal(kind, order))
                self.assertEqual(p.confirmations, expected)
                self.assertIsNone(compare(board, p, reading(kind, order)))
                if order != "FREE":
                    self.assertEqual(p.moves[0].item, ord(order[0]) - 65)
                for other in ("NONE", "EACH J", "FINAL J", "EACH K"):
                    if other != kind:
                        self.assertIsNotNone(compare(board, p, reading(other, order)))
                bad = "B2 A3 B1" if order == "A2 B1 A3" else "A2 B1 A3"
                self.assertIsNotNone(compare(board, p, reading(kind, bad)))
                self.assertIsNotNone(compare(board, p, "STOP"))

    def test_checked_permutations_across_board_sizes(self):
        for n in range(2, 6):
            state = tuple(range(n - 1))
            board = setup(state, n)
            for goal in permutations(range(n), len(state)):
                if goal == state:
                    continue
                objects = ", ".join(
                    f"{chr(i + 65)}={pos + 1}" for i, pos in enumerate(goal)
                )
                pads = ", ".join(
                    f"{i + 1}={chr(65 + goal.index(i)) if i in goal else '-'}"
                    for i in range(n)
                )
                p = compile_plan(board, proposal("FINAL K", positions=objects))
                self.assertIsNone(
                    compare(board, p, proposal("FINAL K", positions=pads))
                )
                at = state
                for move in p.moves:
                    self.assertNotIn(move.destination, at)
                    at = move.apply(at)
                self.assertEqual(at, goal)
                self.assertEqual(p.confirmations, (len(p.moves) - 1,))

    def test_no_unmentioned_or_infeasible_actions(self):
        board = setup()
        for order in ("A3 B1", "C2", "B2 A3", "B2 B3 B2 A3 B1", "A1", "A2 A4", "FREE "):
            with self.assertRaises(ValueError):
                compile_plan(board, proposal("NONE", order))
        for text in [
            "X",
            "STOP",
            None,
            proposal("EACH Z"),
            proposal("FINAL"),
            proposal("NONE J"),
            proposal("NONE", positions="A=1, B=3"),
            proposal("NONE", positions="A=3, B=3"),
            proposal("NONE", positions="A=2, A=3"),
            proposal("NONE") + "\nPress J again",
        ]:
            with self.assertRaises(ValueError):
                compile_plan(board, text)
        p = compile_plan(board, proposal("EACH J"))
        for fake in ("1=B, 2=-, 3=B", "1=-, 2=B, 3=A", "3=A, 2=-, 1=B"):
            self.assertIsNotNone(compare(board, p, proposal("EACH J", positions=fake)))


@unittest.skipUnless(find_spec("mujoco"), "Run in the controller environment")
class ExecutionTests(unittest.TestCase):
    def run_episode(self, kind, order, *, drop=False, reject=False, interrupt=False):
        from test_agent_layout import Toy, reply
        from rua_dojo.records import capture
        from rua_compose.controller import Controller
        from verify_rua_compose import check_trace
        from verify_rua_glide import replay

        with (
            TemporaryDirectory() as tmp,
            patch(
                "rua_stream.decide.complete",
                side_effect=lambda body, model: dict(
                    reply("STOP" if reject else reading(kind, order), body),
                    output_tokens=21,
                ),
            ) as inference,
        ):
            path = Path(tmp)
            agent = Controller(
                "27b",
                path,
                select=lambda *a: reply("G", *menu.packet(*a)),
                assign=lambda *a: dict(
                    reply(proposal(kind, order), *menu.goal_packet(*a)),
                    output_tokens=20,
                ),
            )
            plant = Toy(drop)
            for _ in range(700):
                obs = plant.sample()
                obs["instruction"] = "Arrange the blocks. " + kind + " " + order
                if interrupt and plant.slots != [0, 2]:
                    obs["instruction"] = "Stop immediately"
                command = agent.step(obs)
                if command is None:
                    break
                plant.step(command)
            rows = capture(path / "policy.jsonl")
            inference.assert_called_once()
            self.assertNotIn("A=3", str(inference.call_args.args[0]))
            replay(path, "27b", rows, compose=True)
            return (
                rows,
                None if interrupt else check_trace(rows, model="27b"),
                plant.slots,
            )

    def test_explicit_order_and_single_final_press(self):
        from verify_rua_compose import check_trace

        rows, result, final = self.run_episode("FINAL J", "B2 A3 B1")
        self.assertTrue(result["claim"])
        self.assertEqual(final, [2, 0])
        self.assertEqual(result["detail"]["seen"], 1)
        self.assertEqual(result["detail"]["confirmations"], [2])
        for name, field, bad in [
            ("assignment", "confirmations", [0, 1, 2]),
            ("acknowledge", "turn", 1),
            ("arranged", "confirmations", []),
            ("button_returned", "source", "wrist_and_retreat"),
            ("released", "exposed", True),
            ("transfer", "source", 0),
        ]:
            mutated = deepcopy(rows)
            event = next(e for r in mutated for e in r["events"] if e["event"] == name)
            event[field] = bad
            with self.assertRaises(AssertionError):
                check_trace(mutated, model="27b")

    def test_no_confirmation_and_each(self):
        for kind, expected in (("NONE", 0), ("EACH J", 3)):
            _, result, final = self.run_episode(kind, "FREE")
            self.assertTrue(result["claim"])
            self.assertEqual(final, [2, 0])
            self.assertEqual(result["detail"]["seen"], expected)

    def test_stop_on_rejection_loss_or_interrupt(self):
        for changes in (dict(drop=True), dict(reject=True), dict(interrupt=True)):
            rows, result, _ = self.run_episode("EACH J", "FREE", **changes)
            self.assertEqual(rows[-1]["terminal"], "stopped")
            self.assertIsNone(rows[-1]["action"])
            self.assertFalse(
                any(e["event"] == "acknowledge" for r in rows for e in r["events"])
            )
            if result is None:
                self.assertEqual(
                    rows[-1]["events"][-1]["reason"], "Instruction changed"
                )
                self.assertNotEqual(rows[-1]["instruction"], rows[-2]["instruction"])
            else:
                self.assertFalse(result["claim"])
                self.assertEqual(result["detail"]["moved"], int("drop" in changes))
