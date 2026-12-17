"""Public button constraints are independent of the instruction and evaluator."""

from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from rua_palette.controls import (  # noqa: E402
    affordances,
    handle_rank,
    interpret,
    syntax,
)
from verify_rua_affordance import check_buttons  # noqa: E402


def item(shape, height=0.85, *, width=0.03, length=0.07, xy=(0.0, 0.0)):
    return SimpleNamespace(
        form=shape, top=height, width=width, length=length, normal=(1, 0), xy=xy
    )


class Palette(unittest.TestCase):
    def setUp(self):
        self.items = {
            "A": item("pull", 1.1),
            "B": item("pull", 1, xy=(0.13, 0.01)),
            "C": item("pull", 0.9),
            "D": item("plane"),
            "E": item("tab"),
            "F": item("rim"),
        }
        self.menu = affordances(self.items, 0.8)

    def test_order_and_bounds(self):
        self.assertEqual(interpret("open B;inside F B;close B", self.menu), "OB.IFB.CB")
        self.assertEqual(interpret("turn off E", self.menu), "FE")
        self.assertEqual(interpret("X", {}), "X")
        self.assertEqual(syntax({}), 'root ::= "X"\n')
        for bad in (
            "",
            None,
            "turn off D",
            "open A B",
            "place A B",
            "close F",
            "inside F",
            "inside E Q",
            "open A;close A;open C;close C",
            "open A\n",
            "open A;",
            "place e D",
            "turn on E or 1",
            "open a",
            "bin",
        ):
            with self.subTest(answer=bad):
                with self.assertRaises(ValueError):
                    interpret(bad, self.menu)

    def test_no_tool_invention_or_fixed_number_of_drawers(self):
        self.assertEqual(
            handle_rank(self.items["B"], self.items), " (middle, projecting)"
        )
        self.assertEqual(handle_rank(self.items["A"], self.items), " (highest)")
        self.assertEqual(handle_rank(self.items["C"], self.items), " (lowest)")
        self.items["D"] = item("pull", 0.95)
        self.assertEqual(
            handle_rank(self.items["B"], self.items), " (level 2 from top, projecting)"
        )
        self.items["D"] = item("pull", 0.99)
        self.assertEqual(handle_rank(self.items["B"], self.items), "")
        self.items["D"] = item("pull", 0.99, xy=(0.0, 0.2))
        self.assertEqual(
            handle_rank(self.items["B"], self.items), " (middle, projecting)"
        )
        self.assertNotIn("bin", syntax(self.menu))
        self.assertIn('"rim"', syntax(self.menu, ["rim"]))

    def test_only_measured_candidates(self):
        self.assertIn("push", self.menu)
        self.items["F"].top = 0.89
        self.items["E"].width = 0.09
        menu = affordances(self.items, 0.8)
        self.assertNotIn("turn on", menu)
        self.assertNotIn("push", menu)
        self.assertNotIn("E", menu["inside"][0])
        self.assertEqual(affordances({"Q": item("plane")}, 0.8), {})
        self.assertEqual(affordances({"Q": item("rim")}, 0.8), {})

    def test_click_integrity_check(self):
        req = dict(buttons="open A;inside F A", text="OA.IFA")
        obs = dict(items={k: vars(v) for k, v in self.items.items()}, table=0.8)
        p = dict(requests=[req], initial=obs)
        check_buttons(p)
        req["text"] = "OA.IFB"
        with self.assertRaises(AssertionError):
            check_buttons(p)
        req.update(buttons="open D", text="OD")
        with self.assertRaises(ValueError):
            check_buttons(p)
