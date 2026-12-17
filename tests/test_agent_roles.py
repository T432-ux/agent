import json
from pathlib import Path
import sys
import tempfile
import unittest

from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_cli import run_demo
from gpt_g1.agent_client import ServiceClient
from gpt_g1.agent_contracts import AgentError
from gpt_g1.agent_policy import (
    contradicts_visual_roles,
    demo_intent,
    grounded_roles,
    resolve_intent,
    scene_roles,
    placement_without_path,
    requests_vertical_order,
    single_grasp_requirements,
    straight_alignment_axis,
    visual_conflict,
)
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

    def test_containment_does_not_require_a_separate_approach(self):
        for text in (
            "Pick an object and place it in the bin.",
            "Put the green piece inside the box.",
            "把最上方的物体放入蓝色容器。",
            "先把红色物体放进灰色盒子，再把黄色物体放入蓝色盒子。",
        ):
            with self.subTest(text=text):
                self.assertTrue(placement_without_path(text))
        for text in (
            "Place the piece inside the bin after a 12 mm slide.",
            "Align X, then put it in the bin.",
            "Pick it up. If in doubt, put it in the bin.",
            "Move the block or put it in the bin.",
            "先对齐坐标再放入盒子。",
            "将物块平移九厘米后放入盒子。",
            "Grab the box.",
        ):
            with self.subTest(text=text):
                self.assertFalse(placement_without_path(text))

    def test_explicit_straight_alignment_never_selects_an_object_or_overrides_multi_step_tasks(
        self,
    ):
        self.assertEqual(
            straight_alignment_axis("Slide straight to match the bin's X coordinate."),
            "x",
        )
        self.assertEqual(
            straight_alignment_axis(
                "直线移动物体，使其与盒子的Ｙ坐标相同。若未找到则停止。"
            ),
            "y",
        )
        self.assertEqual(
            straight_alignment_axis(
                "沿纵向移动到与另一个物体的 y 坐标相同的位置，再松手。"
            ),
            "y",
        )
        self.assertEqual(
            straight_alignment_axis(
                "Slide horizontally to match the slider's x, then release."
            ),
            "x",
        )
        for text in (
            "Move straight 10 mm then align x.",
            "Slide straight to match x or y.",
            "Put it in the bin and align the other object straight along x.",
            "Follow the guide. If a straight X alignment is impossible, stop.",
            "直线移动，按x和y的顺序对齐。",
            "先放入容器，再沿直线对齐y坐标。",
            "Align x in one grasp after lifting.",
            "Move straight until it touches the box.",
            "Go straight along x in the same grasp.",
            "Keep x the same and slide straight ahead.",
            "Keep the same x while you move straight down.",
            "直线前进，保持x坐标不变。",
            "Move straight on x, matching the color of the box.",
            "Move horizontally and then match x with the other piece.",
            "沿横向移动后，再将另一个物品与 x 坐标对齐。",
            "沿纵向移动并与黄色物块的 x 坐标对齐。",
        ):
            with self.subTest(text=text):
                self.assertIsNone(straight_alignment_axis(text))

    def test_surface_ties_only_veto_an_explicit_requirement_for_that_extreme(self):
        rows = [dict(color_hint="orange", role="container", ref="B2")]
        view = dict(highest_surface=None, lowest_surface="D2", min_gap_mm=5)
        for text in (
            "Move the piece with the highest top surface.",
            "移动顶面最高的物块。",
            "Slide the highest piece. If not unique, stop.",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    visual_conflict(text, rows, vertical=view),
                    dict(
                        code="ambiguous_selection",
                        role="graspable",
                        criterion="highest_surface",
                        min_gap_mm=5,
                    ),
                )
        for text in (
            "Move the lowest piece.",
            "把顶面最低的物体移走。",
            "Move either the highest or lowest.",
            "Move it. If the highest piece obstructs it, stop.",
            "Compare surface heights.",
            "Move the object with the same color as the highest container.",
            "Select the highest of the two small pieces.",
            "Find the highest shelf.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(visual_conflict(text, rows, vertical=view))
        reverse = dict(view, highest_surface="D2", lowest_surface=None)
        self.assertEqual(
            visual_conflict("只选顶面最低的物件。", rows, vertical=reverse)[
                "criterion"
            ],
            "lowest_surface",
        )

    def test_unavailable_appearance_requires_a_requested_role(self):
        rows = [
            dict(color_hint="purple", role="graspable", ref=None, needs_choice=True),
            dict(color_hint="purple", role="container", ref="C8"),
            dict(color_hint="orange", role="graspable", ref="B8"),
        ]
        self.assertIsNone(
            visual_conflict("Put the orange piece in the purple bin.", rows)
        )
        self.assertEqual(
            visual_conflict("Move the purple piece.", rows),
            dict(code="ambiguous_selection", color="purple", role="graspable"),
        )
        rows[0]["ref"] = "D8"
        self.assertIsNone(visual_conflict("Move the purple piece.", rows))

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

    def test_role_contradictions_require_the_same_explicit_colors(self):
        proposal = ["purple graspable", "blue container"]
        self.assertTrue(
            contradicts_visual_roles(
                "Match the purple piece to the blue block.", proposal
            )
        )
        self.assertTrue(
            contradicts_visual_roles("把紫色物块与蓝色物体对齐。", proposal)
        )
        for text in (
            "Match the purple piece to the blue container.",
            "Move purple toward blue.",
            "Move either the purple piece or the blue block.",
            "Move the purple piece and the blue block, then the green block.",
            "Move the purple piece. If the blue block is missing, stop.",
        ):
            with self.subTest(text=text):
                self.assertFalse(contradicts_visual_roles(text, proposal))

    def test_compound_fallback_lists_stay_outside_positive_roles(self):
        rows = [
            dict(color_hint="blue", role="graspable"),
            dict(color_hint="orange", role="container"),
        ]
        for instruction in (
            "Match the blue piece to the orange piece. If it is missing, unclear or blocked, stop.",
            "Match the blue piece to the orange piece, if there is an error, a tie or doubt, stop.",
            "把蓝色物体移至橙色物体旁边。若有遮挡，物体缺失或不唯一，停下。",
            "Choose the orange item. Otherwise, leave the blue piece or another object alone.",
        ):
            with self.subTest(instruction=instruction):
                self.assertEqual(
                    visual_conflict(instruction, rows),
                    dict(code="unmatched_appearance", color="orange", role="graspable"),
                )
        for instruction in (
            "Use the blue piece. If it is missing, red, yellow or gray, stop.",
            "Pick either the orange piece or the blue piece. If missing, blocked or ambiguous, stop.",
            "移动蓝色物体或橙色物体。若有遮挡，找不到或不确定，则停止。",
        ):
            with self.subTest(instruction=instruction):
                self.assertIsNone(visual_conflict(instruction, rows))

    def test_conditional_alternatives_do_not_disable_required_roles(self):
        rows = [dict(color_hint="green", role="graspable")]
        for text in (
            "Match the green bin. If it is missing or ambiguous, or the path is blocked, stop.",
            "将物块与绿色盒子对齐。若有遮挡，或者条件不满足，停止。",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    visual_conflict(text, rows),
                    dict(code="unmatched_appearance", color="green", role="container"),
                )
        for text in (
            "Move the green piece, or the red piece.",
            "移动绿色物体，或移动黄色物体。",
            "Move the green piece. If that fails, or the red bin is absent, stop.",
        ):
            with self.subTest(text=text):
                self.assertIsNone(visual_conflict(text, rows))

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
