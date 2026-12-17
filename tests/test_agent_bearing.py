"""The measured trajectory, the choice of event and the scorer are separate."""

from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace as Obj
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
class Bearings(unittest.TestCase):
    def test_final_reference_and_event(self):
        from rua_bearing.control2d import select
        from rua_bearing.judge import discrepancy, physical

        arm = Obj(move=Obj(piece="C", origin="A"), progress=1, program=[1, 2])
        events = [dict(delta=[0.03, 0.04]), dict(delta=[-0.03, -0.04])]
        first = select(arm, "first 15", events, "vector")
        last = select(arm, "last 15", events, "vector")
        self.assertAlmostEqual(first.target((0.01, 0.02))[0], 0.10)
        self.assertAlmostEqual(first.target((0.01, 0.02))[1], 0.14)
        self.assertAlmostEqual(last.target((0.01, 0.02))[0], -0.08)
        self.assertEqual(select(arm, "first 15", events, "axis").heading, (0.0, 1.0))
        measured = physical([0.05, 0.05, 0], [0.08, 0.09, 0.02])
        self.assertEqual(discrepancy(measured, first.heading), 0.0)
        self.assertEqual(discrepancy(measured, last.heading), 180.0)
        self.assertIsNone(physical([0, 0, 0], [0.016, 0, 1]))
        self.assertIsNone(discrepancy(None, first.heading))
        for words in ["stop", "last 7", "last 31", "first 14 last 13", "second 17"]:
            with self.assertRaises(ValueError):
                select(arm, words, events, "vector")
        with self.assertRaises(ValueError):
            select(arm, "last 14", [], "vector")
        arm.progress = 0
        with self.assertRaises(ValueError):
            select(arm, "last 14", events, "vector")

    def test_requires_stable_visible_endpoints(self):
        from rua_bearing.control2d import Trail, project

        def piece(x):
            return Obj(xy=(x, 0.0), length=0.05, width=0.04, z=0.04)

        trail = Trail(piece(0), (0, 0))

        def frame(i, x):
            return Obj(
                tick=i,
                fingerprint=str(i),
                match=lambda _: piece(x) if x is not None else None,
            )

        for i, x in enumerate([0.0, 0.0, 0.0, 0.02, 0.03, None, 0.03, 0.03]):
            trail.add(frame(i, x))
            self.assertFalse(trail.slides)
        trail.add(frame(8, 0.03))
        self.assertEqual(
            trail.slides, [dict(tick=8, delta=[0.03, 0.0], heading=[1.0, 0.0])]
        )
        for i, x in enumerate([0.03, 0.03, 0.0, 0.0, 0.0], 9):
            trail.add(frame(i, x))
        self.assertEqual(len(trail.slides), 2)
        self.assertEqual(trail.slides[-1]["heading"], [-1.0, 0.0])
        with self.assertRaises(ValueError):
            trail.add(frame(15, 0.04))
        for delta in [(0.016, 0.0), (0.08, 0.0), (0.04,), (0.04, float("nan"))]:
            with self.assertRaises(ValueError):
                project(delta, "vector")
        with self.assertRaises(ValueError):
            project((0.03, 0.0), "guess")

    def test_matching_initial_scenes(self):
        from rua_bearing.scenes import groups, order

        batch = groups("novel")
        self.assertEqual(batch, groups("novel"))
        self.assertEqual(len(batch), 12)
        self.assertEqual(len({repr(row[0].case.layout) for row in batch}), 12)
        for row in batch:
            by = {s.variant: s for s in row}
            self.assertEqual(set(by), {"out", "mirror", "reword", "single", "pause"})
            self.assertEqual(len({repr(s.case.layout) for s in row}), 1)
            self.assertEqual(by["out"].case.edit, by["mirror"].case.edit)
            self.assertNotEqual(by["out"].motion, by["mirror"].motion)
            self.assertEqual(by["out"].motion, by["reword"].motion)
            self.assertNotEqual(by["out"].case.edit, by["reword"].case.edit)
            self.assertEqual(len(by["single"].motion), 1)
        self.assertEqual(sum(order(s)[0] == "axis" for row in batch for s in row), 30)
