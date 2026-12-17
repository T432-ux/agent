"""Geometric, visual and auditing invariants for a shared receiving surface."""

from importlib.util import find_spec
from pathlib import Path
from dataclasses import replace
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@unittest.skipUnless(find_spec("mujoco"), "Independent simulation environment")
class Spacing(unittest.TestCase):
    def setUp(self):
        import run_rua_spacing as run
        import numpy as np
        from rua_spacing import geometry
        from catalog import Scene, Feature
        from servo import Refusal

        self.refusal = Refusal
        self.geo = geometry
        self.np = np
        self.api = run
        tags = {
            k: Feature("cap", xy, 0.15, 0.0, 0.02, 0.02, 0)
            for k, xy in zip("AB", [(0.22, 0.05), (0.1, 0.25)])
        }
        tags["C"] = Feature("plane", (0, 0), 0.04, 0.04, 0.14, 0.14, 0.0)
        self.scene = Scene(0.0, 10, tags)
        self.base = tags["C"]
        a, b = np.mgrid[-0.09:0.09:0.001, -0.09:0.09:0.001].reshape(2, -1)
        floor = np.c_[a, b, np.full_like(a, 0.04)]
        self.cloud = floor[np.hypot(a, b) < 0.085]
        self.shapes = [
            geometry.Shape(tags[k].xy, 0.032, 0.15, (0.034,) * 36) for k in "AB"
        ]

    def test_split_and_trigger(self):
        cases = self.api.schedule("paired")
        self.assertEqual(len(cases), 20)
        self.assertEqual(set(d["index"] for d in cases), set(range(20, 40)))
        self.assertEqual(len({tuple(d["order"]) for d in cases}), 6)
        ok = self.api.motion.applicable
        self.assertTrue(ok(["GAC", "GBC"], self.scene))
        for p in [
            ["GAC"],
            ["GAC", "GAC"],
            ["GAC", "GBA"],
            ["GAC", "IBC"],
            ["GAC", "GBC", "GAE"],
        ]:
            self.assertFalse(ok(p, self.scene))
        self.assertFalse(
            ok(
                ["GAC", "GBC"],
                replace(
                    self.scene,
                    items=dict(self.scene.items, C=replace(self.base, form="rim")),
                ),
            )
        )

    def test_handles_define_the_axis(self):
        np = self.np
        self.assertTrue(np.allclose(self.geo.unit(9), [0.0, 1.0]))
        sides = tuple(0.034 + 0.055 * abs(self.geo.unit(i)[0]) for i in range(36))
        v = [replace(s, extent=sides) for s in self.shapes]
        plan = self.geo.reserve(v, self.base, [self.cloud] * 2)
        self.assertAlmostEqual(abs(plan.normal[1]), 1.0, 6)
        self.assertGreaterEqual(plan.gap, sum(plan.radii) + 0.01)

    def test_lost_view_and_tall_obstacle(self):
        np = self.np
        blocked = np.r_[self.cloud, self.cloud + [0.0, 0.0, 0.045]]
        for other in [self.cloud[:0], blocked]:
            with self.assertRaises(self.refusal):
                self.geo.reserve(self.shapes, self.base, [self.cloud, other])
        plan = self.geo.reserve(self.shapes, self.base, [self.cloud] * 2)
        with self.assertRaises(self.refusal):
            self.geo.refine(plan, self.base, plan.sites[0], [self.cloud, blocked])

    def test_refine_observed_location_or_hold(self):
        np = self.np
        pair = self.geo.reserve(self.shapes, self.base, [self.cloud] * 2)
        first = np.asarray(pair.sites[0]) - 0.012 * np.asarray(pair.normal)
        d = self.geo.refine(pair, self.base, first, [self.cloud] * 2)
        delta = (np.array(first) - d["xy"]) @ pair.normal
        self.assertGreaterEqual(delta, sum(pair.clearance) + 0.00599)
        self.assertNotEqual(tuple(d["xy"]), pair.sites[1])
        with self.assertRaises(self.refusal):
            self.geo.refine(pair, self.base, pair.sites[1], [self.cloud] * 2)

    def test_inconsistent_silhouettes_and_missing_top(self):
        g = self.geo
        q = self.shapes[0]
        for v in [
            replace(q, radius=0.019),
            replace(q, xy=(0.0, 0.1)),
            replace(q, height=0.121),
            replace(q, extent=(0.083,) * 36),
        ]:
            with self.assertRaises(self.refusal):
                g.consistent(q, v)
        with self.assertRaises(self.refusal):
            g.locate(self.cloud, (0.0, 0.0), 0.126)
        xy = g.locate(self.cloud, (0.0, 0.0), 0.04)
        self.assertLess(self.np.linalg.norm(xy), 0.002)

    def test_both_nominal_and_changed_destinations_count(self):
        from rua_spacing.judge import summarize

        valid = {
            k: False
            for k in (
                "native",
                "strict",
                "wrong",
                "false_confirmation",
                "moved",
                "initially",
                "paired",
                "reserved",
                "first",
                "second",
                "feedback",
                "adjusted",
            )
        }
        ok = dict(valid, native=True, strict=True)
        rows = [
            dict(index=1, center=valid, reserve=ok, watch=ok),
            dict(index=3, center=ok, reserve=valid, watch=valid),
        ]
        res = summarize(rows)
        self.assertEqual(res["totals"]["watch"]["strict"], 1)
        self.assertEqual(
            res["differences"]["watch-vs-center"]["strict"], dict(add=[1], lose=[3])
        )
