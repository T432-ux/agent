"""Archived frames can be prepared early only while the same state still holds."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "src", "scripts/rua_transfer")]
from rua_observe.current import Exposure, Prepared, TOKEN, state_key  # noqa:E402
from sensing import Frame  # noqa:E402
from verify_rua_observe import AGE, LEAD, check_timing  # noqa:E402


def image():
    return Frame(
        np.arange(180, dtype=np.uint8).reshape(6, 10, 3),
        np.linspace(0.3, 1.11, 60, dtype=np.float32).reshape(6, 10),
        np.array([[31.2, 0.0, 4.0], [0, 24.8, 2.7], [0, 0, 1.0]]),
        np.array([[0, 1, 0, 0.1], [1, 0, 0, 0.2], [0, 0, -1, 1.3], [0, 0, 0, 1.0]]),
        9,
    )


class FrameTest(unittest.TestCase):
    def setUp(self):
        self.hand = np.array([0.1, 0.1, 1, 0, 0, 0, 1, 0.08])
        self.frame = Exposure(image())
        key = state_key(self.frame, self.hand, "27b", None, 10)
        self.ready = Prepared(
            key,
            100,
            {"items": ["a"]},
            None,
            {"messages": [{}, {"content": [{"text": "notes\nRequest: " + TOKEN}]}]},
            {"tags": ["a"]},
        )

    def test_several_readers_and_no_alias_to_camera(self):
        sensor = image()
        ref = sensor.points()
        frame = Exposure(sensor)
        sensor.rgb[:] = 0
        sensor.depth[:] = 0
        sensor.T[2, 3] = 0.1
        with ThreadPoolExecutor(3) as pool:
            clouds = list(pool.map(lambda _: frame.points(), range(9)))
        self.assertTrue(all(q is clouds[0] for q in clouds))
        self.assertEqual(frame.points().tobytes(), ref.tobytes())
        self.assertEqual(frame.fingerprint, self.frame.fingerprint)
        for obj in (frame.rgb, frame.depth, frame.T, frame.K, frame.points()):
            with self.assertRaises(ValueError):
                obj[0] = 0
        for depth in (0, -1, float("nan"), float("inf")):
            sensor = image()
            sensor.depth[0, 0] = depth
            with self.assertRaises(ValueError):
                Exposure(sensor).points()

    def test_late_correction_never_reuses_words_or_mutable_result(self):
        for words in ("top drawer", "bottom drawer", TOKEN + " 取消"):
            scene, _, (text, meta) = self.ready.bind(
                self.frame, self.hand, words, "27b", None, 10, now=100 + AGE
            )
            self.assertEqual(
                text["messages"][1]["content"][0]["text"], "notes\nRequest: " + words
            )
            self.assertEqual(scene["items"], ["a"])
            self.assertEqual(meta["tags"], ["a"])
            text.clear()
            scene.clear()
            meta.clear()

    def test_stale_results_are_rejected_even_if_step_repeats(self):
        for key in ("rgb", "depth", "T", "K", "step"):
            changed = image()
            if key == "step":
                changed = replace(changed, step=10)
            else:
                getattr(changed, key).flat[0] += 1
            with self.assertRaises(ValueError):
                self.ready.bind(
                    Exposure(changed), self.hand, "now", "27b", None, 10, now=200
                )
        default = dict(
            frame=self.frame,
            hand=self.hand,
            words="new",
            profile="27b",
            blocked=None,
            epoch=10,
            now=101,
        )
        for diff in (
            dict(frame=image()),
            dict(words=" "),
            dict(profile="4b"),
            dict(blocked={"tool": "bin", "reason": "empty"}),
            dict(epoch=11),
            dict(epoch=-1),
            dict(epoch=True),
            dict(hand=self.hand + 1e-8),
            dict(hand=[float("nan")] * 8),
            dict(now=99),
            dict(now=101 + AGE),
        ):
            with self.assertRaises(ValueError):
                self.ready.bind(**(default | diff))


class ClockCheck(unittest.TestCase):
    def test_deadline_cannot_be_silently_counted_as_a_match(self):
        expected = dict(
            failure=None, measurement="a" * 64, meta="b" * 64, request="c" * 64
        )
        rec = dict(points="d" * 64, timing={}, outputs={})
        order = ["shared", "original", "advance"]
        for i, mode in enumerate(order):
            start = 2 * i * LEAD
            rec["timing"][mode] = dict(
                start=start,
                released=start + (LEAD if i == 2 else 0),
                ready=start + LEAD,
                end=start + LEAD + 1,
            )
            rec["outputs"][mode] = deepcopy(expected)
        check_timing(rec, order, 0)
        rec["outputs"]["advance"]["request"] = "0" * 64
        with self.assertRaises(AssertionError):
            check_timing(rec, order, 0)
        rec["outputs"]["advance"] = None
        with self.assertRaises(AssertionError):
            check_timing(rec, order, 0)
        rec["timing"]["advance"]["end"] += AGE
        check_timing(rec, order, 0)
        rec["timing"]["advance"]["released"] -= 1
        with self.assertRaises(AssertionError):
            check_timing(rec, order, 0)
