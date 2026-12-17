"""Full-instruction review and the effect of missing visual or contact evidence."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_pulse.limits import bound, demand, sense, visible_release  # noqa: E402
from rua_pulse.review import screened  # noqa: E402
from verify_rua_tap import check_trace  # noqa: E402

HAS_SIM = importlib.util.find_spec("mujoco") is not None


class ReviewTests(unittest.TestCase):
    def test_proposal_rejected_if_scope_unconfirmed(self):
        words = "Move three blocks, pressing a button after each move."
        for choice, audit, final in [
            ("B3", "Y", "B3"),
            ("B3", "N", "X"),
            ("B3", "", "X"),
            ("M", "N", "X"),
            ("M", "Y", "M"),
            ("X", "Y", "X"),
        ]:
            asked = []

            def decide(rgb, items, prompt, model):
                self.assertEqual((prompt, model), (words, "27b"))
                return dict(text=choice, first=5)

            def verify(prompt, other, model):
                asked.append((prompt, other, model))
                return dict(text=audit)

            q = screened(decide, verify)(object(), {}, words, "27b")
            self.assertEqual(q["first"], 5)
            self.assertEqual(q["text"], final)
            if choice == "X":
                self.assertEqual(asked, [])
                self.assertNotIn("review", q)
            else:
                self.assertEqual(asked, [(words, choice == "M", "27b")])
                self.assertEqual(q["proposal"], choice)
                self.assertEqual(q["review"]["text"], audit)

    def test_recovery_requires_growth_and_upward_motion(self):
        low = {"status": "visible", "pixels": 200, "edges": [20, 33, 249, 272]}
        high = {"status": "visible", "pixels": 212, "edges": [20, 33, 247, 272]}
        self.assertTrue(visible_release(low, high))
        self.assertFalse(visible_release(high, low))
        self.assertFalse(visible_release(low, dict(high, pixels=211)))
        self.assertFalse(visible_release(low, dict(high, edges=[10, 33, 248, 273])))
        self.assertFalse(visible_release(dict(status="hidden"), high))
        self.assertFalse(visible_release(low, dict(status="hidden")))

    def test_motion_floor_is_per_button_and_resists_outliers(self):
        self.assertAlmostEqual(bound([]), 0.011)
        self.assertAlmostEqual(bound([0.012]), 0.011)
        self.assertAlmostEqual(bound([0.029, 0.028, 0.015]), 0.0258)
        self.assertAlmostEqual(demand(0.060, 0.02, 0), 0.052)
        self.assertAlmostEqual(demand(0.040, 0.02, 0), 0.0365)
        self.assertAlmostEqual(demand(0.040, 0.02, 1), 0.0378)
        self.assertAlmostEqual(demand(0.0202, 0.02, 0), 0.020)
        self.assertEqual(sense(0.026, 0.0238, 0.026, 0.02), (True, True))
        self.assertEqual(sense(0.026, 0.0238, 0.024, 0.02), (False, False))
        self.assertEqual(sense(0.011, 0.011, 0.011, 0.011), (True, False))


@unittest.skipUnless(HAS_SIM, "Requires the separate simulation environment")
class FeedbackTests(unittest.TestCase):
    def run_sequence(self, *, screen="Y", resistance=0.021, visible=True, slip=False):
        from time import monotonic_ns
        from test_agent_tap import machines, setup, fixture
        from rua_dojo.agent import serial
        from rua_tap.controller import ZERO
        from rua_pulse.controller import Controller

        rows = []

        class Test(Controller):
            def sample(self, obs):
                self.snapshots.add(self.t)

            def record(self, row):
                rows.append(json.loads(json.dumps(row, default=serial)))

        def answer(text):
            return dict(
                text=text,
                input_tokens=3,
                output_tokens=2,
                request_sha256="0" * 64,
                sent=monotonic_ns(),
                first=monotonic_ns(),
                end=monotonic_ns(),
            )

        c = Test(
            "27b",
            Path("."),
            choose_controls=lambda *args: dict(answer("A2 B1"), image_sha256="8" * 64),
            review_scope=lambda *args: answer(screen),
        )
        view = dict(
            instruction="Operate the controls",
            state={},
            vision={
                k: dict(color=fixture())
                for k in ("cam_head", "cam_left_wrist", "cam_right_wrist")
            },
        )
        arms = machines()
        for arm in arms:
            view["state"][arm.side + "_ee_joint_state"] = [1.0]
            setup(view["state"], arm, arm.home)
        for _ in range(400):
            action = c.step(view)
            if action is None:
                break
            view["state"].update(action)
            image = fixture()
            if c.phase == "press" and visible:
                image[:253, :, :] = 146
                image[236:243, :, :] = 146
            view["vision"]["cam_head"]["color"] = image
            for arm in arms:
                q = action[arm.side + "_arm_joint_state"]
                x, y, z = arm.tcp(q)
                if c.phase == "press":
                    if z < ZERO + resistance:
                        q = arm.ik([x, y, ZERO + resistance], roll=0.0)
                    if slip:
                        view["state"][arm.side + "_ee_joint_state"] = [2.1]
                setup(view["state"], arm, q)
        self.assertIsNotNone(rows[-1]["terminal"])
        return rows

    def test_each_contact_and_release_must_be_observed(self):
        rows = self.run_sequence()
        q = check_trace(rows, pulse=True)
        self.assertEqual(q["status"], "finished")
        self.assertEqual((q["ordered"], q["seen_releases"], q["loaded"]), (3, 3, 3))
        floors = [
            e["minimum"] for r in rows for e in r["events"] if e["event"] == "bottom"
        ]
        self.assertGreater(floors[1], floors[0])
        self.assertEqual(floors[0], floors[2])
        for ev, key, value in [
            ("bottom", "minimum", 0.010),
            ("released", "visible", False),
            ("bottom", "contact", False),
        ]:
            bad = deepcopy(rows)
            event = next(e for r in bad for e in r["events"] if e["event"] == ev)
            event[key] = value
            with self.subTest(field=key), self.assertRaises(AssertionError):
                check_trace(bad, pulse=True)
        bad = deepcopy(rows)
        bad[0]["events"][0]["response"]["review"]["text"] = "N"
        with self.assertRaises(AssertionError):
            check_trace(bad, pulse=True)

    def test_veto_precedes_any_actuation(self):
        q = check_trace(self.run_sequence(screen="N"), pulse=True)
        self.assertEqual(q["program"], "X")
        self.assertEqual(q["steps"], 0)
        self.assertFalse(q["claim"])

    def test_stationary_pixels_and_empty_press_fail_separately(self):
        for args in [dict(visible=False), dict(resistance=0)]:
            r = check_trace(self.run_sequence(**args), pulse=True)
            self.assertEqual(r["released"], 1)
            self.assertEqual(r["loaded"], int("visible" in args))
            self.assertEqual(r["seen_releases"], int("visible" not in args))
            self.assertFalse(r["claim"])
            self.assertIn("Unconfirmed", r["reason"])

    def test_joint_readout_outside_range_interrupts_motion(self):
        q = check_trace(self.run_sequence(slip=True), pulse=True)
        self.assertEqual(q["presses"], 0)
        self.assertFalse(q["claim"])
        self.assertIn("Unexpected feedback", q["reason"])
