"""The opening decision must cover the whole operation and bind to its own frame."""

import base64
from copy import deepcopy
import hashlib
from importlib.util import find_spec
from io import BytesIO
import json
from pathlib import Path
import sys
import tempfile
from time import monotonic_ns
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from rua_dojo.arm import Blocked  # noqa: E402
from rua_dojo.intent import Program  # noqa: E402
from rua_panel.menu import packet, key_packet  # noqa: E402
from rua_tap.faces import locate  # noqa: E402
from verify_rua_panel import check_joint, check_trace  # noqa: E402
from verify_rua_glide import replay  # noqa: E402


class EntryTests(unittest.TestCase):
    def test_no_benchmark_information_in_menu(self):
        image = np.zeros((480, 640, 3), dtype=np.uint8)
        words = "Press twice, then lift the small item."
        q, digest = packet(image, words, "27b")
        self.assertEqual(q["grammar"], "root ::= [HSPKX]\n")
        messages = q["messages"]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        for label in (
            "push_T",
            "stack_blocks",
            "general_pickup",
            "press_by_number",
            "RoboDojo",
            "layout_id",
            "reward",
        ):
            self.assertNotIn(label, str(q))
        photo, prompt = messages[1]["content"]
        self.assertEqual(prompt["text"], words)
        raw = base64.b64decode(photo["image_url"]["url"].split(",")[1])
        self.assertEqual(digest, hashlib.sha256(raw).hexdigest())
        self.assertEqual(Image.open(BytesIO(raw)).size, (448, 336))
        self.assertNotEqual(digest, packet(255 - image, words, "27b")[1])
        with self.assertRaises(ValueError):
            packet(image[1:, :, :], words, "27b")

    def test_press_submenu_cannot_authorize_a_grasp(self):
        from test_agent_tap import fixture

        rgb = fixture()
        for items in [locate(rgb), {}]:
            q, _ = key_packet(rgb, items, "Press the red control.", "27b")
            self.assertNotIn('"M"', q["grammar"])
            self.assertNotIn("Choose M", q["messages"][0]["content"])
            self.assertEqual("[AB]" in q["grammar"], bool(items))

    def test_common_settings_and_unique_batches(self):
        one = dict(task="a", seed=0, profile="27b", sources={"vision": "hash"})
        two = dict(one, task="b")
        self.assertEqual(
            check_joint({"a": one, "b": two}, {"a": one, "b": two}, [])["tasks"], 2
        )
        for changed in [one, dict(two, profile="4b"), dict(two, sources={})]:
            with self.assertRaises(AssertionError):
                check_joint({"a": one, "b": changed}, {"a": one, "b": changed}, [])


@unittest.skipUnless(
    find_spec("mujoco"), "Requires the separate simulation environment"
)
class ControllerTests(unittest.TestCase):
    def test_mismatch_blocks_action(self):
        from rua_panel.controller import Controller, Grasp

        c = Controller("27b", Path("."))
        for op, refs in [("H", ("A",)), ("T", ("A", "B")), ("U", ("A", "B"))]:
            proposal = Program(op, refs)
            with patch.object(Grasp, "program", return_value=proposal):
                for key in "HSKPX":
                    c.choice = key
                    with self.subTest(tool=key, op=op):
                        if key == ("H" if op == "H" else "S"):
                            self.assertIs(c.program(None, None), proposal)
                        else:
                            with self.assertRaises(Blocked):
                                c.program(None, None)

    def test_an_opening_is_consumed_at_most_once(self):
        from rua_panel.controller import Controller

        c = Controller("27b", Path("."))
        c.choice = "P"
        c.slide = reply = dict(text="P")
        c.instruction = "push"
        with self.assertRaises(Blocked):
            c.consume_slide(None, "cancel", "27b")
        self.assertIs(c.consume_slide(None, "push", "27b"), reply)
        with self.assertRaises(Blocked):
            c.consume_slide(None, "push", "27b")

    def test_veto_audit_catches_a_relabelled_decision(self):
        from rua_panel.controller import Controller
        from test_agent_tap import machines, fixture, setup
        from rua_dojo.records import capture

        def vote(*args):
            request, digest = packet(*args)
            raw = json.dumps(
                request, ensure_ascii=False, separators=(",", ":")
            ).encode()
            return dict(
                text="X",
                image_sha256=digest,
                request_sha256=hashlib.sha256(raw).hexdigest(),
                input_tokens=31,
                output_tokens=1,
                sent=monotonic_ns(),
                first=monotonic_ns(),
                end=monotonic_ns(),
            )

        view = dict(
            instruction="Lift and then press",
            state={},
            vision={
                k: dict(color=fixture())
                for k in ("cam_head", "cam_left_wrist", "cam_right_wrist")
            },
        )
        for arm in machines():
            setup(view["state"], arm, arm.home)
            view["state"][arm.side + "_ee_joint_state"] = [1.0]
        with tempfile.TemporaryDirectory() as name:
            d = Path(name)
            c = Controller("27b", d, select=vote)
            self.assertIsNone(c.step(view))
            rows = capture(d / "policy.jsonl")
            q = check_trace(rows)
            self.assertEqual(q["steps"], 0)
            self.assertEqual(q["selection"], "X")
            self.assertFalse(q["claim"])
            self.assertIsNone(q["first_changed_command_ms"])
            replay(d, "27b", rows, panel=True)
            for key, val in [("text", "S"), ("sent", 0), ("output_tokens", 8)]:
                changed = deepcopy(rows)
                changed[0]["events"][0]["response"][key] = val
                with self.assertRaises(AssertionError):
                    check_trace(changed)
            changed = deepcopy(rows)
            changed[0]["instruction"] = "Something else"
            with self.assertRaises(AssertionError):
                replay(d, "27b", changed, panel=True)
