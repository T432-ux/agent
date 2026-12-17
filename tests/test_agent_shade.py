"""The extra sources must yield repeatable observations, not stale labels."""

from dataclasses import replace
from math import pi
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / x) for x in ("scripts", "tests", "src")]
from test_agent_surface import POSES, scene  # noqa: E402
from rua_surface.outline import detect  # noqa: E402
from rua_dojo.arm import Blocked  # noqa: E402
from rua_shade import memory, extra  # noqa: E402
from verify_rua_shade import summary, register  # noqa: E402


class AgreementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = detect(scene(POSES))
        cls.a = cls.items["A"]

    def test_only_distinct_channels_and_no_disagreement(self):
        a = self.a
        p = extra.Vote("luma", a, 0.91)
        q = extra.Vote("gamma", replace(a, yaw=a.yaw + pi / 2), 0.94)
        self.assertEqual(list(extra.consensus([p])), [])
        self.assertEqual(list(extra.consensus([p, p])), [])
        self.assertEqual(list(extra.consensus([p, q])), [(q.patch, (p, q))])
        for changed in (
            dict(width=a.width + 0.005),
            dict(xy=(a.xy[0] + 0.006, a.xy[1])),
            dict(yaw=a.yaw + 0.17),
        ):
            r = extra.Vote("chroma", replace(a, **changed), 0.93)
            self.assertEqual(list(extra.consensus([p, q, r])), [])

    def test_memory_remeasures_pixels_and_disallows_overlap(self):
        x, y, w, a, _ = POSES[0]
        rgb = scene([(x, y, w, a, (228, 235, 239))])
        found, proof = memory.supplement(rgb, {}, self.items)
        self.assertEqual(list(found), ["A"])
        self.assertEqual(found["A"].color, (228, 235, 239))
        self.assertEqual(proof["A"][0], "A")
        self.assertEqual(memory.supplement(rgb, found, self.items), (found, {}))
        self.assertEqual(
            memory.supplement(rgb, {}, {"A": self.a, "B": self.a}), ({}, {})
        )
        for bad in (
            scene([]),
            scene([(x + 0.025, y, w, a, (237, 238, 233))]),
            scene([(x, y, w, a, (43, 92, 232))]),
            scene([(x, y, w + 0.016, a, (237, 238, 233))]),
        ):
            self.assertEqual(memory.supplement(bad, {}, self.items), ({}, {}))

    def test_preserve_label_order_and_reject_bad_source(self):
        self.assertEqual(extra.detect(scene(POSES)), self.items)
        with self.assertRaises(Blocked):
            memory.supplement(scene([]), {"B": self.a}, self.items)
        with self.assertRaises(Blocked):
            extra.detect(np.zeros((200, 200, 3), np.uint8))

    def test_unavailable_second_frame_is_not_a_second_observation(self):
        sample = [dict(saved=True, tick=0, images={"cam_head": "source"}, events=[])]
        raw = {"before": [[100, 180]]}
        example = [[97, 178, 7, 5]]
        data = register([sample], [raw])
        report = summary(data, [dict(first=example, brightness=example)], [sample])
        self.assertEqual(report["totals"]["first"]["full"], 1)
        self.assertEqual(report["changes"]["first-cleared"]["n"], 0)
        with self.assertRaises(AssertionError):
            register([sample], [dict(raw, after=raw["before"])])
        with self.assertRaises(AssertionError):
            summary(data, [dict(first=example, brightness=[])], [sample])
