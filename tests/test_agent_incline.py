"""Camera-only selection, execution bounds and audit for slanted placement."""

from importlib.util import find_spec
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))


@unittest.skipUnless(find_spec("mujoco"), "Independent simulation environment")
class InclineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import run_rua_incline as run
        import numpy as np
        from rua_incline import geometry, scan
        from catalog import Feature

        cls.api = run
        cls.np = np
        cls.scan = scan
        cls.geo = geometry
        cls.part = Feature("stem", (0.0, 0.0), 0.18, 0.0, 0.021, 0.020, 0.0)
        cls.platform = Feature("plane", (0.26, 0.0), 0.18, 0.18, 0.22, 0.21, 0.0)
        cls.shape = geometry.Shaft((0.0, 0.0), 0.02, 0.18, 0.010, 0.149)

    def test_ordering_and_complete_sampling(self):
        s = self.api.survey
        self.assertEqual(len(set(s.panels("paired"))), 16)
        self.assertEqual(len(set(s.panels("mixed"))), 130)
        self.assertFalse(set(s.panels("mixed")).intersection(s.panels("paired")))
        sample = self.api.read(s.HERE / "pilot-observations.json")
        self.assertEqual(len(sample["eligible"]), 1)
        self.assertEqual(len(self.api.schedule(sample)), 2)
        batch = self.api.schedule(self.api.read(s.HERE / "paired-observations.json"))
        self.assertEqual(len(batch), 16)
        self.assertEqual(len({tuple(t["order"]) for t in batch}), 6)

    def test_fit_plane_and_reject_flat_or_sparse(self):
        np = self.np
        a, b = np.mgrid[-0.14:0.14:48j, -0.09:0.09:40j].reshape(2, -1)
        p = np.c_[a, b * np.sqrt(0.75), 0.25 + 0.5 * b]
        plane = self.geo.fit(p)
        self.assertAlmostEqual(plane.angle, 30.0, places=3)
        self.assertTrue(np.allclose(plane.foot, [0, -0.09 * np.sqrt(0.75), 0.205]))
        self.assertTrue(np.allclose(plane.normal, [0, -0.5, np.sqrt(0.75)]))
        self.assertIsNone(self.geo.fit(p[:80]))
        self.assertIsNone(self.geo.fit(p * [1, 1, 0]))
        self.assertIsNone(self.geo.fit(p[abs(a) > 0.075]))

    def test_near_release_must_be_continuously_supported(self):
        from servo import Refusal

        np = self.np
        a, b = np.mgrid[0.14:0.38:58j, -0.11:0.11:54j].reshape(2, -1)
        cloud = np.c_[a, b, np.full_like(a, 0.18)]

        def check(second):
            return self.scan.platform(
                self.shape, self.platform, 0.0, (0.0, 0.0), [cloud, second]
            )

        ok = check(cloud)
        self.assertLess(ok.xy[0], self.platform.xy[0])
        self.assertGreater(ok.width, 2 * self.shape.radius)
        with self.assertRaises(Refusal):
            check(cloud[a > 0.20])
        with self.assertRaises(Refusal):
            check(cloud + [0.0, 0.0, 0.02])

    def test_narrow_top_and_wide_body_required(self):
        from servo import Refusal

        np = self.np

        def shape(low, high):
            angle = np.linspace(0, 6.0, 50)
            return np.concatenate(
                [
                    np.c_[r * np.cos(angle), r * np.sin(angle), np.full(50, h)]
                    for r, h in ((low, 0.04), (high, 0.149))
                ]
            )

        self.assertAlmostEqual(
            self.geo.measure_body(shape(0.02, 0.01), 0, self.part).grab, 0.149
        )
        for v in [
            shape(0.021, 0.021),
            shape(0.014, 0.012),
            shape(0.01, 0.02),
            shape(0.02, 0.01)[30:],
        ]:
            with self.assertRaises(Refusal):
                self.geo.measure_body(v, 0, self.part)

    def test_only_place_targets_and_never_move_if_unpaired(self):
        from dataclasses import replace
        from types import SimpleNamespace
        from rua_incline.menu import menu
        from rua_incline.transport import dispatch
        from servo import Refusal

        items = {
            "P": self.platform,
            "X": self.part,
            "Q": replace(self.platform, form="incline"),
        }
        choices = menu(items, 0)
        self.assertEqual(choices["place"], (["X"], ["P", "Q"]))
        for label, args in choices.items():
            if label != "place":
                self.assertFalse(any("Q" in group for group in args))
        scene = SimpleNamespace(items=items)
        for sequence in [["GXQ", "GXP"], ["GQX"], ["GXQ"]]:
            with self.assertRaises(Refusal):
                dispatch(
                    "slope",
                    SimpleNamespace(tilted={}),
                    sequence,
                    scene,
                    None,
                    None,
                    None,
                    {},
                )

    def test_postcondition_requires_new_elongated_material_and_vacated_origin(self):
        from rua_incline.transport import evidence

        np = self.np
        plane = self.geo.Slope(
            (0.28, 0.0, 0.28),
            (0.0, -0.5, np.sqrt(0.75)),
            (0.0, np.sqrt(0.75), 0.5),
            0.28,
            0.20,
            0.001,
            0.97,
        )
        a, b = np.mgrid[0.0:0.16:30j, -0.015:0.015:15j]
        points = (
            plane.foot
            + a[:, :, None] * plane.uphill
            + b[:, :, None] * plane.parallel
            + 0.035 * np.array(plane.normal)
        )
        empty = np.zeros_like(points)

        def check(before, after):
            return evidence(before, after, plane, self.shape, 0.18)["confirmed"]

        self.assertTrue(check(empty, points))
        self.assertFalse(check(points, points))
        self.assertFalse(check(empty, points[:10]))
        points[:3] = [0, 0, 0.18]
        self.assertFalse(check(empty, points))

    def test_malformed_or_stale_approvals_fail(self):
        from rua_incline.audit import evaluate

        public = dict(
            policy=dict(instruction="p", turns=[dict(holds=[0] * 5, outcome={})]),
            views=[dict(view={}, shown=True)],
            requests=[{}],
            ticks=5,
        )
        record = dict(
            public=public,
            arm="desk",
            controls=[
                dict(step=i + 1, phase="select" if i >= 10 else "reset")
                for i in range(15)
            ],
            judge=[dict(step=i, poses={}, native=False) for i in range(16)],
        )
        with self.assertRaises(ValueError):
            evaluate(record, dict(language="p"), "stale", set())
        record["controls"][12]["phase"] = "move"
        with self.assertRaises(ValueError):
            evaluate(record, dict(language="p"), self.api.digest({}), set())
