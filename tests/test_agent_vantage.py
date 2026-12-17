"""Geometry and causal stopping rules for the optional X5 recovery."""

from dataclasses import replace
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "tests", "src")]
from test_agent_tap import machines  # noqa:E402
from rua_dojo.arm import TABLE, Blocked  # noqa:E402
from rua_dojo.vision import Patch  # noqa:E402
from rua_vantage.reach import lower_transit  # noqa:E402
from rua_vantage.visibility import clearance, cone_gap, expose, path_clear  # noqa:E402
from rua_vantage_replay import branch  # noqa:E402
from verify_rua_vantage import verify_changes  # noqa:E402


def patch(xy, yaw=0.0):
    return Patch(xy, 0.035, 0.035, yaw, 0.0, (0, 0, 12, 15), 0.1, 172, (235, 45, 38))


class TestViewpoint(unittest.TestCase):
    def test_capsule_bound_is_conservative_for_finite_rays(self):
        rng = np.random.default_rng(996)
        t = np.linspace(0, 1, 61)
        origin = np.zeros(3)
        for _ in range(48):
            a, b, centre = rng.uniform(-1, 1, (3, 3))
            radius = min(0.09, 0.4 * np.linalg.norm(centre))
            approx = cone_gap(a, b, origin, centre, radius, 0.02)
            axis = np.linspace(a, b, 79)
            d = np.linalg.norm(axis[:, None, :] - t[None, :, None] * centre, axis=2)
            reference = np.min(d - t * radius) - 0.02
            self.assertLessEqual(approx, reference + 1e-12)
        with self.assertRaises(Blocked):
            cone_gap(a, b, origin, origin, 0.02, 0.03)

    def test_partial_silhouette_can_block_a_clear_centre(self):
        a, b = [0.05, 0.0, 0.5], [0.05, 0.0, 0.55]
        angle = (np.zeros(3), np.array([0.0, 0.0, 1.0]))
        self.assertGreater(cone_gap(a, b, *angle, 0.0, 0.03), 0)
        self.assertLess(cone_gap(a, b, *angle, 0.06, 0.03), 0)

    def test_new_view_has_measurable_margin_and_reachable_path(self):
        arm = machines()[1]
        q = arm.ik([0.0215, -0.0512, 0.87], tilt=0.08, roll=0.15)
        s = patch((0.2547, -0.0776))
        z = TABLE + s.height
        self.assertLess(clearance(arm, q, s, z), 0)
        proposal = expose(arm, q, s, z)
        self.assertGreaterEqual(proposal.gap, 0.008)
        self.assertEqual(proposal.joints[-1], q[-1])
        self.assertLessEqual(np.max(abs(proposal.joints - q)), 0.87)
        self.assertTrue(path_clear(arm, q, proposal.joints, z))
        self.assertFalse(path_clear(arm, q, proposal.joints, z + 0.12))
        with self.assertRaises(Blocked):
            expose(arm, q, replace(s, width=0.28), z)

    def test_reduce_only_a_rejected_tilt_and_keep_clearance(self):
        source = patch((-0.0028, -0.0017), -0.284)
        dest = patch((-0.232, -0.0211), 0.748)
        floor = 0.833
        route, old = lower_transit(machines(), source, dest, floor)
        self.assertGreater(old.pick.tilt, 0.32)
        self.assertLessEqual(max(route.place.tilt, route.pick.tilt), 0.32)
        self.assertAlmostEqual(old.top - route.top, 0.004)
        self.assertGreaterEqual(route.top, floor + route.pick.offset + 0.03)
        self.assertEqual(route.place.xy, dest.xy)
        self.assertEqual(route.pick.xy, source.xy)
        with self.assertRaises(Blocked):
            lower_transit(machines(), patch((-0.20, -0.15)), dest, TABLE + 0.035)

    def test_recovery_needs_real_measurement_before_carry(self):
        record = [
            dict(saved=True, action=None, terminal="stopped", tick=0),
            dict(saved=True, action=None, terminal="stopped", tick=1),
        ]
        record[0]["phase"] = "expose"
        start = dict(
            event="visibility_refusal",
            reason="Landing surface occluded",
            tick=0,
            support=patch((0.0, 0.0)).dump(),
        )
        move = dict(
            event="reveal_patch",
            tick=0,
            initial=-0.02,
            margin=0.018,
            travel=0.11,
            goal=[0.0] * 6,
        )
        proof = dict(
            event="keep_grip",
            tick=1,
            margin=0.015,
            lift=dict(seen=True, elevated=True),
            evidence=dict(held=dict(share=0.9), rest=dict(share=0.1), margin=0.8),
        )
        camera = dict(event="patch_observation", tick=1, measurement=start["support"])
        again = dict(camera, event="recheck")
        self.assertEqual(
            verify_changes([start, move, proof, camera, again], record), [move]
        )
        for seq in (
            [move],
            [start, move, again],
            [start, move, proof, again],
            [start, dict(move, margin=0.0)],
            [start, move, dict(proof, margin=0.0)],
            [start, move, dict(proof, lift=dict(seen=False, elevated=True)), camera],
            [
                start,
                move,
                proof,
                dict(camera, measurement=patch((0.02, 0.0)).dump()),
                again,
            ],
        ):
            with self.subTest(events=seq), self.assertRaises(AssertionError):
                verify_changes(seq, record)

    def test_historical_branch_cannot_supplant_an_earlier_action(self):
        saved = dict(
            terminal="stopped",
            action=None,
            tick=82,
            events=[dict(event="reason", reason="Landing surface occluded")],
        )
        current = dict(
            terminal=None,
            action={"test": 0},
            phase="expose",
            events=[
                dict(event="visibility_refusal", reason="Landing surface occluded"),
                dict(event="reveal_patch"),
            ],
        )
        self.assertTrue(branch(saved, current)["proposed"])
        for changed in [
            dict(terminal="finished"),
            dict(action=[1]),
            dict(events=[{"event": "reason", "reason": "Grip lost"}]),
        ]:
            with self.assertRaises(AssertionError):
                branch(saved | changed, current)
