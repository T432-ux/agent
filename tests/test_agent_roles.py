import json
from pathlib import Path
import sys
import tempfile
import unittest

from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_cli import run_demo
from gpt_g1.agent_client import ServiceClient
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_policy import (demo_intent, grounded_roles, resolve_intent, scene_roles,
                                 requests_vertical_order, single_grasp_requirements, visual_conflict)
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_tool import AgentTools


ROOT = Path(__file__).resolve().parents[1]
SCENE = ROOT / "docs/examples/generic_scene.json"


class RoleTests(unittest.TestCase):
    def setUp(self):
        self.scene = json.loads(SCENE.read_text())
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def test_nonvisual_binding_requires_independent_positive_role_evidence(self):
        roles = {"object_ids": ["part_19"], "target_ids": ["bay_4"], "validation_scope": "simulation_only",
                 "aliases": {"part_19": ["织物", "fabric"], "bay_4": ["木托盘"]}}
        for instruction in ("将织物放入木托盘", "Put fabric in bay_4.", "Place PART_19 in bay_4.",
                            "Put the only object in the sole container.", "将可抓取物放进唯一的容器",
                            "Put fabric inside bay_4 without touching the other item.",
                            "把唯一能拿起来的物品收到画面中的容器", "把桌上的东西放入场景中的盒子",
                            "Place the item in the container.\nDon't substitute another item."):
            with self.subTest(instruction=instruction):
                self.assertEqual(grounded_roles(instruction, roles),
                                 {"object_id": ["part_19"], "target_id": ["bay_4"]})
        for instruction in ("Put the cup in bay_4. Do not substitute fabric.", "Place part_190 in bay_4.",
                            "Move the brown object to bay_4.", "不要动织物，把别针放入木托盘",
                            "把黄色物体放到木托盘", "把破损的物体放到木托盘", "Put the magnet in bay_4, never touch the other item."):
            with self.subTest(instruction=instruction):
                self.assertEqual(grounded_roles(instruction, roles)["object_id"], [])
        for instruction in ("Put fabric in the blue container.", "Place part_19 inside bay_4.old",
                            "将织物放入透明箱，缺少时不要换别的容器", "将织物放进红色的容器"):
            with self.subTest(instruction=instruction):
                self.assertEqual(grounded_roles(instruction, roles)["target_id"], [])
        two = dict(roles, object_ids=["part_19", "part_23"])
        self.assertEqual(grounded_roles("Put part_23 in the container", two)["object_id"], ["part_23"])
        with self.assertRaises(AgentError):
            grounded_roles("Put part_19 in bay_4", dict(roles, validation_scope="hardware_control"))

    def test_vertical_order_is_optional_for_unrelated_commands(self):
        for task in ("Compare surface heights", "Find the lower top surface", "把最高的物品移走",
                     "比较高度", "Which has a larger Z-coordinate?", "根据顶面高低选择"):
            with self.subTest(task=task):
                self.assertTrue(requests_vertical_order(task))
        for task in ("Put the item in the container", "抬高十厘米再降低", "Lift and lower 70 mm.",
                     "Move along x without changing height", "Pick the flower pot."):
            with self.subTest(task=task):
                self.assertFalse(requests_vertical_order(task))

    def test_single_grasp_checks_only_minimum_entries_in_an_explicit_scope(self):
        for text in ("Grip once, move 30 mm left and move 10 mm up.",
                     "One grasp. Move either 12 mm left or 12 mm right.",
                     "Move 50 mm in one grasp, then release and use another grasp to move 25 mm.",
                     "In one grasp, align with X to within 1 mm.",
                     "将物体放入盒子，再一次抓取走30毫米和25毫米。"):
            self.assertIsNone(single_grasp_requirements(text))
        self.assertEqual(single_grasp_requirements("以一次抓取完成，先抬升40毫米，对齐 y 坐标，下降40毫米。"),
                         dict(min_distance_entries=2, needs_alignment=True))
        self.assertEqual(single_grasp_requirements("In a single grip, match y then travel 38 millimetres."),
                         dict(min_distance_entries=1, needs_alignment=True))
        self.assertEqual(single_grasp_requirements("Slide 5 mm left and 5 mm right in the same grasp."),
                         dict(min_distance_entries=2, needs_alignment=False))

    def test_visual_evidence_reports_conflicts_without_choosing_a_reference(self):
        rows = [dict(color_hint="pink", role="graspable", guide_max_mm=dict(left=37, right=61)),
                dict(color_hint="gray", role="container"), dict(color_hint="green", role="graspable")]
        for text in ("Use the green item and not a red one.", "把绿色物品放进灰色盒子，不要碰黑色容器",
                     "Slide the pink object 61 mm.", "Slide the pink slider 40 mm then 25 mm.",
                     "Move the pink or the orange object.", "Store the green part in the gray bin.",
                     "先移动粉色滑块20毫米，再把绿色物件移动90毫米", "Move the pink object 0.18 mm.",
                     "Put the item in the container. Do not substitute a yellow object."):
            with self.subTest(text=text):
                self.assertIsNone(visual_conflict(text, rows))
        for text, color, role in (("拿起灰色物块", "gray", "graspable"),
                                  ("Move the white part.", "white", "graspable"),
                                  ("请将粉色物块放入绿色的容器中", "green", "container"),
                                  ("Move the green object into the black box.", "black", "container")):
            with self.subTest(text=text):
                self.assertEqual(visual_conflict(text, rows),
                                 dict(code="unmatched_appearance", color=color, role=role))
        for text in ("粉色滑块向左移动８２毫米。", "Slide the pink part 82 mm only if there is room."):
            self.assertEqual(visual_conflict(text, rows),
                             dict(code="check_travel", requested_mm=82, max_either_way_mm=61))

    def test_aliases_are_optional_validated_scene_metadata(self):
        row = self.scene["entities"][0]
        for aliases in (None, "label", [True], [" "], ["bad\nlabel"], ["a"*65], ["word"]*17):
            row["aliases"] = aliases
            with self.subTest(aliases=aliases), self.assertRaises(AgentError):
                MockBackend(scene=self.scene)
        row["aliases"] = ["容器甲"]
        with AgentRuntime(self.directory, MockBackend(scene=self.scene)) as runtime:
            observed = runtime.observe_scene()
            self.assertEqual(scene_roles(observed)["aliases"], {row["entity_id"]: ["容器甲"]})
            self.assertNotIn("aliases", observed["entities"][1])
            self.assertFalse(runtime.backend.commands)

    def test_custom_scene_through_jsonl_and_no_native_fixture(self):
        with ServiceClient(ROOT, self.directory, python=sys.executable, mock_scene=SCENE) as client:
            roles = client.call("inspect_pick_place")
            self.assertEqual(roles["object_ids"], ["part_17"])
            self.assertEqual(roles["target_ids"], ["tray_A"])
            self.assertFalse(roles["hardware_execution_ready"])
            self.assertFalse(client.events)
        with self.assertRaises(AgentError):
            ServiceClient(ROOT, self.directory, backend="g1-readonly", mock_scene=SCENE)
        with self.assertRaises(AgentError):
            ServiceClient(ROOT, self.directory, backend="g1-control", mock_fault="grasp_miss")
        with self.assertRaises(AgentError):
            ServiceClient(ROOT, self.directory, mock_fault="unknown")

    def test_ambiguous_roles_require_explicit_selection(self):
        other = dict(self.scene["entities"][1], entity_id="other", position_m=[.27, .28, .18])
        self.scene["entities"].insert(0, other)
        with AgentRuntime(self.directory, MockBackend(scene=self.scene)) as runtime:
            roles = AgentTools(runtime).dispatch("inspect_pick_place", {})["result"]
            self.assertEqual(roles["object_ids"], ["other", "part_17"])
            for intent in (demo_intent(), dict(demo_intent(), object_id="tray_A"),
                           dict(demo_intent(), object_id="part_17", target_id="cand_image")):
                with self.assertRaises(AgentError) as invalid:
                    run_demo(runtime, intent)
                self.assertEqual(invalid.exception.code, "ambiguous_intent")
                self.assertFalse(runtime.backend.commands)
            result = run_demo(runtime, dict(demo_intent(), object_id="part_17"))
            self.assertTrue(result["task_verified"])
            self.assertEqual(result["target_id"], "tray_A")
            self.assertEqual(runtime.backend.observe().entity("other").position_m, (.27, .28, .18))

    def test_mock_role_omission_does_not_apply_to_native_scope(self):
        with AgentRuntime(self.directory) as runtime:
            observation = runtime.observe_scene()
            observation["validation_scope"] = "hardware_control"
            with self.assertRaises(AgentError):
                resolve_intent(demo_intent(), observation)

    def test_shape_and_identity_validation_precede_actions(self):
        for change in ({"entity_id": "tray_A"}, {"kind": "unknown"}, {"position_m": [0, True, 0]},
                       {"size_m": [0., .1, .2]}, {"size_m": [.02, float("nan"), .04]}):
            rows = self.scene["entities"]
            with self.subTest(change=change), self.assertRaises(AgentError):
                MockBackend(scene=dict(self.scene, entities=[rows[0], dict(rows[1], **change)]))
        self.scene["entities"][1]["size_m"][0] = .4
        with AgentRuntime(self.directory, MockBackend(scene=self.scene)) as runtime:
            with self.assertRaises(AgentError):
                run_demo(runtime)
            self.assertFalse(runtime.backend.commands)

    def test_new_roles_preserve_feedback_failure(self):
        with AgentRuntime(self.directory, MockBackend(scene=self.scene, fault="grasp_miss")) as runtime:
            result = run_demo(runtime)
            self.assertEqual(result["object_id"], "part_17")
            self.assertEqual(result["status"], "failed")
            self.assertFalse(result["task_verified"])
            self.assertNotIn("transport", [row["name"] for row in runtime.backend.commands])
