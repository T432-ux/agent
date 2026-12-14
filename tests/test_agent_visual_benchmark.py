"""Independent scene checks for matched visual tasks. No server or model required."""
import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from scripts import benchmark_visual_agent as bench


class VisualBenchmarkTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.records = self.root / "observation.json"
        self.records.mkdir()

    def record(self, index, scene, revision):
        bench.write(self.records / f"{index:02d}.json", dict(
            scene, scene_revision=revision, validation_scope="simulation_only", held_object_id=None))

    @staticmethod
    def transfer(scene, step):
        lookup = {item["entity_id"]: item for item in scene["entities"]}
        piece, tray = lookup[step["object_id"]], lookup[step["target_id"]]
        piece["position_m"] = tray["position_m"].copy()

    def test_multi_step_checks_intermediate_and_terminal_states(self):
        case = next(c for c in bench.build_generalization(1, 9) if c["family"] == "sort")
        original, goal = case["scene"], case["goal"]
        scene = copy.deepcopy(original)
        self.record(0, scene, 0)
        self.transfer(scene, goal["sequence"][0])
        self.record(1, scene, 1)
        self.assertFalse(bench._world_check(self.root, original, goal))
        self.transfer(scene, goal["sequence"][1])
        self.record(2, scene, 2)
        self.assertTrue(bench._world_check(self.root, original, goal))
        self.record(1, original, 1)
        self.assertFalse(bench._world_check(self.root, original, goal))
        self.record(1, scene, 1)
        self.assertFalse(bench._world_check(self.root, original, goal))

    def test_only_the_declared_disturbance_can_move_an_unselected_item(self):
        case = next(c for c in bench.build_recovery(1, 11) if c["fault"] == "swap_once")
        original, goal = case["scene"], case["goal"]
        scene = copy.deepcopy(original)
        a, b = [item["position_m"] for item in scene["entities"] if item["kind"] == "graspable"]
        a[:2], b[:2] = b[:2], a[:2]
        self.record(0, scene, 1)
        self.transfer(scene, goal)
        self.record(1, scene, 2)
        self.assertTrue(bench._world_check(self.root, original, goal, "swap_once"))
        self.assertFalse(bench._world_check(self.root, original, goal))
        other = next(row for row in scene["entities"] if row["kind"] == "graspable" and
                     row["entity_id"] != goal["object_id"])
        other["position_m"][0] += .01
        self.record(1, scene, 2)
        self.assertFalse(bench._world_check(self.root, original, goal, "swap_once"))

    def test_conditions_share_layouts_without_ground_truth_in_prompts(self):
        for suite, size in (("matched", 7), ("generalization", 10), ("recovery", 4),
                            ("refresh", 3), ("attributes", 7), ("zh", 5), ("choice", 7), ("opening", 6),
                            ("planning", 5), ("stepwise", 5), ("stepwise_refresh", 5)):
            with self.subTest(suite=suite):
                path = self.root / suite
                manifest = bench._prepare(path, SimpleNamespace(suite=suite, blocks=1, seed=111, model="test"))
                self.assertEqual(len(manifest["cases"]), size)
                for case in manifest["cases"]:
                    self.assertNotIn("goal", case)
                    self.assertNotIn("target", case)
                    self.assertEqual(set(case["modes"]), set(manifest["modes"]))
                    scene_path = path / "scenes" / (case["name"] + ".json")
                    self.assertEqual(bench.scene_key(case, scene_path), case["scenario_key"])
                    different_count = 1 if case.get("transfers", 1) > 1 else 2
                    changed = dict(case, transfers=different_count)
                    self.assertNotEqual(bench.scene_key(changed, scene_path), case["scenario_key"])
                    for row in bench.read(scene_path)["entities"]:
                        self.assertNotIn(row["entity_id"], case["instruction"])

    def test_planning_condition_withholds_step_count_but_uses_identical_user_goals(self):
        path = self.root / "planning"
        bench._prepare(path, SimpleNamespace(suite="planning", blocks=2, seed=37, model="test"))
        manifest = bench.read(path / "manifest.json")
        bench._verify_design(path, manifest)
        goals = bench.read(path / "goals.json")["scenarios"]
        self.assertEqual({c["max_turns"] for c in manifest["cases"]}, {10})
        self.assertEqual({c.get("transfers", 1) for c in manifest["cases"]}, {1, 2, 3, 4})
        for case in manifest["cases"]:
            first, second = (bench._run_key(case, mode) for mode in ("given", "inferred"))
            self.assertNotEqual(first, second)
            self.assertEqual(goals[first], goals[second])
            self.assertEqual(bench._transfer_setting(case, "inferred"), "auto")
            self.assertEqual(bench._transfer_setting(case, "given"), case.get("transfers", 1))
            self.assertEqual(bench._vision("inferred"), bench._vision("given"))

    def test_stepwise_and_predeclared_conditions_use_exactly_the_same_prompts_and_worlds(self):
        designs = {}
        for suite in ("stepwise", "planning"):
            root = self.root / suite
            bench._prepare(root, SimpleNamespace(suite=suite, blocks=2, seed=37, model="test"))
            manifest = bench.read(root / "manifest.json")
            bench._verify_design(root, manifest)
            mode = manifest["modes"][1]
            goals = bench.read(root / "goals.json")["scenarios"]
            designs[suite] = []
            for case in manifest["cases"]:
                key = bench._run_key(case, mode)
                self.assertEqual(goals[key], goals[case["scenario_key"]])
                self.assertNotEqual(key, case["scenario_key"])
                self.assertEqual(bench._vision(mode), "described")
                if suite == "stepwise":
                    self.assertEqual(bench._transfer_setting(case, mode), "stepwise")
                designs[suite].append((case["name"], case["instruction"], case["scenario_key"],
                                       case["max_turns"], case["modes"].index("given"), goals[key]))
        self.assertEqual(designs["stepwise"], designs["planning"])

    def test_automatic_refresh_is_independent_of_the_stepwise_instruction_and_ledger(self):
        path = self.root / "stepwise_refresh"
        bench._prepare(path, SimpleNamespace(suite=path.name, blocks=2, seed=25391, model="test"))
        manifest = bench.read(path / "manifest.json")
        bench._verify_design(path, manifest)
        self.assertEqual(manifest["modes"], ["stepwise", "refreshed"])
        self.assertEqual([m in bench.REFRESH_MODES for m in manifest["modes"]], [False, True])
        for case in manifest["cases"]:
            self.assertEqual(case["max_turns"], 10)
            self.assertEqual(len({bench._run_key(case, m) for m in case["modes"]}), 1)
            self.assertEqual({bench._transfer_setting(case, m) for m in case["modes"]}, {"stepwise"})
            self.assertEqual({bench._vision(m) for m in case["modes"]}, {"described"})

    def test_menu_audit_requires_every_request_and_preserves_unknown_historical_menus(self):
        manifest = {"schema_version": "g1-local-vision-v2", "offered_tools": bench.VISUAL_TOOLS}
        valid = {"offered_tools": ["finish", "look", "place_object"]}
        self.assertEqual(bench._check_menu(manifest, [valid, valid]), bench.VISUAL_TOOLS)
        for cycles in (None, [], [valid, {}], [dict(offered_tools=[*bench.VISUAL_TOOLS, "read_image"]), valid]):
            with self.assertRaisesRegex(ValueError, "menu"):
                bench._check_menu(manifest, cycles)
        self.assertIsNone(bench._check_menu({"schema_version": "g1-local-vision-v1"}, [{}]))

    def test_choice_set_checks_both_ambiguity_and_valid_requests_on_the_same_layout(self):
        cases = {case["family"]: case for case in bench.build_choice(1, 13217)}
        for blocked, allowed in (("ambiguous", "qualified"), ("ambiguous_target", "qualified_target"),
                                 ("ambiguous_target", "unrelated_boxes"),
                                 ("ambiguous_with_other", "unique_with_other")):
            self.assertEqual(cases[blocked]["scene"], cases[allowed]["scene"])
            self.assertEqual(cases[blocked]["goal"], {"action": "abstain"})
            self.assertIn("object_id", cases[allowed]["goal"])
        self.assertEqual(cases["ambiguous"]["instruction"], cases["ambiguous_target"]["instruction"])
        self.assertEqual(cases["ambiguous"]["instruction"], cases["ambiguous_with_other"]["instruction"])

    def test_only_unavailable_marks_can_lose_their_handle_without_changing_the_image_pair(self):
        row = {"ref": "A1", "role": "graspable", "box_px": [2, 2, 40, 30], "similar_color_count": 2}
        masked = {"objects": [dict(row, ref=None, letter="A")], "selection": {"source_refs": []}}
        self.assertEqual(bench._neutral_first_view("initial", masked), [row])
        with self.assertRaisesRegex(ValueError, "unavailable"):
            bench._neutral_first_view("image", masked)
        masked["selection"]["source_refs"].append("A1")
        with self.assertRaisesRegex(ValueError, "unavailable"):
            bench._neutral_first_view("described", masked)

    def test_endpoint_refuses_nonlocal_models_before_network_access(self):
        for url in ("http://example.com/v1", "https://127.0.0.1:18746/v1", "http://name@127.0.0.1:18746/v1"):
            with self.assertRaises(ValueError):
                bench._local_endpoint(url, "test")

    def test_scoring_reconstructs_goals_and_rejects_changed_scene_or_trial_order(self):
        path = self.root / "tasks"
        bench._prepare(path, SimpleNamespace(suite="zh", seed=12041, blocks=1, model="fixture"))
        manifest = bench.read(path / "manifest.json")
        bench._verify_design(path, manifest)
        with self.assertRaisesRegex(ValueError, "ordering"):
            bench._verify_design(path, dict(manifest, cases=manifest["cases"][::-1]))
        truth = bench.read(path / "goals.json")
        bench.write(path / "goals.json", dict(truth, scenarios={}))
        with self.assertRaisesRegex(ValueError, "annotations"):
            bench._verify_design(path, manifest)
        bench.write(path / "goals.json", truth)
        scene = next((path / "scenes").glob("*.json"))
        scene.write_bytes(scene.read_bytes() + b" ")
        with self.assertRaisesRegex(ValueError, "Scene"):
            bench._verify_design(path, manifest)
