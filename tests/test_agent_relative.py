"""Causal boundaries, geometry, missing data and independent end-state tests."""

from copy import deepcopy
from importlib.util import find_spec
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("scripts/rua_stream", "scripts/rua_transfer", "scripts", "src")
]

from rua_relative.plan import parse, project, revise  # noqa: E402
from rua_relative.form import compact, description  # noqa: E402

PHYSICS = find_spec("mujoco") is not None


class FieldTests(unittest.TestCase):
    def test_reference_follows_prior_motion(self):
        original = dict(A=(0.0, 0.0), B=(0.20, 0.1), C=(-0.1, -0.15))
        plan = compact(
            "MOVE B above 11 FROM A\nMOVE C left 9 FROM last", "form", original
        )
        self.assertEqual(plan, "BAU11CBL09")
        actions = parse(plan, original)
        self.assertEqual(project(actions, original), ((0, 0.11), (-0.09, 0.11)))
        self.assertEqual(original["B"], (0.20, 0.1))
        self.assertEqual(
            compact("MOVE A right 18 FROM self", "form", original), "AAR18"
        )
        self.assertEqual(compact("STOP", "form", original), "X")
        self.assertEqual(description(114), "blue")

    def test_reject_partial_unknown_and_future_references(self):
        for bad in (
            "MOVE A left 10 FROM last",
            "MOVE A above 12 FROM D",
            "MOVE A above 8 FROM self\n",
            "MOVE A down 10 FROM B",
            "MOVE A above 31 FROM self",
            "STOP\nMOVE B above 9 FROM A",
            "MOVE A left 09 FROM B",
        ):
            with self.subTest(text=bad), self.assertRaises(ValueError):
                compact(bad, "form", "ABC")
        for bad in ("XX", "AAB09", "AAR05", "AAR10A", "AXR12", "AAR11" * 5):
            with self.assertRaises(ValueError):
                parse(bad, "ABC")
        with self.assertRaises(ValueError):
            parse("AAR17", "ABC")[0].target([0, np.nan])

    def test_in_flight_corrections_preserve_identity_and_prefix(self):
        before = parse("AAR17CAD16", "ABC")
        after = parse("AAR17CAU12", "ABC")
        self.assertEqual(revise(before, 1, after, True), after)
        self.assertEqual(revise(before, 1, (), True), ())
        for text in ("AAR17", "AAR18CAU12", "AAR17BAU12"):
            with self.assertRaises(ValueError):
                revise(before, 1, parse(text, "ABC"), True)


@unittest.skipUnless(PHYSICS, "Needs the isolated physics interpreter")
class SignalTests(unittest.TestCase):
    def initial(self):
        return SimpleNamespace(
            tick=0,
            regions={
                k: SimpleNamespace(kind="piece", xy=xy)
                for k, xy in zip(
                    "ABC", ((0.0, 0.0), (-0.11, 0.12), (0.1, 0.14)), strict=True
                )
            },
        )

    def test_no_late_dispatch_after_an_interruption(self):
        from rua_relative.driver import Driver

        arm = Driver(self.initial(), "live")
        arm.interrupt(3)
        arm.accept(4, 0, "AAR11BAR09")
        self.assertEqual(arm.state, "waiting")
        self.assertEqual(arm.events[-1]["event"], "discard")
        arm.accept(5, 1, "X")
        arm.accept(7, 1, "AAR11BAR09")
        self.assertEqual(arm.state, "paused")
        self.assertEqual(arm.events[-1]["event"], "discard")
        self.assertFalse(arm.program)

    def test_first_missing_required_view_stops_progress_in_both_conditions(self):
        from rua_relative.driver import Driver

        for mode in ("project", "live"):
            arm = Driver(self.initial(), mode)
            arm.skill = SimpleNamespace(contact=True, phase="carry", elapsed=0)
            arm.state = "moving"
            arm.command = np.array([0.02, 0.06, 0.15, 0.0, 0.0, 0.0, 0.008])
            enc = np.array([0.02, 0.06, 0.15, 0.0, 0.0, 0.0, 0.021])
            previous = arm.command.copy()
            for t in range(1, 9):
                self.assertTrue(arm.need_image(t))
                np.testing.assert_equal(arm.advance(t, enc), previous)
                self.assertEqual(arm.done, t == 8)
            self.assertTrue(arm.holding)
            self.assertEqual(arm.reason, "Overhead signal unavailable")

    def test_missing_new_image_and_unobservable_footprint(self):
        from rua_relative.driver import Driver
        from rua_relative.motion import clear_cell

        arm = Driver(self.initial(), "live")
        with self.assertRaises(ValueError):
            arm.advance(2, arm.command, self.initial())
        k = np.array([[440, 0, 120], [0, 440, 100], [0, 0, 1.0]])
        pose = np.diag([1.0, -1.0, -1.0, 1.0])
        pose[2, 3] = 1
        d = np.ones((200, 240))
        obs = (None, d, k, pose)
        self.assertAlmostEqual(clear_cell(obs, (0, 0)), 1.0)
        d[100:106, 120:126] = 0.94
        with self.assertRaises(ValueError):
            clear_cell(obs, (0, 0))
        with self.assertRaises(ValueError):
            clear_cell(obs, (0.22, 0))
        d[:] = np.nan
        with self.assertRaises(ValueError):
            clear_cell(obs, (0, 0))

    def test_ambiguous_hues_and_out_of_range_displacement(self):
        from observe import Shot, Region
        from rua_relative.motion import landmark, locate

        def part(x):
            return Region(
                (x, 0), 0.04, 0.036, 0.046, 0.0, 42.0, (1, 1, 23, 22), "piece"
            )

        start = part(0)
        scene = Shot(1, 1, None, {"A": part(0.035), "C": part(-0.1)}, "opaque")
        for f in (landmark, locate):
            with self.assertRaises(ValueError):
                f(scene, start, (0, 0))
            scene.regions.pop("C")
            self.assertIs(f(scene, start, (0, 0)), scene.regions["A"])
            with self.assertRaises(ValueError):
                f(scene, start, (-0.1, 0))
            scene.regions["C"] = part(-0.1)


@unittest.skipUnless(PHYSICS, "Needs the isolated physics interpreter")
class IndependentScoreTests(unittest.TestCase):
    def toy(self):
        from world import HOME
        from rua_relative.cases import generate, shift

        scene = generate("pilot")[0]
        xyz = np.zeros((60, 3, 7))
        for i, p in enumerate(scene.layout.pieces):
            xyz[:, i, :3] = (*p.xy, p.half[-1])
            xyz[:, i, 3] = 1.0
        a, r, d, k = scene.first
        b, _, u, n = scene.second
        xyz[1:8, a, 2] += 0.10
        xyz[8:, a, :2] = shift(xyz[0, r, :2], d, k)
        xyz[22:37, b, 2] += 0.10
        xyz[37:, b, :2] = shift(xyz[-1, a, :2], u, n)
        labels = "ABC"
        word = "".join(
            labels[p] + labels[q] + z + str(cm) for p, q, z, cm in scene.answer()
        )
        public = dict(
            actual=[list(HOME) for _ in range(60)],
            commands=[list(HOME) for _ in range(50)],
            events=[],
            measurements={k: xyz[0, i, :2].tolist() for i, k in enumerate(labels)},
            turns=[dict(tick=0, reply=dict(text=word))],
            style="panel",
            state="finished",
        )
        return scene, public, dict(at={}, poses=xyz.tolist())

    def test_claim_needs_ten_stable_frames_and_correct_order(self):
        from rua_relative.judge import evaluate

        scene, p, v = self.toy()
        self.assertTrue(evaluate(scene, p, v)["passed"])
        b = scene.second[0]
        wrong = next(i for i in range(3) if i not in (scene.first[0], b))
        for tick, item in ((-10, b), (6, b), (8, wrong)):
            w = deepcopy(v)
            w["poses"][tick][item][0] += 0.017
            result = evaluate(scene, p, w)
            self.assertFalse(result["passed"])
            self.assertTrue(result["false"])
        p["state"] = "stopped"
        self.assertTrue(evaluate(scene, p, v)["placed"])
        self.assertFalse(evaluate(scene, p, v)["passed"])

    def test_action_limits_and_broken_trace_are_rejected(self):
        from rua_relative.judge import evaluate

        scene, p, v = self.toy()
        p["commands"][12][0] += 0.04
        with self.assertRaises(ValueError):
            evaluate(scene, p, v)
        p["commands"].pop()
        with self.assertRaises(ValueError):
            evaluate(scene, p, v)

    def test_holdout_templates_have_disjoint_layouts(self):
        from rua_relative.cases import generate, TASKS
        from rua_relative.protocol import digest

        all_layouts = set()
        for key, n in (("pilot", 7), ("dev", 14), ("test", 56), ("transfer", 42)):
            batch = generate(key)
            self.assertEqual(len(batch), n)
            for label in TASKS:
                self.assertEqual(sum(c.kind == label for c in batch), n // 7)
            for scenario in batch:
                h = digest(scenario.dump()["layout"])
                self.assertNotIn(h, all_layouts)
                all_layouts.add(h)
