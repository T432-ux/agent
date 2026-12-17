"""Tests for early separation decisions and signed image-based estimates."""

from importlib.util import find_spec
from math import pi
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_dojo.arm import Blocked  # noqa: E402
from verify_rua_trim import samples  # noqa: E402
from probe_rua_brake import success, aggregate  # noqa: E402


PHYSICS = find_spec("mujoco") is not None
if PHYSICS:
    from rua_brake.rule import qualifies, adjusted, may_return, offset


@unittest.skipUnless(PHYSICS, "Needs the isolated physics interpreter")
class BrakeTests(unittest.TestCase):
    def test_margin_is_incremental_and_along_heading(self):
        points = np.zeros((7, 3))
        points[2:, 2] = pi / 2
        moved = offset(points, 0.004)
        np.testing.assert_allclose(moved[:2, 0], [0, -0.001])
        np.testing.assert_allclose(
            moved[2:, 1], [-0.002, -0.003, -0.004, -0.004, -0.004]
        )
        self.assertFalse(np.any(points[:, :2]))
        for p, margin in [
            (points[:6], 0),
            (points, -0.003),
            (points, 0.0051),
            (points, np.nan),
            (points * np.nan, 0.002),
        ]:
            with self.assertRaises(Blocked):
                offset(p, margin)

    def test_unreachable_shortening_falls_back_and_failed_return_declines(self):
        s = SimpleNamespace(points=np.zeros((7, 3)), arm=object(), roll=0.2)
        with patch("rua_brake.rule.reach") as reach:
            for count, roll in [(6, 0.4), (4, 0.2)]:
                reach.return_value = (None, count, roll)
                p, changed = adjusted(s, 0.0035)
                self.assertIs(p, s.points)
                self.assertFalse(changed)
            reach.return_value = (None, 6, 0.2)
            self.assertTrue(adjusted(s, 0.0035)[1])
            reach.side_effect = Blocked("test")
            self.assertFalse(adjusted(s, 0.0035)[1])
        with patch("rua_brake.rule.target", side_effect=Blocked("test")):
            self.assertFalse(may_return(s.arm, np.zeros(3), np.zeros(6)))

    def test_visible_edge_and_small_remaining_angle_required(self):
        m = dict(
            status="seen",
            area=200,
            colour=100,
            covered=86,
            cross_mm=12,
            along_mm=-1.2,
            turn=0.11,
        )
        self.assertTrue(qualifies(m, 0.04))
        for theta in (0.076, -0.076, np.nan, np.inf):
            self.assertFalse(qualifies(m, theta))
        for key, value in (
            ("status", "unknown"),
            ("area", 0),
            ("covered", 85),
            ("colour", 99),
            ("cross_mm", 12.01),
            ("along_mm", -1.21),
            ("along_mm", 12.01),
            ("turn", 0.12),
        ):
            self.assertFalse(qualifies(dict(m, **{key: value}), 0))
        for key in set(m) - {"status"}:
            self.assertFalse(qualifies(dict(m, **{key: np.nan}), 0))


class MeasurementTests(unittest.TestCase):
    def test_gap_is_target_minus_object(self):
        signal = dict(event="measure", tick=0)
        proposal = dict(
            event="propose",
            tick=0,
            trim=True,
            path=[[0, 0, pi / 2]],
            residual=[0.001, -0.002, 0],
        )
        second = dict(signal, tick=1, gap=[-0.004, -0.0015])
        result = list(samples([dict(events=[signal, proposal, second])]))
        self.assertEqual(result[0]["along"], 3.5)
        self.assertEqual(result[0]["across"], -3)
        for events in (
            [signal, proposal],
            [proposal, second],
            [signal, proposal, dict(second, tick=0)],
        ):
            with self.assertRaises(ValueError):
                list(samples([dict(events=events)]))

    def test_pass_requires_both_return_and_physical_tolerances(self):
        row = dict(
            status="finished",
            gap_mm=7,
            degrees=-7,
            rise_mm=10,
            reason="",
            events=[],
            steps=4,
            mode="original",
        )
        self.assertTrue(success(row))
        for key, bad in (
            ("status", "stopped"),
            ("gap_mm", 7.01),
            ("degrees", -7.1),
            ("rise_mm", 10.1),
        ):
            self.assertFalse(success(dict(row, **{key: bad})))
        lost = dict(row, mode="image", gap_mm=8)
        stats = aggregate(dict(original=[row], image=[lost]))
        self.assertEqual(stats["image"]["lost"], [0])
        self.assertEqual(stats["image"]["false_confirmation"], 1)
