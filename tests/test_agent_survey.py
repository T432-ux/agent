"""Sensor-only selection, real stereo correspondences and negative grasp tests."""

from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
from importlib.util import find_spec
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import monotonic_ns
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / k) for k in ("scripts", "tests", "src")]
from test_agent_tap import machines, setup  # noqa: E402
import probe_rua_survey as studio  # noqa: E402
from probe_rua_grasp import score  # noqa: E402
from rua_dojo.arm import Blocked  # noqa: E402
from rua_dojo.records import capture  # noqa: E402
from rua_panel.menu import packet  # noqa: E402
from rua_parallax.optics import HEAD  # noqa: E402
from rua_survey import selection, views, stereo, pinch  # noqa: E402
from verify_rua_glide import replay  # noqa: E402
from verify_rua_survey import check_trace  # noqa: E402


class StereoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scene = studio.Scene(
            (-0.236, -0.092), (0.095, 0.035, 0.041), 0.68, (42, 168, 201), "fine", 791
        )
        tex = studio.texture(cls.scene.seed)
        cls.rgb = studio.render(HEAD, cls.scene, tex, 124)[0]
        cls.items = selection.regions(cls.rgb)
        cls.item = max(cls.items.values(), key=lambda r: r.mask.sum())
        # The ray and geometry tests need no simulator. Full preflight,
        # including the approach from rest, is covered by the replay below.
        cls.view = min(
            (v for arm in machines() for v in views.options(arm, cls.item.target)),
            key=lambda v: v[0],
        )[1]
        cls.arm = cls.view.arm
        cls.pair = tuple(views.predict(cls.arm, q) for q in cls.view.joints)
        cls.images = tuple(
            studio.render(cam, cls.scene, tex, i + 237)[0]
            for i, cam in enumerate(cls.pair)
        )
        cls.cloud = stereo.measure(*cls.pair, *cls.images, cls.view.target)
        options, _ = pinch.proposals(cls.cloud, cls.item)
        cls.move = pinch.plan(cls.arm, cls.view.joints[-1], options)

    def test_menu_contains_real_crops_without_estimated_geometry(self):
        words = "Hold the teal item."
        body, _ = selection.packet(self.rgb, self.items, words, "27b")
        self.assertEqual(body["grammar"], "root ::= [" + "".join(self.items) + "X]\n")
        self.assertEqual(body["messages"][1]["content"][1]["text"], words)
        self.assertNotIn("table_hint", str(body))
        self.assertNotIn("mask_sha", str(body))

    def test_no_action_from_empty_or_bad_view(self):
        for rgb in (
            np.zeros_like(self.rgb),
            self.rgb[:, :-1],
            self.rgb.astype(np.float32),
        ):
            with self.assertRaises(Blocked):
                selection.regions(rgb)
        self.assertFalse(
            any(v for arm in machines() for v in views.options(arm, (0, 2.5)))
        )

    def test_identical_image_or_no_baseline_stops(self):
        a, b = self.pair
        for cams, photos in [
            ((a, a), self.images),
            ((a, b), (self.images[0], self.images[0].copy())),
            ((a, replace(b, eye=b.eye + [0, 0, 0.009])), self.images),
        ]:
            with self.assertRaises(Blocked):
                stereo.measure(*cams, *photos, self.view.target)
        with self.assertRaises(Blocked):
            stereo.measure(
                a, b, self.images[0][:, :300], self.images[1], self.view.target
            )

    def test_no_substitution_of_neighbour(self):
        mask = np.zeros_like(self.item.mask)
        mask[30:60, 30:60] = 1
        with self.assertRaises(Blocked):
            pinch.proposals(self.cloud, replace(self.item, mask=mask))
        with self.assertRaises(Blocked):
            pinch.proposals(replace(self.cloud, xyz=self.cloud.xyz[:55]), self.item)

    def test_independent_faces_width_and_height(self):
        q = score(self.scene, self.arm, self.move)
        self.assertTrue(q["ok"], q)
        self.assertLess(q["center_error_mm"], 5.0)
        self.assertLess(q["normal_error_deg"], 6.0)
        for bad, key in [
            (replace(self.move, closed=0.94), "close"),
            (replace(self.move, opened=0.26), "open"),
        ]:
            self.assertIn(key, score(self.scene, self.arm, bad)["errors"])
        flat = replace(self.scene, dimensions=(0.095, 0.035, 0.004))
        self.assertIn("depth", score(flat, self.arm, self.move)["errors"])

    def test_preflight_and_lateral_travel(self):
        self.assertTrue(0.042 <= self.cloud.baseline <= 0.114)
        self.assertLessEqual(float(self.cloud.error.max()), 1.25)
        self.assertGreaterEqual(self.view.gap, 0.145)
        approach = self.move.approach
        self.assertGreater(self.move.high - approach.low, 0.114)
        for z in np.linspace(approach.low, self.move.high, 32):
            q = approach.at(self.arm, z)
            self.assertGreater(self.arm.clearance(q, 0.044), 0.00015)

    @unittest.skipUnless(find_spec("mujoco"), "Separate simulation environment")
    def test_replay_static_object_is_not_a_lift(self):
        from rua_survey.controller import Controller

        def vote(key, pair):
            body, digest = pair
            raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
            return dict(
                text=key,
                image_sha256=digest,
                request_sha256=sha256(raw).hexdigest(),
                input_tokens=31,
                output_tokens=1,
                sent=monotonic_ns(),
                first=monotonic_ns(),
                end=monotonic_ns(),
            )

        def select(*args):
            return vote("H", packet(*args))

        def choose(*args):
            key = max(args[1], key=lambda k: int(args[1][k].mask.sum()))
            return vote(key, selection.packet(*args))

        arms = machines()
        state = {}
        for arm in arms:
            setup(state, arm, arm.home)
            state[arm.side + "_ee_joint_state"] = [1.0]
        view = dict(
            instruction="Pick up the teal item and hold it.",
            state=state,
            vision={
                k: dict(color=self.rgb)
                for k in ("cam_head", "cam_left_wrist", "cam_right_wrist")
            },
        )
        with TemporaryDirectory() as name:
            d = Path(name)
            agent = Controller("27b", d, select=select, identify=choose)
            for _ in range(185):
                action = agent.step(view)
                if action is None:
                    break
                state = dict(state)
                state.update(action)
                for a in arms:
                    setup(state, a, state[a.side + "_arm_joint_state"])
                view = dict(view, state=state, vision=dict(view["vision"]))
                photo = {"scan_left": self.images[0], "scan_right": self.images[1]}.get(
                    agent.phase, self.rgb
                )
                view["vision"]["cam_" + self.arm.side + "_wrist"] = dict(color=photo)
            rows = capture(d / "policy.jsonl")
            q = check_trace(rows)
            self.assertTrue(q["detail"]["motion"])
            self.assertEqual(q["status"], "stopped")
            self.assertFalse(q["claim"])
            self.assertEqual(q["detail"]["lifts"], 0)
            replay(d, "27b", rows, survey=True)
            for label, key, value in [
                ("stereo", "gap_mm", 0),
                ("baseline", "tag", "X"),
                ("pinch", "closed", 1.0),
            ]:
                bad = deepcopy(rows)
                event = next(e for r in bad for e in r["events"] if e["event"] == label)
                event[key] = value
                with self.assertRaises(AssertionError):
                    check_trace(bad)


if __name__ == "__main__":
    unittest.main()
