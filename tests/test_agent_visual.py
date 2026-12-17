"""Exercise the visual harness, atomic skill and feedback checks without a robot."""
import copy
from dataclasses import replace
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from gpt_g1.agent_backend import MockBackend
from gpt_g1.agent_cli import run_demo
from gpt_g1.agent_client import ServiceClient
from gpt_g1.agent_contracts import AgentError, AxisAlignment, MOTION_ID, MotionRequest
from gpt_g1.agent_memory import MemoryStore
from gpt_g1.agent_motion import motion_evidence
from gpt_g1.agent_policy import demo_intent, resolve_intent
from gpt_g1.agent_runtime import AgentRuntime
from gpt_g1.agent_tool import AgentTools
from gpt_g1.mock_scenario import ScenarioBackend


ROOT = Path(__file__).resolve().parents[1]
SCENE = ROOT / "docs/examples/visual_tabletop.json"


def call(tools, name, **args):
    response = tools.dispatch(name, args)
    if not response["ok"]:
        raise AssertionError(response["error"])
    return response["result"]


def finish(runtime, plan):
    task = runtime.start_skill(plan["plan_id"], "test_visual")
    deadline = time.monotonic() + 5
    while task["status"] in ("queued", "running") and time.monotonic() < deadline:
        runtime.wait_for_events(task["execution_id"], task["last_event_seq"], timeout_s=.5)
        task = runtime.get_task_status(task["execution_id"])
    return runtime.export_episode(task["execution_id"])


class VisualTests(unittest.TestCase):
    def setUp(self):
        self.scene = json.loads(SCENE.read_text(encoding="utf8"))
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def motion_scene(self):
        return json.loads((ROOT / "docs/examples/visual_motion.json").read_text(encoding="utf8"))

    def motion_refs(self, tools):
        view = call(tools, "get_rgbd_view", camera="head")
        return {row["color_hint"]: row["ref"] for row in view["objects"]}

    def test_scripted_rechecks_preserve_a_completed_grasp_and_expire_each_old_view(self):
        scene = self.motion_scene()
        scene.update(schema_version="g1-mock-scenario-v1", changes=[
            dict(after_releases=1, positions_m={"bin_18": [x, .44, .16]}) for x in (.46, .69)])
        backend = ScenarioBackend(scene=scene, vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            refs = self.motion_refs(tools)
            plan = call(tools, "prepare_visual_motion", source_ref=refs["orange"], moves_mm=[[35, 0, 0]])
            self.assertEqual(finish(runtime, plan)["outcome"], "completed")
            sent = list(backend.commands)
            for rev, x in enumerate((.46, .69), 2):
                refs = self.motion_refs(tools)
                args = dict(source_ref=refs["purple"], moves_mm=[dict(align="x", target_ref=refs["blue"])])
                for error in ("stale_scene", "unknown_reference"):
                    self.assertEqual(tools.dispatch("prepare_visual_motion", args)["error"]["code"], error)
                    self.assertEqual(backend.commands, sent)
                world = backend.observe()
                self.assertEqual(world.scene_revision, rev)
                self.assertAlmostEqual(world.entity("part_32").position_m[0], .345)
                self.assertAlmostEqual(world.entity("bin_18").position_m[0], x)
            refs = self.motion_refs(tools)
            plan = call(tools, "prepare_visual_motion", source_ref=refs["purple"],
                        moves_mm=[dict(align="x", target_ref=refs["blue"])])
            self.assertLessEqual(abs(plan["request"]["moves_mm"][0][0] - 130), 2)
            self.assertEqual(backend.commands, sent)
        backend.save_log(self.root / "scene_events.json")
        log = json.loads((self.root / "scene_events.json").read_text())
        self.assertEqual([c.get("change_index") for c in log["checks"]], [None, 0, 1, None])
        self.assertEqual(log["commands"], sent)

    def test_private_scenario_never_publishes_edits_or_hidden_tracks(self):
        scene = self.motion_scene()
        new = dict(scene["entities"][1], entity_id="replacement", rgb=[222, 50, 44])
        scene.update(schema_version="g1-mock-scenario-v1", changes=[
            dict(after_releases=0, remove=["part_57"], add=[new])])
        path = self.root / "scenario.json"
        path.write_text(json.dumps(scene))
        with ServiceClient(ROOT, self.root, python=sys.executable, mock_scene=path, mock_vision="described") as client:
            first = client.call("get_rgbd_view", {"camera": "head"})
            ref = next(r["ref"] for r in first["objects"] if r["color_hint"] == "purple")
            with self.assertRaises(AgentError) as caught:
                client.call("prepare_visual_motion", {"source_ref": ref, "moves_mm": [[0, 30, 0]]})
            self.assertEqual(caught.exception.code, "stale_scene")
            fresh = client.call("get_rgbd_view", {"camera": "head"})
            self.assertEqual({o["color_hint"] for o in fresh["objects"]}, {"orange", "blue", "red"})
            public = json.dumps([first, fresh, client.ready["tools"]])
            for key in ("after_releases", "replacement", "part_57", "positions_m"):
                self.assertNotIn(key, public)
        log = json.loads((self.root / "scene_events.json").read_text())
        self.assertFalse(log["commands"])
        self.assertEqual(log["checks"][0]["after"]["scene_revision"], 1)

    def test_invalid_schedules_fail_before_the_first_command(self):
        initial = self.motion_scene()
        missing_rgb = dict(initial["entities"][1], entity_id="new")
        del missing_rgb["rgb"]
        remove = dict(after_releases=1, remove=["part_32"])
        for changes in (None, [{}], [dict(after_releases=0)], [remove, remove],
                        [dict(remove, after_releases=True)], [dict(remove, remove=["missing"])],
                        [dict(remove, positions_m={"part_32": [.3, .2, .1]})],
                        [dict(remove, positions_m={"part_57": [0., float("nan"), 0.]})],
                        [dict(remove, add=[initial["entities"][0]])], [dict(remove, add=[missing_rgb])],
                        [remove, dict(after_releases=0, remove=["part_57"])],
                        [dict(remove, goal="hidden")]):
            with self.subTest(changes=changes), self.assertRaises(AgentError):
                ScenarioBackend(scene=dict(initial, schema_version="g1-mock-scenario-v1", changes=changes),
                                vision="described")

    def test_relative_path_tracks_the_body_through_a_turn_and_return(self):
        scene = self.motion_scene()
        scene["entities"][1]["entity_id"] = "unseen_84"
        backend = MockBackend(scene=scene, vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")
            self.assertNotIn("unseen_84", json.dumps(view))
            row = next(row for row in view["objects"] if row["color_hint"] == "purple")
            self.assertLessEqual(max(abs(a-b) for a, b in zip(
                view["simulated_surfaces_mm"][row["ref"]], [560, 170, 160])), 2)
            before = backend.observe()
            path = [[40, 0, 0], [0, 40, 0], [0, -40, 0], [-40, 0, 0]]
            plan = call(tools, "prepare_visual_motion", source_ref=row["ref"], moves_mm=path)
            self.assertFalse(backend.commands)
            self.assertEqual(plan["request"]["skill_id"], MOTION_ID)
            episode = finish(runtime, plan)
            self.assertEqual(episode["outcome"], "completed")
            self.assertTrue(episode["task"]["object_task_success"])
            events = [e["data"] for e in episode["events"] if e["kind"] == "motion_step"]
            self.assertEqual([e["delta_mm"] for e in events], path)
            self.assertTrue(all(e["held"] and e["verified"] and e["error_m"] == 0 for e in events))
            self.assertEqual([round(e["measured_m"][0]*1000) for e in events], [600, 600, 600, 560])
            self.assertEqual([round(e["measured_m"][1]*1000) for e in events], [170, 210, 170, 170])
            self.assertEqual(before.entities, backend.observe().entities)
            self.assertEqual(before.tcp_position_m, backend.observe().tcp_position_m)
            self.assertEqual(len({e["owner_thread"] for e in backend.commands}), 1)
            self.assertEqual(episode["task"]["routine_model_requests"], 0)
            memory = MemoryStore(self.root / "memory").ingest(episode)
            self.assertEqual(memory["recipe_candidate"]["goal"], "follow_relative_path_and_release")
            self.assertNotIn("moves_mm", memory["recipe_candidate"])

    def test_motion_guide_uses_registered_axis_and_checks_every_waypoint_and_lift(self):
        scene = self.motion_scene()
        guided = scene["entities"][0]
        guided.update(entity_id="rail_290", guide={"axis": "y", "limits_m": [.12, .30]})
        backend = MockBackend(scene=scene, vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")
            rows = {row["color_hint"]: row for row in view["objects"]}
            self.assertEqual(rows["orange"]["registered_guide"], {"axis": "y", "range_from_here_mm": [-50, 130]})
            ref = rows["orange"]["ref"]
            lift = tools.dispatch("prepare_visual_skill", dict(source_ref=ref, target_ref=rows["blue"]["ref"],
                                                              relation="inside"))
            self.assertEqual(lift["error"]["code"], "constrained_motion")
            for path in ([[1, 0, 0]], [[0, 131, 0], [0, -30, 0]], [[0, 0, 10], [0, 0, -10]]):
                rejected = tools.dispatch("prepare_visual_motion", dict(source_ref=ref, moves_mm=path))
                self.assertEqual(rejected["error"]["code"], "constrained_motion")
            self.assertFalse(backend.commands)
            plan = call(tools, "prepare_visual_motion", source_ref=ref, moves_mm=[[0, 130, 0], [0, -180, 0]])
            self.assertEqual(finish(runtime, plan)["outcome"], "completed")
            self.assertAlmostEqual(backend.observe().entity("rail_290").position_m[1], .12)
            fresh = call(tools, "get_rgbd_view", camera="head")
            row = next(row for row in fresh["objects"] if "registered_guide" in row)
            self.assertEqual(row["registered_guide"]["range_from_here_mm"], [0, 180])

    def test_invalid_guides_and_paths_are_rejected_before_dispatch(self):
        for guide in ({"axis":"z", "limits_m":[.1, .5]}, {"axis":"x", "limits_m":[.6, .7]},
                      {"axis":"x", "limits_m":[.5, .2]}, {"axis":"x", "limits_m":[True, .9]}):
            scene = self.motion_scene()
            scene["entities"][0]["guide"] = guide
            with self.assertRaises(AgentError):
                MockBackend(scene=scene, vision="described")
        backend = MockBackend(scene=self.motion_scene(), vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            refs = self.motion_refs(tools)
            for path in (None, [], ["right"], [[1, 0]], [[1.5, 0, 0]], [[True, 0, 0]], [[0, 0, 0]],
                         [[301, 0, 0]], [[0, 0, 1]], [[0, 0, -1], [0, 0, 1]], [[1, 0, 0]]*9,
                         [{"align": "z", "target_ref": refs["orange"]}],
                         [{"align": "x", "target_ref": refs["purple"]}],
                         [[300, 0, 0], [-300, 0, 0]]):
                with self.subTest(path=path):
                    result = tools.dispatch("prepare_visual_motion", dict(source_ref=refs["purple"], moves_mm=path))
                    self.assertFalse(result["ok"])
            self.assertFalse(backend.commands)

    def test_intermediate_obstacle_rejects_straight_path_and_accepts_lift_over_it(self):
        scene = self.motion_scene()
        scene["entities"][0].update(position_m=[.43, .17, .13])
        backend = MockBackend(scene=scene, vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            ref = self.motion_refs(tools)["purple"]
            blocked = tools.dispatch("prepare_visual_motion", dict(source_ref=ref, moves_mm=[[-240, 0, 0]]))
            self.assertEqual(blocked["error"]["code"], "blocked_path")
            self.assertFalse(backend.commands)
            plan = call(tools, "prepare_visual_motion", source_ref=ref,
                        moves_mm=[[0, 0, 85], [-240, 0, 0], [0, 0, -85]])
            self.assertEqual(finish(runtime, plan)["outcome"], "completed")
            self.assertAlmostEqual(backend.observe().entity("part_57").position_m[0], .32)

    def test_same_alignment_on_moved_landmarks_uses_fresh_sensor_data(self):
        for i, x in enumerate((.46, .61, .69)):
            scene = self.motion_scene()
            scene["entities"][2].update(position_m=[x, .44, .16], entity_id=f"unknown_{i}")
            backend = MockBackend(scene=scene, vision="described")
            with self.subTest(x=x), AgentRuntime(self.root / str(i), backend) as runtime:
                tools = AgentTools(runtime)
                old, refs = self.motion_refs(tools), self.motion_refs(tools)
                bad = dict(source_ref=refs["purple"], moves_mm=[{"align": "x", "target_ref": old["blue"]}])
                self.assertEqual(tools.dispatch("prepare_visual_motion", bad)["error"]["code"], "unknown_reference")
                self.assertFalse(backend.commands)
                plan = call(tools, "prepare_visual_motion", source_ref=refs["purple"],
                            moves_mm=[[20, 0, 0], {"align": "x", "target_ref": refs["blue"]}])
                rule, = plan["request"]["alignments"]
                self.assertEqual(rule, dict(step=2, axis="x", landmark_id=f"unknown_{i}"))
                episode = finish(runtime, plan)
                self.assertEqual(episode["outcome"], "completed")
                steps = [e["data"] for e in episode["events"] if e["kind"] in ("motion_step", "motion_checked")]
                self.assertNotIn("alignments", steps[0])
                for event in steps[1:]:
                    check, = event["alignments"]
                    self.assertEqual(check["target_m"], x)
                    self.assertTrue(check["verified"])
                    self.assertAlmostEqual(check["error_m"], abs(event["measured_m"][0]-x))
                self.assertAlmostEqual(backend.observe().entity("part_57").position_m[0], x, delta=.002)

    def test_biased_surface_cannot_turn_a_wrong_alignment_into_a_success(self):
        from gpt_g1.mock_vision import _surface_points

        def biased(frame, rows):
            points = _surface_points(frame, rows)
            x, y, z = points["bin_18"]
            points["bin_18"] = [x + .015, y, z]
            return points

        backend = MockBackend(scene=self.motion_scene(), vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            refs = self.motion_refs(tools)
            args = dict(source_ref=refs["purple"], moves_mm=[{"align": "x", "target_ref": refs["blue"]}])
            with patch("gpt_g1.mock_vision._surface_points", biased):
                self.assertEqual(tools.dispatch("prepare_visual_motion", args)["error"]["code"], "uncertain_alignment")
            self.assertFalse(backend.commands)
            # After aligning, a perpendicular move retains the constraint. A deliberate
            # move away on the aligned axis supersedes it.
            plan = call(tools, "prepare_visual_motion", source_ref=refs["purple"],
                        moves_mm=[*args["moves_mm"], [0, 20, 0], [-25, 0, 0]])
            episode = finish(runtime, plan)
            self.assertEqual(episode["outcome"], "completed")
            self.assertEqual([bool(e["data"].get("alignments")) for e in episode["events"]
                              if e["kind"] == "motion_step"], [True, True, False])
            releases = [e["data"] for e in episode["events"] if e["kind"] == "motion_checked"]
            self.assertTrue(releases and all(not row.get("alignments") for row in releases))

    def test_alignment_rechecks_body_relative_to_landmark_even_inside_tracking_tolerance(self):
        initial = MockBackend(scene=self.motion_scene(), vision="described").observe()
        rule = AxisAlignment(1, "x", "bin_18")
        for constraints in ((rule, rule), (replace(rule, step=2),), (replace(rule, axis="y"),),
                            (replace(rule, landmark_id="part_57"),), [rule], (None,)):
            with self.subTest(constraints=constraints), self.assertRaises(AgentError):
                MotionRequest("part_57", "obs", ((38, 0, 0),), constraints)
        request = MotionRequest("part_57", "obs", ((38, 0, 0),), (rule,))
        shifted = replace(initial.entity("part_57"), position_m=(.597, .17, .13))
        current = replace(initial, entities=tuple(shifted if e.entity_id == "part_57" else e for e in initial.entities))
        result = motion_evidence(initial, current, request, (.598, .17, .13), step=1, held=False)
        self.assertAlmostEqual(result["error_m"], .001)
        self.assertAlmostEqual(result["alignments"][0]["error_m"], .003)
        self.assertFalse(result["verified"])

    def test_motion_rechecks_before_plan_and_dispatch(self):
        backend = MockBackend(scene=self.motion_scene(), vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            args = dict(source_ref=self.motion_refs(tools)["purple"], moves_mm=[[60, 0, 0]])
            plan = call(tools, "prepare_visual_motion", **args)
            backend.move_entity("part_57", (.5, .17, .13))
            self.assertEqual(tools.dispatch("prepare_visual_motion", args)["error"]["code"], "stale_scene")
            self.assertEqual(finish(runtime, plan)["task"]["error"]["code"], "stale_plan")
            self.assertFalse(backend.commands)
        with AgentRuntime(self.root / "plain", MockBackend()) as runtime:
            self.assertEqual(AgentTools(runtime).dispatch("prepare_visual_motion", args)["error"]["code"], "unknown_tool")
            with self.assertRaises(AgentError):
                runtime.prepare_motion(MotionRequest("any", "obs", ((40, 0, 0),)))

    def test_motion_fails_on_lost_grasp_support_and_post_release_mismatch(self):
        for fault in ("grasp_miss", "drop_during_transport", "support_missing", "target_miss"):
            backend = MockBackend(scene=self.motion_scene(), vision="described", fault=fault)
            with self.subTest(fault=fault), AgentRuntime(self.root / fault, backend) as runtime:
                tools = AgentTools(runtime)
                plan = call(tools, "prepare_visual_motion", source_ref=self.motion_refs(tools)["purple"],
                            moves_mm=[[40, 0, 0], [0, 50, 0]])
                episode = finish(runtime, plan)
                self.assertEqual(episode["outcome"], "failed")
                self.assertFalse(episode["task"]["task_verified"])
                names = [c["name"] for c in backend.commands]
                self.assertEqual(names[-1], "stop")
                self.assertEqual("release" in names, fault == "target_miss")
                if fault == "drop_during_transport":
                    self.assertEqual(episode["task"]["error"]["code"], "grasp_lost")
                    self.assertNotIn("move_by_2", names)

    def test_observation_modes_show_the_same_image_with_separate_evidence(self):
        outputs = {}
        for mode in ("image", "rgbd", "ranked"):
            backend = MockBackend(scene=self.scene, vision=mode)
            with AgentRuntime(self.root / mode, backend) as runtime:
                tools = AgentTools(runtime)
                view = call(tools, "get_rgbd_view", camera="head")
                self.assertFalse(view["for_motion"])
                self.assertTrue(view["simulation_only"])
                self.assertNotIn("unit_75", json.dumps(view))
                outputs[mode] = Path(view["labeled_artifact"]).read_bytes()
                self.assertNotEqual(outputs[mode], Path(view["view_artifact"]).read_bytes())
                self.assertEqual(["surface_xyz_mm" in row for row in view["objects"]], [mode == "rgbd"]*4)
                self.assertEqual(mode == "ranked", "graspable_comparison" in view)
                if mode == "ranked":
                    summary = view["graspable_comparison"]
                    self.assertTrue(summary["nearest_to_camera"].startswith("C-"))
                    self.assertTrue(summary["widest"].startswith("C-"))
                if mode == "image":
                    self.assertFalse(tools.dispatch("find_object", {})["ok"])
                    self.assertFalse(tools.dispatch("get_rgbd_view", {"camera": "head", "queries": []})["ok"])
                self.assertFalse(backend.commands)
        self.assertEqual(len(set(outputs.values())), 1)

    def test_new_view_invalidates_old_refs_and_moving_scene_invalidates_preparation(self):
        backend = MockBackend(scene=self.scene, vision="rgbd")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            def references():
                rows = call(tools, "get_rgbd_view", camera="head")["objects"]
                return {"source_ref": rows[1]["ref"], "target_ref": rows[3]["ref"], "relation": "inside"}
            old, current = references(), references()
            self.assertEqual(tools.dispatch("prepare_visual_skill", old)["error"]["code"], "unknown_reference")
            self.assertFalse(tools.dispatch("prepare_visual_skill", dict(current, source_ref="unit_75"))["ok"])
            self.assertFalse(tools.dispatch("prepare_visual_skill", dict(current, relation="unknown"))["ok"])
            plan = call(tools, "prepare_visual_skill", **current)
            backend.move_entity("unit_75", (.284, .155, .13))
            self.assertEqual(tools.dispatch("prepare_visual_skill", current)["error"]["code"], "stale_scene")
            self.assertEqual(finish(runtime, plan)["task"]["error"]["code"], "stale_plan")
            self.assertFalse(backend.commands)

    def test_mark_stays_with_appearance_when_objects_exchange_positions_but_refs_expire(self):
        backend = MockBackend(scene=self.scene, vision="described", fault="swap_once")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            first = call(tools, "get_rgbd_view", camera="head")
            old = {r["color_hint"]: r["ref"] for r in first["objects"]}
            request = dict(source_ref=old["red"], target_ref=old["green"], relation="inside")
            self.assertEqual(tools.dispatch("prepare_visual_skill", request)["error"]["code"], "stale_scene")
            second = call(tools, "get_rgbd_view", camera="head")
            new = {r["color_hint"]: r["ref"] for r in second["objects"]}
            self.assertEqual({k: v[0] for k, v in old.items()}, {k: v[0] for k, v in new.items()})
            self.assertTrue(set(old.values()).isdisjoint(new.values()))
            self.assertEqual(first["graspable_comparison"]["leftmost"], old["red"])
            self.assertEqual(second["graspable_comparison"]["leftmost"], new["yellow"])
            self.assertEqual(tools.dispatch("prepare_visual_skill", request)["error"]["code"], "unknown_reference")
            plan = call(tools, "prepare_visual_skill", source_ref=new["red"], target_ref=new["green"],
                        relation="inside")
            self.assertEqual(finish(runtime, plan)["plan"]["request"]["object_id"], "unit_75")

    def test_match_order_does_not_give_identical_pieces_hidden_identity(self):
        self.scene["entities"][2]["rgb"] = self.scene["entities"][0]["rgb"]
        backend = MockBackend(scene=self.scene, vision="described", fault="swap_once")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            first = call(tools, "get_rgbd_view", camera="head")
            backend.before_visual_prepare()
            second = call(tools, "get_rgbd_view", camera="head")
            for view in (first, second):
                self.assertEqual(view["selection"]["source_refs"], [])
                left = view["graspable_comparison"]["leftmost"]
                self.assertTrue(left.startswith("B-"))
            result = tools.dispatch("prepare_visual_skill", {
                "source_ref": left, "target_ref": second["objects"][0]["ref"], "relation": "inside"})
            self.assertEqual(result["error"]["code"], "ambiguous_selection")
            self.assertFalse(backend.commands)

    def test_measured_appearance_and_container_selection_share_the_execution_guard(self):
        rows = self.scene["entities"]
        rows[3]["rgb"] = rows[1]["rgb"]
        for order in (None, "rightmost"):
            backend = MockBackend(scene=self.scene, vision="described", target_order=order)
            with AgentRuntime(self.root / str(order), backend) as runtime:
                tools = AgentTools(runtime)
                view = call(tools, "get_rgbd_view", camera="head")
                self.assertEqual([r["color_hint"] for r in view["objects"]], ["blue", "red", "yellow", "blue"])
                refs = [r["ref"] for r in view["objects"]]
                self.assertEqual(view["selection"]["source_refs"], refs[1:3])
                self.assertEqual(view["selection"]["inside_refs"], [refs[3]] if order else [])
                self.assertEqual(view["selection"]["landmark_refs"], refs[1:] if order else refs[1:3])
                for target in (refs[0], refs[3]):
                    result = tools.dispatch("prepare_visual_skill", {
                        "source_ref": refs[1], "target_ref": target, "relation": "inside"})
                    self.assertEqual(result["ok"], target in view["selection"]["inside_refs"])
                self.assertNotIn("bin_", json.dumps(view))
                self.assertFalse(backend.commands)

    def test_matching_pieces_may_have_different_source_and_landmark_qualifiers(self):
        self.scene["entities"][2]["rgb"] = self.scene["entities"][0]["rgb"]
        backend = MockBackend(scene=self.scene, vision="described", source_order="rightmost",
                              target_order="leftmost")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")
            a, b, c, d = [row["ref"] for row in view["objects"]]
            self.assertEqual(view["selection"], {"source_refs": [c], "inside_refs": [a, d],
                                                 "landmark_refs": [a, b, d]})
            result = tools.dispatch("prepare_visual_skill", {
                "source_ref": b, "target_ref": c, "relation": "right_of"})
            self.assertEqual(result["error"]["code"], "wrong_qualifier")
            call(tools, "prepare_visual_skill", source_ref=c, target_ref=b, relation="right_of")
            self.assertFalse(backend.commands)

    def test_simulated_vertical_order_excludes_containers_and_clears_stale_measurements(self):
        from gpt_g1.mock_vision import TabletopSession
        with AgentRuntime(self.root, MockBackend(scene=self.scene, vision="described")) as runtime:
            session = TabletopSession(runtime)
            current = session.view("head")
            if current["stale"]:
                current = session.view("head")
            refs = {row["color_hint"]:row["ref"] for row in current["objects"]}
            self.assertEqual(current["simulated_vertical_order"],
                             dict(axis="base_link.z", min_gap_mm=5, highest_surface=refs["yellow"],
                                  lowest_surface=refs["red"]))
            session.clock = lambda: time.monotonic() + 1.
            stale = session.view("head")
            self.assertTrue(stale["stale"])
            self.assertFalse(stale["graspable_comparison"]["available"])
            self.assertNotIn("simulated_vertical_order", stale)
            self.assertNotIn("simulated_surfaces_mm", stale)
            self.assertIn("simulated_spans_mm", current)
            self.assertNotIn("simulated_spans_mm", stale)
            self.assertFalse(runtime.backend.commands)

    def test_rgbd_queries_and_measurement_use_raw_grid_and_disallow_unknown_motion_handles(self):
        with AgentRuntime(self.root, MockBackend(scene=self.scene, vision="rgbd")) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head",
                        queries=[{"label": "red", "rgb": [222, 50, 44]}, {"label": "yellow", "rgb": [228, 187, 25]}])
            regions = [{"label": row["label"], "box_px": row["candidates"][0]["box_px"]} for row in view["matches"]]
            measured = call(tools, "measure_rgbd", frame_id=view["frame_id"], regions=regions, compare=True)
            self.assertEqual(measured["comparison"]["nearest_to_camera"], "yellow")
            self.assertEqual(measured["comparison"]["widest"], "yellow")
            self.assertEqual(measured["comparison"]["leftmost"], "red")
            self.assertFalse(measured["for_motion"])
            preview = measured["base_link_preview"]
            self.assertEqual(preview["basis"], "simulation")
            self.assertFalse(preview["for_motion"] or measured["camera_to_robot_verified"])
            for projected, (x, y, z) in zip(preview["surfaces"], ((.30, .15, .16), (.59, .15, .20))):
                for actual, expected in zip(projected["point_m"], (x, y, z)):
                    self.assertAlmostEqual(actual, expected, delta=.002)
            candidate = view["matches"][0]["candidates"][0]["candidate_id"]
            request = dict(source_ref=candidate, target_ref=view["objects"][3]["ref"], relation="inside")
            self.assertEqual(tools.dispatch("prepare_visual_skill", request)["error"]["code"], "unknown_reference")
            self.assertFalse(runtime.backend.commands)

    def test_jsonl_real_service_relative_transfer_and_post_view(self):
        for relation in ("inside", "left_of", "right_of"):
            with self.subTest(relation=relation), ServiceClient(
                ROOT, self.root / relation, python=sys.executable, mock_scene=SCENE, mock_vision="ranked"
            ) as client:
                view = client.call("get_rgbd_view", {"camera": "head"})
                source = view["graspable_comparison"]["nearest_to_camera"]
                anchor = view["objects"][0 if relation == "inside" else 1]["ref"]
                plan = client.call("prepare_visual_skill", {
                    "source_ref": source, "target_ref": anchor, "relation": relation})
                task = client.call("start_skill", {"plan_id": plan["plan_id"], "request_id": "test"})
                done = client.wait_task(task["execution_id"])
                self.assertTrue(done["task_verified"])
                self.assertEqual(done["command_count"], 9)
                episode = client.call("export_episode", {"execution_id": task["execution_id"]})
                evidence = [event["data"] for event in episode["events"] if event["kind"] == "placement_checked"]
                self.assertTrue(all(row["verified"] and row["unchanged_others"] for row in evidence))
                self.assertEqual(evidence[-1]["relation"], relation)
                self.assertEqual(episode["plan"]["request"]["object_id"], "unit_41")
                if relation != "inside":
                    self.assertAlmostEqual(evidence[-1]["relative_xyz_m"][0], -.13 if relation == "left_of" else .13)
                again = client.call("get_rgbd_view", {"camera": "head"})
                self.assertNotEqual(again["frame_id"], view["frame_id"])
                self.assertEqual(len(again["objects"]), 4)

    def test_target_shift_during_execution_stops_before_release(self):
        class MovingScene(MockBackend):
            def perform(self, action, *args):
                result = super().perform(action, *args)
                if action.name == "transport":
                    self.move_entity("bin_11", (.625, .425, .16))
                return result

        backend = MovingScene(scene=self.scene)
        with AgentRuntime(self.root, backend) as runtime:
            intent = dict(demo_intent(), object_id="unit_41", target_id="bin_11")
            report = run_demo(runtime, intent)
            self.assertEqual(report["status"], "failed")
            self.assertNotIn("release", [command["name"] for command in backend.commands])
            self.assertEqual(runtime.observe_scene()["held_object_id"], "unit_41")

    def test_observed_release_does_not_snap_a_miss_to_target(self):
        backend = MockBackend(scene=self.scene, fault="target_miss")
        with AgentRuntime(self.root, backend) as runtime:
            payload = resolve_intent(dict(demo_intent(), object_id="unit_75", target_id="bin_11"),
                                     runtime.observe_scene())
            episode = finish(runtime, runtime.prepare_skill(payload))
            self.assertEqual(episode["outcome"], "failed")
            checked = [e["data"] for e in episode["events"] if e["kind"] == "placement_checked"]
            self.assertFalse(checked[-1]["relation_satisfied"])
            self.assertNotEqual(checked[-1]["position_m"], checked[-1]["target_position_m"])
            self.assertFalse(episode["task"]["task_verified"])

    def test_occupied_destination_and_overlapping_surfaces_cannot_move(self):
        rows = self.scene["entities"]
        rows[3]["position_m"] = [.17, .15, .14]
        with AgentRuntime(self.root, MockBackend(scene=self.scene)) as runtime:
            payload = resolve_intent(dict(demo_intent(), object_id="unit_41", target_id="unit_75",
                                          relation="left_of"), runtime.observe_scene())
            with self.assertRaises(AgentError) as error:
                runtime.prepare_skill(payload)
            self.assertEqual(error.exception.code, "occupied_destination")
            self.assertFalse(runtime.backend.commands)
        rows[3] = dict(copy.deepcopy(rows[0]), entity_id="other")
        with AgentRuntime(self.root / "occluded", MockBackend(scene=self.scene, vision="rgbd")) as runtime:
            result = AgentTools(runtime).dispatch("get_rgbd_view", {"camera": "head"})
            self.assertEqual(result["error"]["code"], "ambiguous_detection")
            self.assertFalse(runtime.backend.commands)

    def test_no_native_bridge_for_synthetic_references(self):
        with self.assertRaises(AgentError):
            ServiceClient(ROOT, self.root, backend="g1-control", mock_vision="rgbd")
        with self.assertRaises(AgentError):
            ServiceClient(ROOT, self.root, mock_fault="swap_once")
        with self.assertRaises(AgentError):
            MockBackend(vision="rgbd")
        with AgentRuntime(self.root, MockBackend()) as runtime:
            tools = AgentTools(runtime)
            self.assertEqual(tools.dispatch("prepare_visual_skill", {})["error"]["code"], "unknown_tool")

    def test_second_placement_cannot_overwrite_an_occupied_center(self):
        backend = MockBackend(scene=self.scene, vision="ranked")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")["objects"]
            plan = call(tools, "prepare_visual_skill", source_ref=view[2]["ref"], target_ref=view[3]["ref"],
                        relation="inside")
            self.assertEqual(finish(runtime, plan)["outcome"], "completed")
            count = len(backend.commands)
            view = call(tools, "get_rgbd_view", camera="head")["objects"]
            source = next(r for r in view if r["role"] == "graspable" and r["box_px"][1] > 224)
            target = next(r for r in view if r["role"] == "container" and r["box_px"][0] > 320)
            result = tools.dispatch("prepare_visual_skill", {
                "source_ref": source["ref"], "target_ref": target["ref"], "relation": "inside"})
            self.assertEqual(result["error"]["code"], "occupied_destination")
            self.assertEqual(len(backend.commands), count)

    def test_similar_colors_need_a_unique_measured_tie_breaker(self):
        rows = self.scene["entities"]
        rows[2]["rgb"] = [211, 49, 46]
        for order, winner in ((None, None), ("leftmost", 1), ("nearest_to_camera", 2)):
            backend = MockBackend(scene=self.scene, vision="ranked", source_order=order)
            with AgentRuntime(self.root / str(order), backend) as runtime:
                tools = AgentTools(runtime)
                view = call(tools, "get_rgbd_view", camera="head")["objects"]
                for i in (1, 2):
                    self.assertEqual(view[i]["similar_color_count"], 2)
                    result = tools.dispatch("prepare_visual_skill", {
                        "source_ref": view[i]["ref"], "target_ref": view[3]["ref"], "relation": "inside"})
                    self.assertEqual(result["ok"], i == winner)
                    if i != winner:
                        expected = "wrong_qualifier" if order else "ambiguous_selection"
                        self.assertEqual(result["error"]["code"], expected)
                self.assertFalse(backend.commands)
        rows[2]["position_m"][2] = .111
        with AgentRuntime(self.root / "tie", MockBackend(scene=self.scene, vision="rgbd",
                                                       source_order="nearest_to_camera")) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")["objects"]
            result = tools.dispatch("prepare_visual_skill", {
                "source_ref": view[2]["ref"], "target_ref": view[3]["ref"], "relation": "inside"})
            self.assertEqual(result["error"]["code"], "ambiguous_selection")
            self.assertFalse(runtime.backend.commands)

    def test_changed_appearance_invalidates_old_binding_even_if_position_matches(self):
        backend = MockBackend(scene=self.scene, vision="ranked")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")["objects"]
            backend.appearances["unit_75"] = ((216, 25, 34), "rectangle")
            result = tools.dispatch("prepare_visual_skill", {
                "source_ref": view[1]["ref"], "target_ref": view[3]["ref"], "relation": "inside"})
            self.assertEqual(result["error"]["code"], "stale_scene")

    def test_distinct_red_shades_still_require_a_user_qualifier(self):
        self.scene["entities"][2]["rgb"] = [142, 24, 26]
        backend = MockBackend(scene=self.scene, vision="described")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")
            self.assertEqual(view["selection"]["source_refs"], [])
            for row in view["objects"][1:3]:
                self.assertEqual(row["color_hint"], "red")
                result = tools.dispatch("prepare_visual_skill", {
                    "source_ref": row["ref"], "target_ref": view["objects"][0]["ref"], "relation": "inside"})
                self.assertEqual(result["error"]["code"], "ambiguous_selection")
            self.assertFalse(backend.commands)

    def test_one_time_disturbance_requires_new_refs_before_dispatch(self):
        with self.assertRaises(AgentError):
            MockBackend(fault="swap_once", scene=self.scene)
        backend = MockBackend(scene=self.scene, vision="ranked", fault="swap_once")
        with AgentRuntime(self.root, backend) as runtime:
            tools = AgentTools(runtime)

            def select():
                view = call(tools, "get_rgbd_view", camera="head")
                return dict(source_ref=view["graspable_comparison"]["nearest_to_camera"],
                            target_ref=view["objects"][3]["ref"], relation="inside")

            previous = select()
            self.assertEqual(tools.dispatch("prepare_visual_skill", previous)["error"]["code"], "stale_scene")
            self.assertEqual(tools.dispatch("prepare_visual_skill", previous)["error"]["code"], "unknown_reference")
            self.assertFalse(backend.commands)
            current = select()
            self.assertNotEqual(previous["source_ref"][0], current["source_ref"][0])
            plan = call(tools, "prepare_visual_skill", **current)
            episode = finish(runtime, plan)
            self.assertEqual(episode["outcome"], "completed")
            self.assertEqual(episode["plan"]["request"]["object_id"], "unit_41")
            self.assertEqual(runtime.observe_scene()["scene_revision"], 2)
            self.assertEqual(len(backend.commands), 9)

    def test_comparison_never_picks_an_overlapping_or_invalid_surface(self):
        with AgentRuntime(self.root, MockBackend(scene=self.scene, vision="rgbd")) as runtime:
            tools = AgentTools(runtime)
            view = call(tools, "get_rgbd_view", camera="head")
            left, right = view["objects"][1:3]
            for box, label, reason in (
                (left["box_px"], "b", "overlapping_boxes"),
                ([-1, 0, 10, 10], "b", "need_all_surfaces"),
                (right["box_px"], "a", "duplicate_label"),
            ):
                result = call(tools, "measure_rgbd", frame_id=view["frame_id"], compare=True,
                              regions=[{"label": "a", "box_px": left["box_px"]}, {"label": label, "box_px": box}])
                self.assertEqual(result["comparison"], {"available": False, "reason": reason})
