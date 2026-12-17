"""Unit checks of measured part proposals and temporal checks, without LIBERO assets."""

from dataclasses import replace
import math
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / k)
    for k in (
        "src",
        "scripts",
        "scripts/rua_transfer",
        "scripts/rua_viewpoint",
        "scripts/rua_compact",
        "scripts/rua_stream",
    )
]
from rua_pockets import panel, regions  # noqa: E402
from rua_pockets.act import revalidate  # noqa: E402
from servo import Refusal  # noqa: E402
from verify_rua_pockets import heading, order  # noqa: E402


class TestPockets(unittest.TestCase):
    def setUp(self):
        self.body = regions.Extent((0.0, 0.0), (0.24, 0.23), 0.7, 0.85, 10)
        self.slot = regions.Pocket((0.0, 0.0), 0.1, 0.05, math.pi / 2, 0.84, 0.71, 25)

    def test_motion_requires_new_unique_geometry(self):
        new = replace(self.slot, step=28, center=(0.002, -0.002))
        self.assertIs(revalidate(self.slot, {"D": new}), new)
        for invalid in (
            {},
            {"A": self.slot},
            {"A": replace(new, step=24)},
            {"C": new, "E": new},
            {"B": replace(new, center=(0.009, 0.0))},
            {"Z": replace(new, floor=0.76)},
            {"D": replace(new, length=0.079)},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(Refusal):
                revalidate(self.slot, invalid)

    def test_direction_uses_centres_and_excludes_ties(self):
        locations = {
            "F": (-0.08, 0.0),
            "B": (0.08, 0.0),
            "A": (0.0, 0.1),
            "Z": (0.0, -0.1),
        }
        areas = {k: replace(self.slot, center=c) for k, c in locations.items()}
        expected = {"F": "BACK", "B": "FRONT", "A": "RIGHT", "Z": "LEFT"}
        self.assertEqual(panel.directions(areas), expected)
        self.assertEqual(heading({k: p.dump() for k, p in areas.items()}), expected)
        areas["X"] = replace(self.slot, center=(-0.075, 0.04))
        self.assertNotIn("BACK", panel.directions(areas).values())
        with self.assertRaises(Refusal):
            panel.directions({"A": self.slot})

    def test_choose_short_axis_or_decline(self):
        s = SimpleNamespace(length=0.093, width=0.025, yaw=0.17)
        self.assertAlmostEqual(regions.orientation(s, self.slot), math.pi / 2)
        square = replace(self.slot, width=0.1)
        self.assertAlmostEqual(regions.orientation(s, square), 0.0)
        s.width = 0.048
        with self.assertRaises(Refusal):
            regions.orientation(s, self.slot)

    def test_detect_openings_not_table_or_old_cloud(self):
        x, y = np.mgrid[-60:61, -55:56] * 0.002
        borders = (np.abs(x) > 0.112) | (np.abs(y) > 0.101) | (np.abs(y) < 0.006)
        z = np.where(borders, 0.842, 0.714)
        cloud = np.stack([x, y, z], -1)
        slots = regions.segments(cloud, self.body, 20)
        self.assertEqual(len(slots), 2)
        self.assertEqual(set(panel.directions(slots).values()), {"LEFT", "RIGHT"})
        with self.assertRaises(Refusal):
            regions.segments(cloud, self.body, 10)
        cloud[:, :, 2] = 0.715
        with self.assertRaises(Refusal):
            regions.segments(cloud, self.body, 35)

    def test_arrival_checks_matching_cells_within_footprint(self):
        x, y = np.mgrid[-32:33, -32:33] * 0.002

        def frame(step, delta):
            return SimpleNamespace(
                step=step,
                points=lambda: np.stack([x, y, np.full_like(x, 0.716) + delta], -1),
            )

        old = frame(25, 0.0)
        for where, expected in ((x > 0.035, False), (abs(y) < 0.03, True)):
            obs = regions.height_change(old, frame(50, where * 0.08), self.slot, 0.7)
            self.assertEqual(obs["present"], expected)
        with self.assertRaises(Refusal):
            regions.height_change(old, old, self.slot, 0.7)

    def test_only_render_aligned_fresh_buttons(self):
        areas = {
            "A": replace(self.slot, center=(0.0, -0.055)),
            "B": replace(self.slot, center=(0.0, 0.055)),
        }
        f = SimpleNamespace(
            T=np.eye(4),
            K=np.array([[230, 0, 160], [0, 230, 160], [0, 0, 1]]),
            step=25,
            rgb=np.zeros((320, 320, 3), np.uint8),
        )
        with self.assertRaises(Refusal):
            panel.display(f, areas)
        f.T[:3, :3] = [[0, -1, 0], [-1, 0, 0], [0, 0, -1]]
        f.T[2, 3] = 1.3
        plain = panel.packet(f, areas, "Select left", "27b", "labels")
        named = panel.packet(f, areas, "Select left", "27b", "buttons")
        self.assertEqual(plain[1:], named[1:])
        self.assertNotIn(
            "Measured buttons", plain[0]["messages"][1]["content"][1]["text"]
        )
        self.assertIn("A  LEFT", named[0]["messages"][1]["content"][1]["text"])
        f.step += 1
        with self.assertRaises(Refusal):
            panel.display(f, areas)

    def test_fixed_partitions_have_no_duplicates(self):
        parts = [order(k) for k in ("dev", "previous", "early", "middle", "late")]
        self.assertEqual([len(p) for p in parts], [1, 9, 40, 400, 50])
        self.assertEqual(len({x for p in parts for x in p}), 500)
