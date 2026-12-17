"""Local simulation contracts and malformed proposal tests. Does not launch a model."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "scripts/rua_compact",
        "scripts/rua_dynamics",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "src",
    )
]

from appearance import conflict  # noqa: E402
from choose import equivalent, parse as program  # noqa: E402
from control import BUTTONS, button, limit, route  # noqa: E402
from decide import Input, parse  # noqa: E402
from execute import rebind  # noqa: E402
from fixtures import preface, scenarios  # noqa: E402
from history import packet  # noqa: E402
from observe import measure  # noqa: E402
from sensing import Patch, View  # noqa: E402
from servo import Refusal  # noqa: E402
from world import HI, HOME, LO, World  # noqa: E402


class Contracts(unittest.TestCase):
    def test_grammar(self):
        self.assertEqual(parse("CD", "brief"), "CD")
        self.assertEqual(parse('{"tray":"A"}', "json", True), "HA")
        self.assertEqual(parse("X", "brief", True), "XX")
        self.assertEqual(parse('{"pick":"X","tray":"X"}', "json"), "XX")
        for s in ("AX", "XA", "ZB", "A", "AC\n", "A; print('hello')"):
            with self.assertRaises(ValueError):
                parse(s, "brief")
        for s in (
            '{"pick":"AB","tray":""}',
            '{"pick":"C","tray":"X"}',
            '{"tray":1,"pick":"A"}',
        ):
            with self.assertRaises(ValueError):
                parse(s, "json")
        labels = {"A1": "B1", "B1": "D1", "C1": "C1"}
        self.assertEqual(program("A1,B1>C1", labels), ("B1", "D1", "C1"))
        self.assertTrue(equivalent(("B1", "D1", "C1"), ("D1", "B1", "C1")))
        self.assertFalse(equivalent(("B1", "D1", "C1"), ("D1", "C1", "B1")))
        for s in ("A1>A1", "A1,A1>C1", "A1,B1,C1>C1", "A2>C1", "C1>A1;exec()"):
            with self.assertRaises(ValueError):
                program(s, labels)

    def test_ambiguous_and_stale_reference(self):
        patch = Patch(
            np.array([0.01, 0.03]), 0.06, 0.05, 0.04, 0.0, (0, 0, 40, 40), False
        )
        self.assertEqual(rebind(patch, View(None, 0, {"K2": patch})), "K2")
        for patches in (
            {},
            {"L3": replace(patch, xy=patch.xy + 0.04)},
            {"A1": patch, "B1": patch},
        ):
            with self.assertRaises(Refusal):
                rebind(patch, View(None, 0, patches))

    def test_local_controls_bounded(self):
        for key in BUTTONS:
            for start in (LO, HOME, HI):
                target = button(start, key)
                self.assertTrue(np.all(target <= HI) and np.all(target >= LO))
        with self.assertRaises(ValueError):
            limit(np.array(HOME), np.full(7, np.nan))
        with self.assertRaises(ValueError):
            button(HOME, "unknown")

    def test_counterfactual_video(self):
        pair = [c for c in scenarios("development") if c.family == "order"][:2]
        payloads = []
        for c in pair:
            shots = []
            with World(c.layout) as w:
                for tick in range(13):
                    preface(c, w)
                    shots.append(measure(tick, tick * 50_000_000, w.view()))
                    w.step(HOME)
            q = Input(0, (c.instruction,), shots[0], shots[-1])
            packets = {
                k: packet(q, shots, "4b", k) for k in ("endpoints", "clip", "tracks")
            }
            self.assertEqual(len(packets["clip"][1]), 13)
            self.assertEqual(len(packets["tracks"][1]), 2)
            payloads.append(packets)
            with self.assertRaises(ValueError):
                packet(q, shots[1:], "4b", "clip")
        a, b = payloads
        self.assertEqual(a["endpoints"], b["endpoints"])
        self.assertNotEqual(a["clip"][1], b["clip"][1])
        self.assertEqual(a["tracks"][1], b["tracks"][1])
        self.assertNotEqual(a["tracks"][2], b["tracks"][2])

    def test_color_checks_are_vetoes(self):
        c = next(iter(scenarios("development")))
        with World(c.layout) as w:
            s = measure(0, 0, w.view())
        item = next(k for k, o in s.regions.items() if o.kind == "piece")
        tray = next(k for k, o in s.regions.items() if o.kind == "tray")
        wrong = Input(0, ("Put the white piece in the tray.",), None, s)
        self.assertIsNotNone(conflict(wrong, item + tray))
        self.assertIsNone(conflict(wrong, "XX"))
        self.assertIsNone(
            conflict(
                replace(wrong, instruction=("Move a piece into a tray.",)), item + tray
            )
        )
        with self.assertRaises(ValueError):
            route(s, tray, item)


if __name__ == "__main__":
    unittest.main()
