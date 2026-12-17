"""Original-site binding, order intersection and bounded visibility recovery."""

from copy import deepcopy
from importlib.util import find_spec
from itertools import permutations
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
from test_agent_compose import setup, proposal  # noqa: E402
from rua_anchor.binding import anchors, decode, reconcile  # noqa: E402
from rua_anchor import menu  # noqa: E402


def forward(kind="NONE", order="FREE"):
    return proposal(kind, order, "A->B, B->A")


def inverse(kind="NONE", order="FREE"):
    return proposal(kind, order, "At A=B, At B=A, At 2=-")


class Grounding(unittest.TestCase):
    def test_each_exchange_and_nonexchange_by_position(self):
        for initial in permutations(range(3), 2):
            b = setup(initial)
            labels = anchors(b)
            vacant = list(labels)[-1]
            for desired in permutations(range(3), 2):
                if initial == desired:
                    continue
                key = {v: k for k, v in labels.items()}
                end = dict(zip(desired, "AB", strict=True))
                obj = f"A->{key[desired[0]]}, B->{key[desired[1]]}"
                reading = ", ".join(
                    f"At {k}={end.get(i, '-')}" for k, i in labels.items()
                )
                plan = decode(b, proposal("FINAL J", positions=obj))
                merged, why = reconcile(b, plan, proposal("FINAL J", positions=reading))
                self.assertIsNone(why)
                self.assertEqual(merged.positions, desired)
                self.assertEqual(merged.confirmations, (len(plan.moves) - 1,))
                self.assertEqual(int(vacant) - 1, 3 - sum(initial))

    def test_one_explicit_order_is_binding_in_both_directions(self):
        b = setup()
        for order in ("A2 B1 A3", "B2 A3 B1"):
            for first, second in [(order, "FREE"), ("FREE", order), (order, order)]:
                plan, why = reconcile(
                    b, decode(b, forward(order=first)), inverse(order=second)
                )
                self.assertIsNone(why)
                self.assertTrue(plan.ordered)
                self.assertEqual(plan.moves[0].item, ord(order[0]) - 65)
        plan = decode(b, forward(order="A2 B1 A3"))
        for second in (
            inverse(order="B2 A3 B1"),
            inverse("EACH J"),
            "STOP",
            inverse() + "\n",
        ):
            merged, why = reconcile(b, plan, second)
            self.assertIsNone(merged)
            self.assertIsNotNone(why)

    def test_no_detours_implied_by_free(self):
        b = setup((0, 1), 4)
        plan = decode(b, proposal("NONE", "A4 A3", "A->3, B->B"))
        answer = proposal("NONE", "FREE", "At A=-, At B=B, At 3=A, At 4=-")
        self.assertEqual(
            reconcile(b, plan, answer), (None, "Unconfirmed additional transfers")
        )
        for text in ("", "STOP", "A->X, B->A", "A->B, B->B", "A->1, B->A"):
            with self.assertRaises(ValueError):
                decode(b, proposal("NONE", positions=text))

    def test_no_suggestion_or_unobservable_request_in_readback(self):
        b = setup()
        body = menu.request(b, "Leave the right block alone.", "27b")
        self.assertNotIn("A->B", str(body))
        self.assertNotIn("image_url", str(body))
        self.assertNotIn("swap_blocks", str(body))
        self.assertIn("from left to right: A, 2, B", str(body))
        b.switches = {}
        self.assertNotIn('"FINAL "', menu.grammar(b, inverse=True))


@unittest.skipUnless(find_spec("mujoco"), "Controller environment required")
class Visibility(unittest.TestCase):
    def test_observe_without_contact_or_drift(self):
        from test_agent_layout import Toy, reply
        from rua_dojo.records import capture
        from rua_dojo.arm import Blocked
        from rua_anchor.controller import Controller
        from rua_layout import board
        from verify_rua_anchor import check_trace, checks
        from verify_rua_glide import replay

        for failure, count, expected in (
            ("Cannot reidentify a physical pad", 1, 2),
            ("Cannot reidentify a physical pad", 5, 4),
            ("Measured occupancy disagrees with transfer", 1, 0),
        ):
            original = board.verify
            seen = 0

            def verify(*args):
                nonlocal seen
                seen += 1
                if seen <= count:
                    raise Blocked(failure)
                return original(*args)

            with (
                TemporaryDirectory() as tmp,
                patch(
                    "rua_stream.decide.complete",
                    side_effect=lambda body, model: reply(
                        inverse("FINAL J", "B2 A3 B1"), body
                    ),
                ),
                patch.object(board, "verify", side_effect=verify),
            ):
                path = Path(tmp)
                agent = Controller(
                    "27b",
                    path,
                    select=lambda *a: reply("G", *menu.packet(*a)),
                    assign=lambda *a: reply(forward("FINAL J"), *menu.goal_packet(*a)),
                )
                plant = Toy(False)
                for _ in range(700):
                    obs = plant.sample()
                    obs["instruction"] = (
                        "Swap the blocks, right first. Confirm only at the end."
                    )
                    action = agent.step(obs)
                    if action is None:
                        break
                    plant.step(action)
                rows = capture(path / "policy.jsonl")
                q = check_trace(rows, model="27b")
                self.assertEqual(q["detail"]["waits"], expected)
                self.assertEqual(q["claim"], expected == 2)
                self.assertEqual(q["detail"]["pressed"], int(expected == 2))
                self.assertEqual(q["detail"]["recovered"], int(expected == 2))
                seen = 0
                replay(path, "27b", rows, anchor=True)
                if expected:
                    changed = deepcopy(rows)
                    wait = next(r for r in changed if r["phase"] == "reobserve")
                    wait["action"]["left_arm_joint_state"][0] += 0.01
                    with self.assertRaises(AssertionError):
                        checks(changed)
