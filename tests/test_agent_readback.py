"""An independent readback is never a substitute for matching the actual plan."""

import json
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_layout.schedule import parse  # noqa: E402
from rua_readback.occupants import compare, request  # noqa: E402


def board_for(state, keys):
    coords = tuple((i * 0.127, 0.0) for i in range(len(state) + 1))
    return SimpleNamespace(
        state=tuple(int(i) - 1 for i in state),
        switches=dict.fromkeys(keys),
        centres=lambda: coords,
        pads=coords,
    )


def assigned(board, plan):
    return parse(plan, board.state, len(board.pads), board.switches)


class ReadbackTests(unittest.TestCase):
    def setUp(self):
        self.board = board_for("13", "JK")
        self.goal = assigned(self.board, "31J")
        self.answer = "1=B, 2=-, 3=A\nButton: EACH J\nOrder: FREE"

    def test_independent_table_requires_goal_and_cadence(self):
        self.assertIsNone(compare(self.board, self.goal, self.answer))
        for before, after in (
            ("1=B", "1=A"),
            ("1=B", "2=B"),
            ("2=-", "2=B"),
            ("3=A", "3=C"),
            ("EACH J", "FINAL J"),
            ("EACH J", "EACH K"),
            ("EACH J", "NONE"),
            ("Order: FREE", "Order: B1 A2 B3"),
            ("1=B, ", ""),
            ("", "extra"),
        ):
            self.assertIsNotNone(
                compare(self.board, self.goal, self.answer.replace(before, after))
            )
        for bad in ("STOP", None, "X", self.answer + "\n"):
            self.assertIsNotNone(compare(self.board, self.goal, bad))

    def test_order_and_signal_when_a_single_move_is_required(self):
        goal = assigned(self.board, "23K")
        text = "1=-, 2=A, 3=B\nButton: FINAL K\nOrder: A2"
        self.assertIsNone(compare(self.board, goal, text))
        self.assertIsNone(compare(self.board, goal, text.replace("FINAL", "EACH")))
        self.assertIsNotNone(compare(self.board, goal, text.replace("A2", "B2")))
        self.assertIsNotNone(compare(self.board, assigned(self.board, "23-"), text))
        self.assertIsNone(
            compare(
                self.board, assigned(self.board, "23-"), text.replace("FINAL K", "NONE")
            )
        )

    def test_request_has_no_plan_or_category(self):
        msg = request(self.board, "My instruction", "local")
        self.assertEqual(
            msg["messages"][1]["content"],
            "Current occupants: 1=A, 2=-, 3=B\nButtons present: J, K\nUser: My instruction\nFinal occupants:",
        )
        self.assertNotIn("31J", str(msg))
        empty = board_for("21", "")
        self.assertNotIn("[]", request(empty, "word", "local")["grammar"])

    def test_held_out_cases_are_comparable(self):
        # Audit the signed stimuli without importing the process-level CPU launcher.
        path = (
            Path(__file__).resolve().parents[1]
            / "docs/agent-rua/dojo/layout/readback/27b/protocol.json"
        )
        spec = json.loads(path.read_bytes())["design"]
        cut = spec["cutoff"]
        all_cases = [
            (
                board_for([i + 1 for i in row["current"]], row["buttons"]),
                row["words"],
                row["candidates"],
            )
            for row in spec["inputs"]
        ]
        self.assertEqual(cut, 16)
        self.assertEqual(len(all_cases), 40)
        self.assertEqual(
            [
                sum(len(c) for _, _, c in rows)
                for rows in (all_cases[:cut], all_cases[cut:])
            ],
            [36, 56],
        )
        for board, _, cases in all_cases:
            accepted = [t for t, cat in cases if cat == "match"]
            if not accepted:
                continue
            target = assigned(board, accepted[0])
            cells = [f"{i + 1}=-" for i in range(len(board.pads))]
            for j, place in enumerate(target.positions):
                cells[place] = f"{place + 1}={chr(65 + j)}"
            button = "NONE" if target.signal == "-" else f"EACH {target.signal}"
            response = ", ".join(cells) + "\nButton: " + button + "\nOrder: FREE"
            for proposal, category in cases:
                self.assertEqual(
                    compare(board, assigned(board, proposal), response) is None,
                    category == "match",
                )
