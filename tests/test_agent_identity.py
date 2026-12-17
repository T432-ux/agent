"""A visual gate cannot resurrect an unavailable measurement or follow a replacement."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest
from unittest.mock import patch as mock
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "tests", "src")]

from rua_identity.shape import check, height_budget  # noqa:E402
from rua_dojo.arm import Blocked  # noqa:E402
from rua_dojo.vision import Patch  # noqa:E402
from rua_vantage.controller import Controller as Base  # noqa:E402
from rua_identity.controller import Controller  # noqa:E402
from probe_rua_relook import outcome, assess_case  # noqa:E402
from probe_rua_identity import decisions, variations  # noqa:E402


def surface(x=0.12):
    return Patch(
        (x, -0.08), 0.035, 0.035, 0, 179, (28, 29, 8, 10), 0.19, 71, (237, 4, 7)
    )


class Identity(unittest.TestCase):
    def test_displacement_and_circular_hue(self):
        previous = surface().dump()
        now = replace(surface(0.136), hue=1).dump()
        self.assertEqual(decisions(previous, now), ("Repeat initial screen", None))
        self.assertIsNotNone(check(previous, surface(0.16).dump())["reason"])
        self.assertIsNotNone(check(previous, now | {"hue": 25})["reason"])
        self.assertEqual(
            decisions(previous, None), ("No measurement", "No measurement")
        )

    def test_width_and_height_checked_separately(self):
        p = surface().dump()
        for k in ("width", "height"):
            for drift in (-0.012, 0.012):
                self.assertIn(k, check(p, p | {k: p[k] + drift})["reason"])
            self.assertIsNone(check(p, p | {k: p[k] + 0.003})["reason"])
        self.assertEqual(height_budget(p), 0.007)
        self.assertTrue(0.007 < height_budget(p | {"residual": 0.9}) <= 0.011)

    def test_old_pose_never_anchors_a_new_location(self):
        placed = replace(surface(), residual=0.85, height=0.044).dump()
        ref = surface(-0.3).dump()
        current = surface(0.131).dump()
        proof = check(placed, current, (ref,))
        self.assertIsNone(proof["reason"])
        self.assertEqual(proof["reference"], 1)
        self.assertAlmostEqual(proof["displacement"], 0.011)
        self.assertIsNotNone(check(placed, ref, (ref,))["reason"])

    def test_invalid_inputs(self):
        p = surface().dump()
        for field, value in (
            ("xy", [0.02]),
            ("xy", [0.02, -0.56]),
            ("height", 0.0),
            ("residual", 1.6),
            ("width", float("nan")),
            ("hue", float("inf")),
        ):
            self.assertIsNotNone(check(p, p | {field: value})["reason"])

    def test_invalid_shape_interrupts_inspect(self):
        def sample(*args):
            yield "change camera"
            return "latest", replace(surface(), width=0.047)

        records = []
        state = SimpleNamespace(
            last_placement=(), mark=lambda event, **body: records.append((event, body))
        )
        # Call the actual subclass through a constructed sensor-only instance.
        instance = object.__new__(Controller)
        instance.last_placement = state.last_placement
        instance.mark = state.mark
        with mock.object(Base, "inspect", sample):
            action = instance.inspect(None, None, surface(), None, 0.4)
            self.assertEqual(next(action), "change camera")
            with self.assertRaisesRegex(Blocked, "width"):
                next(action)
        self.assertEqual(records[0][0], "same_support")
        self.assertTrue(records[0][1]["proof"]["reason"])

    def test_memory_written_only_after_release(self):
        old = surface().dump()
        instance = object.__new__(Controller)
        instance.last_placement = (old,)

        def parent(*args):
            yield "release"
            return "camera", surface(0.055), 0.8

        with mock.object(Base, "deposit", parent):
            result = instance.deposit(
                None, SimpleNamespace(source=surface(0.175)), surface()
            )
            self.assertEqual(next(result), "release")
            self.assertEqual(instance.last_placement, (old,))
            with self.assertRaises(StopIteration):
                next(result)
        self.assertEqual([v["xy"][0] for v in instance.last_placement], [0.175, 0.055])


class OpticalEvidence(unittest.TestCase):
    def test_single_change_conditions(self):
        s = {"support": {"xy": [0.113, -0.06], "width": 0.033, "yaw": 0.0}}
        spec, v = variations(s, 15, 7)
        self.assertEqual((spec, v), variations(s, 15, 7))
        self.assertEqual(set(v["width"]), {"width"})
        self.assertEqual(set(v["height"]), {"height"})
        self.assertIsNone(v["missing"])
        self.assertEqual(v["still"], {})

    def test_measurement_and_presence_are_separate(self):
        p = surface().dump()
        self.assertEqual(outcome(p, p, "still"), "accurate")
        self.assertEqual(outcome(p, p, "similar"), "mismatch")
        self.assertEqual(outcome(None, p, "missing"), "refused")
        self.assertEqual(outcome(p | {"height": 0.05}, p, "still"), "outside")
        self.assertEqual(outcome(p | {"xy": [0.10, -0.08]}, p, "moved"), "outside")

    def test_cannot_count_a_retry_as_a_matching_prefix(self):
        p = surface().dump()
        q = [0.0] * 6
        row = {"q": q, "initial": 10, "area": 100, "prior": p}
        frame = dict(step="lift", area=100, pixels=10, goal=q, actual=q, image="0" * 64)
        c = dict(frames=[frame], original=p)
        self.assertEqual(assess_case(row, c, "still", p), ("accurate", "accurate"))
        for bad in (
            c | {"frames": [frame, frame | {"step": "retry"}]},
            c | {"recovered": p},
            c | {"frames": [frame | {"actual": [0.1] * 6}]},
        ):
            with self.assertRaises(AssertionError):
                assess_case(row, bad, "still", p)
