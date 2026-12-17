"""Camera-only planning, reference validity and independent program scoring."""

from dataclasses import replace
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
src = (
    "src",
    "scripts",
    "scripts/rua_compact",
    "scripts/rua_stream",
    "scripts/rua_transfer",
)
sys.path[:0] = [str(ROOT / part) for part in src]
from choose import equivalent, layout, parse  # noqa: E402
from execute import allocate, clearance, rebind, needs_wrist  # noqa: E402
from sensing import Patch, View  # noqa: E402
from servo import Refusal, plan  # noqa: E402
from verify_rua_compact import selected  # noqa: E402


class Program(unittest.TestCase):
    def setUp(self):
        self.source = Patch(
            np.array([0.1, -0.08]), 0.43, 0.08, 0.04, 0.0, (90, 80, 140, 190), False
        )
        self.receiver = Patch(
            np.array([0.0, 0.27]), 0.52, 0.16, 0.14, 0.0, (319, 118, 448, 320), True
        )
        self.high = np.array([[0.095, 0.002, 0.55]])
        self.view = View(
            SimpleNamespace(points=lambda: self.high),
            0.4,
            {
                "A1": self.source,
                "B1": replace(self.source, xy=np.zeros(2)),
                "C1": self.receiver,
            },
        )
        self.route = plan(
            self.view, dict(source_ref="A1", target_ref="C1", relation="inside")
        )

    def test_orderless_pair_and_variant_mapping(self):
        _, mapping = layout(self.view, 1)
        self.assertEqual(mapping, {"A2": "C1", "B2": "B1", "C2": "A1"})
        a = parse("B2,C2>A2", mapping, "Place both items in the receptacle")
        self.assertTrue(equivalent(a, ("A1", "B1", "C1")))
        self.assertFalse(equivalent(a, ("C1", "A1", "B1")))
        self.assertIsNone(parse("X", mapping, "both"))

    def test_no_partial_or_repeated_selection(self):
        _, mapping = layout(self.view, 0)
        for s in ("A1>C1", "A1,A1>C1", "A1,B1>A1", "D1,A1>C1", "A1,B1>C1\nX", "eval()"):
            with self.subTest(s=s), self.assertRaises(ValueError):
                parse(s, mapping, "put both of these away")

    def test_review_waits_for_independent_agreement(self):
        def answer(text, idx):
            _, mapping = layout(self.view, idx)
            return dict(
                variant=idx,
                mapping=mapping,
                text=text,
                valid=True,
                choice=list(parse(text, mapping)),
                image_sha256="0" * 64,
                request_sha256="0" * 64,
                input_tokens=1,
                output_tokens=4,
                sent=10 * idx + 1,
                first=10 * idx + 2,
                end=10 * idx + 3,
            )

        p = dict(
            instruction="Move one item",
            submitted=0,
            answer=40,
            initial=dict(objects=[dict(ref=k) for k in self.view.patches]),
            requests=[answer("A1>C1", 0), answer("B2>A2", 1), answer("B3>C3", 2)],
        )
        self.assertEqual(selected(p, {"mode": "review"}), ["A1", "C1"])
        p["requests"][2]["mapping"]["B3"] = "B1"
        with self.assertRaises(AssertionError):
            selected(p, {"mode": "review"})

    def test_only_a_stable_receiver_can_touch_image_edge(self):
        self.assertEqual(rebind(self.receiver, self.view, receiving=True), "C1")
        with self.assertRaises(Refusal):
            rebind(self.receiver, self.view)
        for field in (
            dict(box=(309, 118, 448, 320)),
            dict(xy=np.array([0.0, 0.28])),
            dict(clipped=False),
        ):
            with self.subTest(field=field), self.assertRaises(Refusal):
                rebind(replace(self.receiver, **field), self.view, receiving=True)
        with self.assertRaises(Refusal):
            rebind(
                self.source,
                replace(self.view, patches={"A": self.source, "B": self.source}),
            )

    def test_offset_follows_measured_long_axis_without_moving_source(self):
        p = self.source.xy.copy()
        delta = clearance(self.view, self.route)
        self.assertGreater(delta[0], 0)
        self.assertLessEqual(delta[0], self.source.length / 2 - 0.012)
        np.testing.assert_allclose(delta[1:], 0)
        np.testing.assert_allclose(self.source.xy, p)
        self.high[0, 2] = self.source.top
        np.testing.assert_allclose(clearance(self.view, self.route), 0)

    def test_no_grasp_if_both_sides_blocked_or_round(self):
        with self.assertRaises(Refusal):
            clearance(
                self.view, replace(self.route, source=replace(self.source, width=0.075))
            )
        self.high = np.r_[self.high, [[0.107, 0.0, 0.55]]]
        with self.assertRaises(Refusal):
            clearance(self.view, self.route)

    def test_alternate_view_requires_occlusion_and_independent_arrival(self):
        obscured = dict(
            source_footprint_pixels=0, matched_wrist_cells=45, raised_cells=20
        )
        self.assertTrue(needs_wrist(obscured))
        self.assertFalse(needs_wrist(dict(obscured, source_footprint_pixels=20)))
        self.assertFalse(needs_wrist(dict(obscured, matched_wrist_cells=39)))
        self.assertFalse(needs_wrist(dict(obscured, raised_cells=13)))
        self.assertFalse(
            needs_wrist({"supported": False, "reason": "Changed support plane"})
        )

    def test_deposits_share_receiver_but_not_drop_coordinates(self):
        a, b = [allocate(self.route, i, 2) for i in (0, 1)]
        np.testing.assert_allclose(a.waypoints[0], b.waypoints[0])
        center = (a.waypoints[-1] + b.waypoints[-1]) / 2
        np.testing.assert_allclose(center, self.route.waypoints[-1])
        self.assertGreater(
            np.linalg.norm(a.waypoints[-1] - b.waypoints[-1]), self.source.width
        )
        with self.assertRaises(Refusal):
            allocate(self.route, 0, 3)
