# Copyright 2026 The RPent Authors.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Real RPent registry/toolkit to a real local mock-executor subprocess."""

import json
import os
import subprocess
from argparse import ArgumentParser
from contextlib import contextmanager
from pathlib import Path

import pytest

from rpent.dashboard.events import NullDashboardEventSink
from rpent.evaluation import RunFinalizationContext
from rpent.robots.base import enumerate_robots, get_robot_spec, get_toolkit


def test_registry_task_execution_memory_and_owned_cleanup(tmp_path):
    assert "g1" in enumerate_robots()
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args([])
    config = spec.parse_config(args)
    spec.prepare_memory(args, config)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    client = kwargs["client"]
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1",
            runtime_kwargs=kwargs,
            dashboard_events=NullDashboardEventSink(),
            config=config,
        )
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "invented"}
        ).is_error
        observed = toolkit.execute_tool("observe_scene", {})
        assert not observed.is_error
        assert observed.data["validation_scope"] == "simulation_only"
        result = toolkit.execute_tool(
            "run_pick_place", {"object_id": "bread", "target_id": "green_box"}
        )
        assert not result.is_error, result.data
        assert result.data["task"]["status"] == "completed"
        assert result.data["task"]["command_count"] == 9
        assert toolkit.solved()
        memory = toolkit.execute_tool(
            "search_experience", {"skill_id": "pick_and_place.left.v1"}
        )
        assert len(memory.data["candidates"]) == 1
        assert not memory.data["candidates"][0]["hardware_execution_ready"]
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "Recorded mock success"}
        ).data["_finish"]
        assert (tmp_path / "states.json").is_file()
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()
    assert client.process.poll() == 0
    assert not client._reader.is_alive()


def test_text_mock_blocks_silent_substitution_even_without_inspection(tmp_path):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args(
        ["--g1-instruction", "Put the scarf in green_box. Do not move other items."]
    )
    config = spec.parse_config(args)
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        before = toolkit.execute_tool("observe_scene", {}).data
        explicit = {"object_id": "bread", "target_id": "green_box"}
        for payload in ({}, explicit):
            result = toolkit.execute_tool("run_pick_place", payload)
            assert result.data["code"] == "ungrounded_role"
        check = toolkit.execute_tool("inspect_pick_place", {})
        assert check.data["unresolved_roles"] == ["object_id"]
        assert (
            toolkit.execute_tool("prepare_pick_place", explicit).data["code"]
            == "ungrounded_role"
        )
        assert not toolkit.trace["executions"] and not toolkit.trace["planning_s"]
        assert not toolkit.solved()
        after = toolkit.execute_tool("observe_scene", {}).data
        assert before["entities"] == after["entities"]
        assert before["robot_revision"] == after["robot_revision"] == 0
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_mock_visual_refs_and_success_do_not_expose_registry_ids(tmp_path, monkeypatch):
    monkeypatch.setattr("rpent.utils.templates.get_output_dir", lambda: tmp_path)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(scene),
            "--g1-mock-vision",
            "ranked",
            "--g1-instruction",
            "Place the nearer piece left of the farther one.",
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    system = spec.prompts.render("system", variables=config.prompt_vars)
    assert "place_object" in system and "move_arm" not in system
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1",
            runtime_kwargs=kwargs,
            dashboard_events=NullDashboardEventSink(),
            config=config,
        )
        assert not toolkit.allow_image_lookup
        assert {tool.name for tool in toolkit.list_tools()} == {
            "look",
            "place_object",
            "finish",
        }
        assert toolkit.execute_tool("observe_scene", {}).is_error
        assert toolkit.execute_tool("list_dir", {}).is_error
        assert toolkit.execute_tool("read_text_file", {"path": "goals.json"}).is_error
        first = toolkit.execute_tool("look", {})
        assert not first.is_error and first.images[0].startswith(b"\x89PNG")
        assert "unit_" not in first.to_text() and "bin_" not in first.to_text()
        first_order = first.data["graspable_comparison"]
        second = toolkit.execute_tool("look", {})
        assert not second.is_error

        def transfer(order):
            return toolkit.execute_tool(
                "place_object",
                {
                    "source_ref": order["nearest_to_camera"],
                    "target_ref": order["farthest_from_camera"],
                    "relation": "left_of",
                },
            )

        assert transfer(first_order).data["code"] == "unknown_reference"
        assert not toolkit.trace["executions"]
        result = transfer(second.data["graspable_comparison"])
        assert not result.is_error and result.data["placement_verified"]
        assert "unit_" not in result.to_text() and "entities" not in result.data
        assert transfer(second.data["graspable_comparison"]).is_error
        (execution,) = toolkit.trace["executions"]
        assert execution["object_id"] == "unit_41"
        assert execution["relation"] == "left_of"
        assert execution["placement"]["unchanged_others"]
        assert execution["placement"]["relative_xyz_m"][0] < 0
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_caption_keeps_distinct_colors_selectable_without_reading_the_goal():
    from robots.g1.toolkit import _selection_caption

    rows = [
        {"role": "graspable", "color_hint": "green", "ref": None, "needs_choice": True},
        {"role": "graspable", "color_hint": "green", "ref": None, "needs_choice": True},
        {"role": "graspable", "color_hint": "red", "ref": "C4"},
        {"role": "container", "color_hint": "orange", "ref": "D4"},
    ]
    selection = {
        "source_refs": ["C4"],
        "inside_refs": ["D4"],
        "landmark_refs": ["C4", "D4"],
    }
    note = _selection_caption(selection, rows)
    assert "Which green piece" in note and "If the requested source" in note
    assert "finish" in note and "D4" not in note and "red piece" not in note
    assert _selection_caption(selection, rows[2:]) is None
    rows[0]["color_hint"] = rows[1]["color_hint"] = "untrusted"
    assert "untrusted" not in _selection_caption(selection, rows)


@pytest.mark.parametrize("role", ["container", "graspable"])
def test_visual_ambiguity_withholds_refs_and_keeps_unrelated_roles(tmp_path, role):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    example = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    scene = json.loads(example.read_text(encoding="utf8"))
    pair = [item for item in scene["entities"] if item["kind"] == role]
    pair[0]["rgb"] = pair[1]["rgb"]
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf8")
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(path),
            "--g1-mock-vision",
            "described",
            "--g1-instruction",
            "Move a piece.",
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        view = toolkit.execute_tool("look", {})
        assert not view.is_error and view.images
        assert view.image_caption == view.data["action_required"]
        assert "Which" in view.image_caption
        objects = view.data["objects"]
        hidden = [row for row in objects if row["role"] == role]
        assert all(row["ref"] is None and row["needs_choice"] for row in hidden)
        assert all(row["ref"] for row in objects if row["role"] != role)
        mark = hidden[0]["letter"]
        for guess in (mark, mark + "1"):
            refs = ("B1", guess) if role == "container" else (guess, "A1")
            refused = toolkit.execute_tool(
                "place_object",
                {"source_ref": refs[0], "target_ref": refs[1], "relation": "inside"},
            )
            assert refused.data["code"] == "ambiguous_selection"
        assert not toolkit.trace["executions"]
        if role == "graspable":
            assert not view.data["selection"]["source_refs"]
            assert view.data["graspable_comparison"]["nearest_to_camera"] is None
        else:
            assert not view.data["selection"]["inside_refs"]
            assert view.data["selection"]["landmark_refs"] == ["B1", "C1"]
            success = toolkit.execute_tool(
                "place_object",
                {"source_ref": "C1", "target_ref": "B1", "relation": "left_of"},
            )
            assert success.data["placement_verified"]
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_visual_mode_rejects_native_and_hidden_images_before_connecting(tmp_path):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    parser.add_argument("--no-images", action="store_true")
    spec.add_cli_args(parser, False)
    args = [
        "--g1-mock-vision",
        "image",
        "--g1-mock-scene",
        "fixture",
        "--g1-instruction",
        "Look",
    ]
    for extra in (
        ["--g1-backend", "g1-control"],
        ["--g1-no-cameras"],
        ["--no-images"],
        ["--g1-rgbd"],
    ):
        with pytest.raises(ValueError, match="mock-vision"):
            spec.validate_args(parser.parse_args(args + extra))
    with pytest.raises(ValueError, match="metric"):
        spec.validate_args(
            parser.parse_args(args + ["--g1-mock-source-order", "leftmost"])
        )
    for count in ("0", "5"):
        with pytest.raises(ValueError, match="transfers"):
            spec.validate_args(parser.parse_args(args + ["--g1-mock-transfers", count]))
    with pytest.raises(ValueError, match="initial-view"):
        spec.validate_args(parser.parse_args(["--g1-mock-initial-view"]))
    initial = parser.parse_args(args + ["--g1-mock-initial-view"])
    spec.validate_args(initial)
    initial.interactive = True
    with pytest.raises(ValueError, match="initial-view"):
        spec.validate_args(initial)
    initial.interactive = False
    initial.planner = "codex"
    with pytest.raises(ValueError, match="initial-view"):
        spec.validate_args(initial)


@pytest.mark.parametrize("overrun", [False, True])
def test_model_declared_plan_binds_one_step_at_a_time_without_adding_a_tool(
    tmp_path, monkeypatch, overrun
):
    monkeypatch.setattr("rpent.utils.templates.get_output_dir", lambda: tmp_path)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    with pytest.raises(ValueError, match="mock-transfers"):
        spec.validate_args(parser.parse_args(["--g1-mock-transfers", "auto"]))
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    options = [
        "--g1-mock-scene",
        str(scene),
        "--g1-mock-vision",
        "described",
        "--g1-instruction",
        "先把红色物块放进绿色盒子，然后把黄色物块放在蓝色盒子左侧。",
    ]
    args = parser.parse_args([*options, "--g1-mock-transfers", "auto"])
    spec.validate_args(args)
    config = spec.parse_config(args)
    given = spec.parse_config(parser.parse_args([*options, "--g1-mock-transfers", "2"]))
    assert config.task_desc["scenario_key"] != given.task_desc["scenario_key"]
    prompt = spec.prompts.render("system", variables=config.prompt_vars)
    assert "relations" in prompt and "2 transfers" not in prompt
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        specs = {entry.name: entry.input_schema for entry in toolkit.list_tools()}
        assert set(specs) == {"look", "place_object", "finish"}
        assert set(specs["place_object"]["required"]) == {
            "source_ref",
            "target_ref",
            "relations",
        }
        plan = ["inside", "left_of"]

        def place(source, target, sequence):
            return toolkit.execute_tool(
                "place_object",
                {
                    "source_ref": source,
                    "target_ref": target,
                    "relations": sequence,
                },
            )

        def look():
            return {
                row["color_hint"]: row["ref"]
                for row in toolkit.execute_tool("look", {}).data["objects"]
            }

        first = look()
        for bad in ([], ["left_of"] * 5, ["guess"], "inside"):
            assert place(first["red"], first["green"], bad).is_error
        assert (
            place("absent", first["blue"], ["inside"]).data["code"]
            == "unknown_reference"
        )
        assert (
            not toolkit.trace["executions"]
            and "declared_relations" not in toolkit.trace
        )
        result = place(first["red"], first["green"], plan)
        assert (
            result.data["completed_transfers"]
            == result.data["remaining_transfers"]
            == 1
        )
        assert not toolkit.solved()
        assert (
            place(first["yellow"], first["blue"], plan).data["code"]
            == "unknown_reference"
        )
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "premature"}
        ).is_error
        second = look()
        changed = place(second["yellow"], second["blue"], ["left_of"])
        assert changed.data["code"] == "changed_plan"
        assert changed.data["declared_relations"] == plan
        assert len(toolkit.trace["executions"]) == 1
        assert (
            place(second["yellow"], second["blue"], plan).data["remaining_transfers"]
            == 0
        )
        assert [record["relation"] for record in toolkit.trace["executions"]] == plan
        assert toolkit.solved()
        if overrun:
            assert (
                place(second["yellow"], second["blue"], plan).data["code"]
                == "transfer_limit"
            )
            assert not toolkit.solved()
            assert (
                toolkit.execute_tool(
                    "finish", {"status": "success", "summary": "done"}
                ).data["code"]
                == "unresolved_placement"
            )
        else:
            assert toolkit.execute_tool(
                "finish", {"status": "success", "summary": "done"}
            ).data["_finish"]
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()
    assert json.loads((tmp_path / "g1_trace.json").read_text())[
        "declared_relations"
    ] == ["inside", "left_of"]


@pytest.mark.parametrize(("stop_after", "refresh"), [(2, False), (2, True), (4, False)])
def test_stepwise_uses_current_relation_and_never_counts_a_rejection(
    tmp_path, stop_after, refresh, monkeypatch
):
    monkeypatch.setattr("rpent.utils.templates.get_output_dir", lambda: tmp_path)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    with pytest.raises(ValueError, match="mock-transfers"):
        spec.validate_args(parser.parse_args(["--g1-mock-transfers", "stepwise"]))
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(scene),
            "--g1-mock-vision",
            "described",
            "--g1-mock-transfers",
            "stepwise",
            "--g1-instruction",
            "Move one piece at a time.",
            *(["--g1-mock-refresh"] if refresh else []),
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        specs = {entry.name: entry.input_schema for entry in toolkit.list_tools()}
        assert set(specs) == {"look", "place_object", "finish"}
        assert set(specs["place_object"]["required"]) == {
            "source_ref",
            "target_ref",
            "relation",
        }
        done = {"status": "success", "summary": "done"}
        assert toolkit.execute_tool("finish", done).is_error
        commands = [
            ("red", "green", "inside"),
            ("yellow", "blue", "inside"),
            ("red", "green", "right_of"),
            ("red", "green", "inside"),
        ]
        view = toolkit.execute_tool("look", {}).data
        for index, (source, target, relation) in enumerate(commands[:stop_after], 1):
            assert "remaining_transfers" not in view
            refs = {row["color_hint"]: row["ref"] for row in view["objects"]}
            request = {
                "source_ref": refs[source],
                "target_ref": refs[target],
                "relation": relation,
            }
            placed = toolkit.execute_tool("place_object", request)
            assert not placed.is_error, placed.data
            assert placed.data["completed_transfers"] == index
            assert "remaining_transfers" not in placed.data
            assert bool(placed.images) == refresh
            if refresh:
                assert "If complete, finish" in placed.data["next_step"]
            assert not toolkit.solved()
            if index == 1:
                assert (
                    toolkit.execute_tool("place_object", request).data["code"]
                    == "unknown_reference"
                )
                assert (
                    toolkit.execute_tool("finish", done).data["code"]
                    == "unresolved_placement"
                )
            if index < stop_after:
                view = placed.data if refresh else toolkit.execute_tool("look", {}).data
        assert len(toolkit.trace["executions"]) == stop_after
        if stop_after == 4:
            assert (
                toolkit.execute_tool("place_object", request).data["code"]
                == "transfer_limit"
            )
            assert toolkit.execute_tool("finish", done).is_error
            assert not toolkit.solved()
            assert len(toolkit.trace["executions"]) == 4
        else:
            assert toolkit.execute_tool("finish", done).data[
                "object_task_success_verified"
            ]
            assert (
                toolkit.solved() and toolkit.trace["concluded_transfers"] == stop_after
            )
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_composed_motion_mixes_measured_alignment_and_placement(tmp_path, monkeypatch):
    monkeypatch.setattr("rpent.utils.templates.get_output_dir", lambda: tmp_path)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_motion.json"
    options = [
        "--g1-mock-scene",
        str(scene),
        "--g1-mock-transfers",
        "compose",
        "--g1-mock-refresh",
        "--g1-instruction",
        "Slide one piece and store the other.",
    ]
    with pytest.raises(ValueError, match="described"):
        spec.validate_args(parser.parse_args([*options, "--g1-mock-vision", "ranked"]))
    args = parser.parse_args([*options, "--g1-mock-vision", "described"])
    spec.validate_args(args)
    config = spec.parse_config(args)
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        assert {tool.name for tool in toolkit.list_tools()} == {
            "look",
            "act",
            "place_object",
            "finish",
        }

        def refs(view):
            assert "part_32" not in json.dumps(view)
            return {row["color_hint"]: row["ref"] for row in view["objects"]}

        view = toolkit.execute_tool("look", {}).data
        assert all(len(row["surface_base_mm"]) == 3 for row in view["objects"])
        marks = refs(view)
        right = {"direction": "right", "distance_mm": 60}
        for step in (
            dict(right, distance_mm=True),
            dict(right, distance_mm=-1),
            dict(right, align="x"),
        ):
            assert toolkit.execute_tool(
                "act", {"source_ref": marks["orange"], "path": [step]}
            ).is_error
        overrun = {
            "source_ref": marks["orange"],
            "path": [dict(right, distance_mm=140)],
        }
        assert toolkit.execute_tool("act", overrun).data["code"] == "constrained_motion"
        assert not toolkit.trace["executions"]
        request = {"source_ref": marks["orange"], "path": [right]}
        moved = toolkit.execute_tool("act", request)
        assert not moved.is_error, moved.data
        assert moved.data["motion_verified"] and moved.data["measured_moves_mm"] == [
            [60, 0, 0]
        ]
        assert not toolkit.solved()
        assert toolkit.execute_tool("act", request).data["code"] == "unknown_reference"
        done = {"status": "success", "summary": "done"}
        assert (
            toolkit.execute_tool("finish", done).data["code"] == "unresolved_placement"
        )
        marks = refs(moved.data)
        aligned = toolkit.execute_tool(
            "act",
            {
                "source_ref": marks["purple"],
                "path": [{"align": "x", "target_ref": marks["blue"]}],
            },
        )
        assert not aligned.is_error, aligned.data
        assert aligned.data["measured_moves_mm"][0][0] == pytest.approx(40, abs=2)
        motion = toolkit.trace["executions"][-1]["motion"]
        assert motion["alignments"] == [
            {"step": 1, "axis": "x", "landmark_id": "bin_18"}
        ]
        assert motion["alignment_checks"][0][0]["verified"]
        assert motion["final"]["alignments"][0]["error_m"] <= 0.002
        assert "bin_18" not in json.dumps(aligned.data)
        marks = refs(aligned.data)
        placed = toolkit.execute_tool(
            "place_object",
            {
                "source_ref": marks["purple"],
                "target_ref": marks["blue"],
                "relation": "inside",
            },
        )
        assert placed.data["placement_verified"]
        assert [row["kind"] for row in toolkit.trace["executions"]] == [
            "motion",
            "motion",
            "pick_place",
        ]
        assert toolkit.execute_tool("finish", done).data["object_task_success_verified"]
        assert toolkit.trace["concluded_transfers"] == 3
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


@contextmanager
def _composed_toolkit(
    tmp_path, monkeypatch, task, fixture="visual_tabletop.json", *, refresh=False
):
    monkeypatch.setattr("rpent.utils.templates.get_output_dir", lambda: tmp_path)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    scene = Path(__file__).resolve().parents[6] / "docs/examples" / fixture
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(scene),
            "--g1-mock-transfers",
            "compose",
            "--g1-instruction",
            task,
            "--g1-mock-vision",
            "described",
            *(["--g1-mock-refresh"] if refresh else []),
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    events = NullDashboardEventSink()
    daemons, kwargs = spec.init_runtime(args, tmp_path, events, None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1", runtime_kwargs=kwargs, dashboard_events=events, config=config
        )
        yield toolkit
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


@pytest.mark.parametrize("new_x,blocked", [(0.41, False), (0.28, True)])
def test_composed_scene_change_needs_a_new_model_choice(
    tmp_path, monkeypatch, new_x, blocked
):
    source = Path(__file__).resolve().parents[6] / "docs/examples/visual_motion.json"
    scene = json.loads(source.read_text(encoding="utf8"))
    scene.update(
        schema_version="g1-mock-scenario-v1",
        changes=[{"after_releases": 0, "positions_m": {"bin_18": [new_x, 0.44, 0.16]}}],
    )
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf8")
    task = "Match the purple piece to the blue container's x coordinate in a straight line."
    with _composed_toolkit(tmp_path, monkeypatch, task, path, refresh=True) as toolkit:

        def marks(view):
            return {row["color_hint"]: row["ref"] for row in view.data["objects"]}

        def propose(refs):
            return toolkit.execute_tool(
                "act",
                {
                    "source_ref": refs["purple"],
                    "path": [{"align": "x", "target_ref": refs["blue"]}],
                },
            )

        first = marks(toolkit.execute_tool("look", {}))
        result = propose(first)
        assert result.is_error and result.data["code"] == "stale_scene"
        assert result.data["last_action_executed"] is False
        assert result.images and result.image_caption
        assert not toolkit.trace["executions"]
        latest = marks(result)
        assert set(latest.values()).isdisjoint(first.values())
        assert toolkit.trace["tools"][-1]["image_sha256"]
        assert toolkit.trace["tools"][-1]["image_caption"] == result.image_caption
        for private in ("part_32", "bin_18", "positions_m", "after_releases"):
            assert private not in json.dumps(result.data) + result.image_caption
        assert propose(first).data["code"] == "unknown_reference"
        if blocked:
            assert result.data["path_warning"] == {
                "axis": "x",
                "segment": 1,
                "obstacle_ref": latest["orange"],
            }
            assert propose(latest).data["code"] == "blocked_path"
            assert not toolkit.trace["executions"]
            assert toolkit.execute_tool(
                "finish", {"status": "success", "summary": "done"}
            ).is_error
        else:
            assert "path_warning" not in result.data
            assert result.data["unexecuted_path"] == [{"align": "x"}]
            corrected = propose(latest)
            assert corrected.data["motion_verified"]
            assert abs(corrected.data["measured_moves_mm"][0][0] + 150) <= 2
            assert len(toolkit.trace["executions"]) == 1


def test_composed_height_order_is_fresh_and_uses_only_public_refs(
    tmp_path, monkeypatch
):
    with _composed_toolkit(tmp_path, monkeypatch, "Compare top surfaces.") as toolkit:
        query = toolkit._query
        calls = []

        def delayed_frame(*args, **kwargs):
            view = query(*args, **kwargs)
            calls.append(view.data["frame_id"])
            if len(calls) != 2:
                view.data["stale"] = True
            return view

        monkeypatch.setattr(toolkit, "_query", delayed_frame)
        view = toolkit.execute_tool("look", {})
        assert len(calls) == 2 and toolkit.observation_reference["frame_id"] == calls[1]
        refs = {row["color_hint"]: row["ref"] for row in view.data["objects"]}
        order = view.data["graspable_vertical_order"]
        assert order["highest_surface"] == refs["yellow"]
        assert order["lowest_surface"] == refs["red"]
        assert "unit_41" not in json.dumps(view.data)
        assert (
            refs["yellow"] in view.image_caption and refs["red"] in view.image_caption
        )
        assert toolkit.execute_tool("look", {}).data["code"] == "stale_frame"
        assert len(calls) == 4 and not toolkit._visual_refs
        captures = toolkit.trace["visual_captures"]
        assert [c["retry"] for c in captures] == [False, True, False, True]
        assert [c["stale"] for c in captures] == [True, False, True, True]
        assert not toolkit.trace["executions"]


@pytest.mark.parametrize(
    "task",
    [
        "Select the highest piece and place it in the blue container.",
        "把黄色物体放进蓝色盒子。",
    ],
)
def test_direct_placement_rejects_unrequested_approach_motion(tmp_path, monkeypatch, task):
    with _composed_toolkit(tmp_path, monkeypatch, task) as toolkit:
        result = toolkit.execute_tool("look", {})
        refs = {row["color_hint"]: row["ref"] for row in result.data["objects"]}
        extra = toolkit.execute_tool(
            "act",
            {
                "source_ref": refs["yellow"],
                "path": [{"direction": "left", "distance_mm": 20}],
            },
        )
        assert extra.data["code"] == "unrequested_motion"
        assert not toolkit.trace["executions"] and not toolkit.trace["planning_s"]
        transfer = toolkit.execute_tool(
            "place_object",
            {"source_ref": refs["yellow"], "target_ref": refs["blue"], "relation": "inside"},
        )
        assert transfer.data["placement_verified"]


def test_same_color_is_not_permission_to_act_on_a_different_role(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[6] / "docs/examples/visual_motion.json"
    scene = json.loads(source.read_text(encoding="utf8"))
    box = scene["entities"][-1]
    scene["entities"].append(
        dict(
            scene["entities"][1],
            entity_id="distractor",
            rgb=box["rgb"],
            position_m=[0.44, 0.31, 0.13],
        )
    )
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf8")
    task = "Slide the purple piece to match the blue container's x coordinate."
    with _composed_toolkit(tmp_path, monkeypatch, task, path) as toolkit:
        rows = toolkit.execute_tool("look", {}).data["objects"]
        ref = {(obj["color_hint"], obj["role"]): obj["ref"] for obj in rows}

        def propose(role):
            return toolkit.execute_tool(
                "act",
                {
                    "source_ref": ref["purple", "graspable"],
                    "path": [{"align": "x", "target_ref": ref["blue", role]}],
                },
            )

        blocked = propose("graspable")
        assert blocked.data["code"] == "role_mismatch"
        assert not toolkit.trace["executions"] and not toolkit.trace["planning_s"]
        assert propose("container").data["motion_verified"]


def test_unresolved_top_order_cannot_be_bypassed_by_a_valid_ref(tmp_path, monkeypatch):
    source = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    scene = json.loads(source.read_text(encoding="utf8"))
    scene.update(
        schema_version="g1-mock-scenario-v1",
        changes=[{"after_releases": 0, "positions_m": {"unit_75": [0.3, 0.15, 0.173]}}],
    )
    path = tmp_path / "scene.json"
    path.write_text(json.dumps(scene), encoding="utf8")
    task = "Move the highest piece 20 mm right. If not unique, stop."
    with _composed_toolkit(tmp_path, monkeypatch, task, path, refresh=True) as toolkit:
        initial = toolkit.execute_tool("look", {}).data["graspable_vertical_order"]
        move = {
            "source_ref": initial["highest_surface"],
            "path": [{"direction": "right", "distance_mm": 20}],
        }
        stale = toolkit.execute_tool("act", move)
        assert stale.data["code"] == "stale_scene"
        assert stale.data["graspable_vertical_order"]["highest_surface"] is None
        assert "highest" in stale.image_caption and "stuck" in stale.image_caption
        marks = {obj["color_hint"]: obj["ref"] for obj in stale.data["objects"]}
        for color in ("yellow", "red"):
            result = toolkit.execute_tool("act", dict(move, source_ref=marks[color]))
            assert result.data["code"] == "ambiguous_selection"
        assert not toolkit.trace["executions"]
        assert len(toolkit.trace["planning_s"]) == 1


def test_composed_missing_appearance_blocks_even_valid_current_references(
    tmp_path, monkeypatch
):
    task = "Move the brown piece right and put it in the blue box."
    with _composed_toolkit(tmp_path, monkeypatch, task) as toolkit:
        for _ in range(2):
            view = toolkit.execute_tool("look", {}).data
            refs = {row["color_hint"]: row["ref"] for row in view["objects"]}
            assert view["constraint_conflict"]["color"] == "brown"
            assert "graspable_vertical_order" not in view
            assert all("surface_base_mm" in row for row in view["objects"])
            view["constraint_conflict"].clear()
            for tool, params in (
                ("act", {"path": [{"direction": "right", "distance_mm": 18}]}),
                ("place_object", {"target_ref": refs["blue"], "relation": "inside"}),
            ):
                result = toolkit.execute_tool(
                    tool, dict(params, source_ref=refs["red"])
                )
                assert result.data["code"] == "unmatched_appearance"
            assert not toolkit.trace["executions"] and not toolkit.trace["planning_s"]


@pytest.mark.parametrize(
    "task",
    [
        "Slide the purple piece in a straight line to match the blue box's x.",
        "把紫色物体沿水平方向移动到与蓝色盒子中心的 x 坐标相同的位置，再松手。",
    ],
)
def test_straight_alignment_rejects_placement_detour_and_guessed_distance(
    tmp_path, monkeypatch, task
):
    with _composed_toolkit(
        tmp_path, monkeypatch, task, "visual_motion.json"
    ) as toolkit:
        view = toolkit.execute_tool("look", {}).data
        marks = {row["color_hint"]: row["ref"] for row in view["objects"]}
        source = {"source_ref": marks["purple"]}
        target = {"target_ref": marks["blue"]}
        align = dict(target, align="x")
        distance = {"direction": "right", "distance_mm": 40}
        result = toolkit.execute_tool(
            "place_object", dict(source, **target, relation="inside")
        )
        assert result.data["code"] == "alignment_required"
        for path in (
            [distance],
            [dict(align, align="y")],
            [distance, align],
            [distance, dict(distance, direction="left")],
        ):
            result = toolkit.execute_tool("act", dict(source, path=path))
            assert result.data["code"] == "alignment_required"
        assert not toolkit.trace["planning_s"] and not toolkit.trace["executions"]
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "done"}
        ).is_error
        result = toolkit.execute_tool("act", dict(source, path=[align]))
        assert result.data["motion_verified"]
        assert len(toolkit.trace["executions"]) == 1


def test_composed_one_grasp_requires_all_kinds_before_dispatch(tmp_path, monkeypatch):
    task = "In a single grasp, align the purple part to the blue box in x and slide 15 mm toward the image top."
    with _composed_toolkit(
        tmp_path, monkeypatch, task, "visual_motion.json"
    ) as toolkit:
        view = toolkit.execute_tool("look", {}).data
        marks = {row["color_hint"]: row["ref"] for row in view["objects"]}
        view["one_grasp"].clear()
        source = {"source_ref": marks["purple"]}
        align = {"align": "x", "target_ref": marks["blue"]}
        up = {"direction": "image_up", "distance_mm": 15}
        for partial in ([align], [up]):
            result = toolkit.execute_tool("act", dict(source, path=partial))
            assert result.data["code"] == "incomplete_path"
            result.data["one_grasp"].clear()
        bypass = toolkit.execute_tool(
            "place_object", dict(source, target_ref=marks["blue"], relation="inside")
        )
        assert bypass.data["code"] == "incomplete_path"
        assert not toolkit.trace["executions"] and not toolkit.trace["planning_s"]
        result = toolkit.execute_tool("act", dict(source, path=[align, up]))
        assert result.data["motion_verified"] and result.data["measured_moves_mm"][
            1
        ] == [0, 15, 0]
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "done"}
        ).data["object_task_success_verified"]
        assert toolkit.execute_tool("act", dict(source, path=[align, up])).is_error
        assert len(toolkit.trace["executions"]) == 1


@pytest.mark.parametrize("refresh", [False, True])
def test_visual_two_step_reobserves_and_requires_all_transfers(tmp_path, refresh):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(scene),
            "--g1-mock-vision",
            "ranked",
            "--g1-mock-transfers",
            "2",
            *(["--g1-mock-refresh"] if refresh else []),
            "--g1-instruction",
            "Put the red object in green, then the yellow object in blue.",
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1",
            runtime_kwargs=kwargs,
            dashboard_events=NullDashboardEventSink(),
            config=config,
        )

        def move(rows, source, target):
            return toolkit.execute_tool(
                "place_object",
                {
                    "source_ref": rows[source]["ref"],
                    "target_ref": rows[target]["ref"],
                    "relation": "inside",
                },
            )

        first = toolkit.execute_tool("look", {}).data["objects"]
        placed = move(first, 1, 0)
        assert not placed.is_error and placed.data["placement_verified"]
        assert placed.data["remaining_transfers"] == 1
        assert not toolkit.solved()
        premature = toolkit.execute_tool(
            "finish", {"status": "success", "summary": "partial"}
        )
        assert premature.is_error and premature.data["code"] == "unfinished_sequence"
        assert (
            premature.data["completed_transfers"]
            == premature.data["remaining_transfers"]
            == 1
        )
        invalid = move(first, 2, 3)
        assert invalid.data["code"] == "unknown_reference"
        assert len(toolkit.trace["executions"]) == 1
        if refresh:
            assert placed.images[0].startswith(b"\x89PNG")
            second = placed.data["objects"]
            assert "place_object" in placed.data["next_step"]
        else:
            assert not placed.images and "objects" not in placed.data
            assert "look" in placed.data["next_step"]
            assert invalid.data["remaining_transfers"] == 1
            assert "look" in invalid.data["error"]
            again = toolkit.execute_tool("look", {})
            assert not again.is_error, again.data
            assert (
                again.data["completed_transfers"]
                == again.data["remaining_transfers"]
                == 1
            )
            second = again.data["objects"]
        placed = move(second, 2, 3)
        assert not placed.is_error, placed.data
        assert len(toolkit.trace["refreshes"]) == int(refresh)
        assert not placed.images and "objects" not in placed.data
        assert placed.data["remaining_transfers"] == 0
        assert toolkit.solved()
        assert toolkit.execute_tool(
            "finish", {"status": "success", "summary": "both"}
        ).data["_finish"]
        assert [row["object_id"] for row in toolkit.trace["executions"]] == [
            "unit_75",
            "unit_41",
        ]
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


@pytest.mark.parametrize("fault", ["swap_once", "grasp_miss", "target_miss"])
def test_visual_refresh_recovers_before_motion_and_stops_after_dispatch(
    tmp_path, fault
):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    scene = Path(__file__).resolve().parents[6] / "docs/examples/visual_tabletop.json"
    args = parser.parse_args(
        [
            "--g1-mock-scene",
            str(scene),
            "--g1-mock-vision",
            "ranked",
            "--g1-mock-refresh",
            "--g1-mock-fault",
            fault,
            "--g1-instruction",
            "Place the nearest piece in the blue container.",
        ]
    )
    spec.validate_args(args)
    config = spec.parse_config(args)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = None
    try:
        toolkit = get_toolkit(
            "g1",
            runtime_kwargs=kwargs,
            dashboard_events=NullDashboardEventSink(),
            config=config,
        )

        def transfer(view):
            return toolkit.execute_tool(
                "place_object",
                {
                    "source_ref": view["graspable_comparison"]["nearest_to_camera"],
                    "target_ref": view["objects"][3]["ref"],
                    "relation": "inside",
                },
            )

        first = toolkit.execute_tool("look", {}).data
        result = transfer(first)
        assert result.is_error and not toolkit.solved()
        if fault == "swap_once":
            assert result.data["code"] == "stale_scene"
            assert not toolkit.trace["executions"]
            assert len(result.images) == 1
            assert transfer(first).data["code"] == "unknown_reference"
            assert transfer(result.data).data["placement_verified"]
            assert toolkit.solved()
        else:
            assert not result.images and not result.data["placement_verified"]
            assert transfer(first).data["code"] == "incomplete_transfer"
            assert not toolkit.solved()
        (execution,) = toolkit.trace["executions"]
        assert execution["object_id"] == "unit_41"
        assert execution["task_verified"] == (fault == "swap_once")
    finally:
        if toolkit:
            toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_spec_rejects_unknown_components_without_connecting(tmp_path):
    spec = get_robot_spec("g1")
    with pytest.raises(ValueError):
        spec.init_runtime(None, tmp_path, NullDashboardEventSink(), {"vla"})


def test_role_binding_never_guesses_or_accepts_implicit_native_ids(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[6] / "src"))
    calls = []
    scene = {
        "validation_scope": "simulation_only",
        "observation_id": "fresh",
        "entities": [
            {"entity_id": "part_A", "kind": "graspable"},
            {"entity_id": "tray", "kind": "container"},
            {"entity_id": "part_B", "kind": "graspable"},
        ],
    }

    def dispatch(name, arguments=None):
        calls.append(name)
        if name == "observe_scene":
            return scene
        assert name == "prepare_skill"
        return {"request": arguments}

    client = SimpleNamespace(
        call=dispatch, close=lambda: None, ready={"validation_scope": "simulation_only"}
    )
    toolkit = get_toolkit(
        "g1",
        runtime_kwargs={"client": client},
        dashboard_events=NullDashboardEventSink(),
        config=SimpleNamespace(output_dir=tmp_path, prompt_vars={}, task_desc={}),
    )
    try:
        result = toolkit.execute_tool("run_pick_place", {})
        assert result.is_error and result.data["code"] == "ambiguous_intent"
        assert set(calls) == {"observe_scene"}
        selected = toolkit.execute_tool("prepare_pick_place", {"object_id": "part_B"})
        assert selected.data["request"]["object_id"] == "part_B"
        assert selected.data["request"]["target_id"] == "tray"
        assert selected.data["request"]["observation_id"] == "fresh"
        calls.clear()
        client.ready = {"validation_scope": "hardware_control", "can_command": True}
        assert (
            toolkit.execute_tool("prepare_pick_place", {}).data["code"]
            == "missing_roles"
        )
        assert not calls
        mismatched = toolkit.execute_tool(
            "prepare_pick_place", {"object_id": "part_B", "target_id": "tray"}
        )
        assert mismatched.data["code"] == "scope_mismatch"
        assert calls == ["observe_scene"]
        assert not toolkit.trace["executions"]
    finally:
        toolkit.close()


def _native_toolkit(tmp_path, monkeypatch, mode):
    """Run the actual native CLI branch with simulated IO in its child process."""
    project = Path(__file__).resolve().parents[6]
    popen = subprocess.Popen

    def launch(command, **kwargs):
        command = list(command)
        index = command.index("-m")
        assert command[index + 1] == "gpt_g1"
        command[index : index + 2] = [
            "-c",
            "from test_g1_direct_control import serve_fake_native; serve_fake_native()",
        ]
        kwargs["env"]["PYTHONPATH"] += os.pathsep + str(project / "tests")
        return popen(command, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", launch)
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    args = parser.parse_args(["--g1-backend", mode, "--g1-no-cameras"])
    config = spec.parse_config(args)
    daemons, kwargs = spec.init_runtime(args, tmp_path, NullDashboardEventSink(), None)
    toolkit = get_toolkit(
        "g1",
        runtime_kwargs=kwargs,
        dashboard_events=NullDashboardEventSink(),
        config=config,
    )
    return toolkit, kwargs["client"], daemons


def test_direct_native_tools_without_geometry_through_subprocess(tmp_path, monkeypatch):
    toolkit, client, daemons = _native_toolkit(tmp_path, monkeypatch, "g1-control")
    try:
        assert client.ready["can_command"] is True
        assert client.ready["validation_scope"] == "hardware_control"
        assert toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "No action",
                "assessment": "agent_observation",
            },
        ).is_error
        pose = toolkit.execute_tool("get_arm_pose", {"side": "left"})
        assert not pose.is_error, pose.data
        assert pose.data["controlled_link"] == "arm_left_link7"
        inspected = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Read the current wrist pose without motion",
                "assessment": "agent_observation",
            },
        )
        assert not inspected.is_error
        assert inspected.data["object_task_success_verified"] is False
        assert toolkit.last_task is None
        target = pose.data["joint_positions_rad"]
        target[0] += 0.005
        for name, arguments in (
            ("move_arm_joints", {"side": "left", "joint_positions_rad": target}),
            ("move_arm", {"side": "left", "delta_xyz_m": [0, 0, 0.005]}),
            ("set_gripper", {"side": "right", "target_normalized": 0.5}),
            ("stop_motion", {"side": "left"}),
            ("resume_motion", {"side": "left"}),
        ):
            result = toolkit.execute_tool(name, arguments)
            assert not result.is_error, result.data
            assert result.data["task"]["status"] == "completed"
            assert result.data["task"]["object_task_success"] is None
            assert result.data["feedback_events"]
        assert not toolkit.solved()
        assessed = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Observed completion of direct actions",
                "assessment": "agent_observation",
            },
        )
        assert not assessed.is_error
        assert assessed.data["_finish"] is True
        assert assessed.data["object_task_success_verified"] is False
        assert not toolkit.solved()
        assert toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Independent success",
                "assessment": "executor",
            },
        ).is_error
        memory = toolkit.execute_tool(
            "search_experience", {"skill_id": "g1.sequence.left.v1"}
        )
        assert not memory.is_error, memory.data
        assert memory.data["candidates"]
        assert all(
            c["validation_scope"] == "hardware_control"
            for c in memory.data["candidates"]
        )
        assert (tmp_path / "states.json").exists()
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()
    assert client.process.poll() == 0
    assert not client._reader.is_alive()


def test_native_readonly_rejects_direct_actions_and_invalid_arguments(
    tmp_path, monkeypatch
):
    toolkit, client, daemons = _native_toolkit(tmp_path, monkeypatch, "g1-readonly")
    try:
        assert client.ready["can_command"] is False
        for name, arguments in (
            ("move_arm_joints", {"side": "left", "joint_positions_rad": [0] * 7}),
            ("move_arm", {"side": "left", "delta_xyz_m": [0, 0, 0.005]}),
            ("set_gripper", {"side": "left", "target_normalized": 0.5}),
            ("resume_motion", {"side": "left"}),
            ("stop_motion", {"side": "right"}),
        ):
            assert toolkit.execute_tool(name, arguments).is_error
        assert toolkit.execute_tool(
            "set_gripper", {"side": "invalid", "target_normalized": 0.5}
        ).is_error
        status = toolkit.execute_tool("geometry_status", {})
        assert not status.is_error
        assert status.data["transport"]["can_command"] is False
        toolkit.execute_tool("observe_scene", {})
        inspected = toolkit.execute_tool(
            "finish",
            {
                "status": "success",
                "summary": "Read the current robot state",
                "assessment": "agent_observation",
            },
        )
        assert not inspected.is_error
        assert inspected.data["observation_reference"]["observation_id"]
    finally:
        toolkit.close()
        for daemon in daemons:
            daemon.stop()


def test_prompt_exposes_direct_control_and_separate_result_assessment():
    system = get_robot_spec("g1").prompts.render("system", variables={})
    for name in (
        "move_arm_joints",
        "get_arm_pose",
        "move_arm",
        "set_gripper",
        "resume_motion",
        "stop_motion",
        "agent_observation",
        "g1-control",
    ):
        assert name in system


def test_rgbd_options_and_native_instruction(tmp_path):
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    with pytest.raises(ValueError, match="requires"):
        spec.validate_args(parser.parse_args(["--g1-rgbd"]))
    with pytest.raises(ValueError, match="image-budget"):
        spec.validate_args(parser.parse_args(["--g1-image-budget", "0"]))
    invalid = parser.parse_args(["--g1-image-budget", "3"])
    invalid.planner = "codex"
    with pytest.raises(ValueError, match="image-budget"):
        spec.validate_args(invalid)
    native = ["--g1-backend", "g1-readonly", "--g1-rgbd"]
    with pytest.raises(ValueError, match="requires"):
        spec.validate_args(parser.parse_args(native + ["--g1-no-cameras"]))
    config = spec.parse_config(parser.parse_args(native))
    assert "bread" not in config.prompt_vars["instruction"]
    assert "find_object" in spec.prompts.render("system", variables=config.prompt_vars)
    assert "find_object" not in spec.prompts.render("system", variables={})
    with pytest.raises(ValueError, match="g1-sam3-port"):
        spec.validate_args(parser.parse_args(["--g1-sam3-port", "8114"]))
    configured = spec.parse_config(
        parser.parse_args(native + ["--g1-sam3-port", "8114"])
    )
    assert "segment_object" in spec.prompts.render(
        "system", variables=configured.prompt_vars
    )
    with pytest.raises(ValueError, match="mock-scene"):
        spec.validate_args(parser.parse_args(native + ["--g1-mock-scene", "test.json"]))


def test_rgbd_toolkit_and_run_metrics(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr("rpent.tools.toolkit.substitute", lambda value: value)
    image = tmp_path / "view.png"
    image.write_bytes(b"image")
    calls = []

    def call(name, args):
        calls.append((name, args))
        if name in {"get_rgbd_view", "refine_object"}:
            return {"frame_id": "frame", "camera": "head", "view_artifact": str(image)}
        if name == "measure_rgbd":
            return {
                "stale": False,
                "regions": [{"ok": False}],
                "support_plane": {
                    "available": False,
                    "reason": "need_all_surfaces",
                    "for_motion": False,
                },
                "base_link_preview": {
                    "available": False,
                    "reason": "need_all_surfaces",
                    "for_motion": False,
                },
            }
        assert name == "find_object"
        return {"stale": True, "matches": [{"status": "ambiguous"}]}

    client = SimpleNamespace(
        ready={"validation_scope": "hardware_observation_only"},
        call=call,
        close=lambda: None,
    )
    spec = get_robot_spec("g1")
    parser = ArgumentParser()
    parser.add_argument("--output-dir", default=str(tmp_path))
    spec.add_cli_args(parser, False)
    config = spec.parse_config(
        parser.parse_args(["--g1-backend", "g1-readonly", "--g1-rgbd"])
    )
    toolkit = get_toolkit(
        "g1",
        runtime_kwargs={"client": client, "rgbd": True},
        dashboard_events=NullDashboardEventSink(),
        config=config,
    )
    try:
        names = {tool.name for tool in toolkit.list_tools() if tool.readonly}
        assert "segment_object" not in names
        assert "measure_masks" not in names
        assert {
            "get_rgbd_view",
            "measure_rgbd",
            "find_object",
            "refine_object",
        } <= names
        view = toolkit.execute_tool("get_rgbd_view", {"camera": "head"})
        assert view.images == [b"image"]
        query = {
            "frame_id": "frame",
            "queries": [{"label": "item", "point_px": [8, 12]}],
        }
        assert not toolkit.execute_tool("find_object", query).is_error
        assert calls[-1] == ("find_object", query)
        assert toolkit.execute_tool("find_object", {**query, "queries": []}).is_error
        assert toolkit.execute_tool(
            "find_object",
            {
                "frame_id": "frame",
                "queries": [{"label": "item", "point_px": [True, 12]}],
            },
        ).is_error
        regions = {
            "frame_id": "frame",
            "regions": [
                {"label": "item", "box_px": [2, 3, 8, 9]},
                {"label": "other", "box_px": [11, 3, 17, 9]},
            ],
            "compare": True,
            "support_box_px": [0, 0, 30, 30],
        }
        assert not toolkit.execute_tool("measure_rgbd", regions).is_error
        assert calls[-1] == ("measure_rgbd", regions)
        refresh = {
            "frame_id": "frame",
            "candidate_ids": ["old", "other"],
            "compare": True,
        }
        assert toolkit.execute_tool("refine_object", refresh).images == [b"image"]
        assert calls[-1] == ("refine_object", refresh)
        assert len(calls) == 4
        combined = {
            "camera": "head",
            "queries": [
                {"label": "source", "rgb": [141, 82, 24]},
                {"label": "other", "rgb": [44, 51, 168]},
            ],
            "compare": True,
            "support_box_px": [0, 0, 30, 30],
        }
        assert toolkit.execute_tool("get_rgbd_view", combined).images == [b"image"]
        assert calls[-1] == ("get_rgbd_view", combined)
        assert not toolkit.solved()
    finally:
        toolkit.close()
    context = RunFinalizationContext(
        output_dir=tmp_path,
        robot_name="g1",
        task_desc=config.task_desc,
        environment_success=False,
        agent_error=None,
        elapsed_s=2.0,
        planner="api",
        model="fixture",
        reasoning_effort="low",
        max_turns=3,
        planner_timeout_s=None,
        finish_result={"status": "success", "assessment": "agent_observation"},
        stats={
            "turns_used": 1,
            "model_requests": [{"started_s": 1, "elapsed_s": 0.3, "ok": True}],
        },
    )
    report = json.loads(spec.finalize_run(context).read_text())
    assert report["model_requests"]["p95_ms"] == 300
    assert report["usage"]["total_output_tokens"] is None
    assert report["tools"]["get_rgbd_view"]["image_bytes"] == 10
    assert report["tools"]["find_object"]["failed"] == 2
    assert report["search_statuses"] == {"ambiguous": 1}
    assert report["stale_queries"] == report["region_failures"] == 1
    assert [
        row["base_link_status"]
        for row in report["tool_samples"]
        if "base_link_status" in row
    ] == ["need_all_surfaces"]
    assert [
        row["support_plane_status"]
        for row in report["tool_samples"]
        if "support_plane_status" in row
    ] == ["need_all_surfaces"]
    assert report["object_task_success_verified"] is False


def test_parallel_calls_are_counted_once_and_old_trace_is_ignored(tmp_path):
    from types import SimpleNamespace

    from robots.g1.metrics import finalize_run

    context = SimpleNamespace(
        output_dir=tmp_path,
        task_desc={"backend": "mock", "rgbd": False, "run_id": "current"},
        stats={},
        elapsed_s=5,
        planner="codex",
        max_turns=4,
        planner_timeout_s=None,
        model=None,
        reasoning_effort="low",
        agent_error="interrupted",
        finish_result=None,
        environment_success=None,
    )
    call = {
        "name": "observe_scene",
        "elapsed_s": 2,
        "ok": True,
        "text_bytes": 1,
        "image_bytes": 0,
    }
    trace = {
        "run_id": "current",
        "tools": [dict(call, started_s=value) for value in (1, 2)],
    }
    (tmp_path / "g1_trace.json").write_text(json.dumps(trace))
    report = json.loads(finalize_run(context).read_text())
    assert report["tool_union_ms"] == 3000
    assert report["unattributed_ms"] == 2000
    assert report["model_requests"] is None
    assert report["planner_error"]
    context.task_desc["run_id"] = "another"
    missing = json.loads(finalize_run(context).read_text())
    assert not missing["tool_trace_available"]
    assert missing["tool_union_ms"] is None
    assert missing["tool_text_bytes"] is None


def test_interrupted_stage_and_retries_remain_attached_to_their_goal(tmp_path):
    from robots.g1.metrics import episode_timing, finalize_run

    episode = {
        "episode_id": "first",
        "task": {"command_count": 1, "task_verified": False},
        "outcome": "failed",
        "validation_scope": "simulation_only",
        "plan": {"request": {"object_id": "part", "target_id": "tray"}},
        "events": [
            {"kind": "queued", "monotonic_s": 0.0},
            {"kind": "running", "monotonic_s": 0.02},
            {
                "kind": "stage_started",
                "monotonic_s": 0.03,
                "data": {"stage": "approach"},
            },
            {"kind": "command_sent", "monotonic_s": 0.04},
            {"kind": "stage_completed", "monotonic_s": 0.09},
            {"kind": "stage_started", "monotonic_s": 0.10, "data": {"stage": "grasp"}},
            {"kind": "verification_pending", "monotonic_s": 0.11},
            {"kind": "failed", "monotonic_s": 0.15},
        ],
    }
    failed = episode_timing(episode, "pick_place")
    assert failed["queue_ms"] == 20
    assert failed["first_command_ms"] == 40
    assert failed["completed_stages"] == [{"name": "approach", "ms": 60}]
    assert failed["interrupted_stage"] == "grasp"
    assert failed["verification_pending"] == 1
    success = dict(
        failed,
        execution_id="second",
        outcome="completed",
        task_verified=True,
        object_task_success=True,
    )
    unconfirmed = dict(
        failed,
        execution_id="third",
        object_id="other",
        outcome="unconfirmed",
        executor_ms=None,
    )
    tool = {
        "name": "run_pick_place",
        "elapsed_s": 0.2,
        "ok": True,
        "text_bytes": 40,
        "image_bytes": 0,
    }
    trace = {
        "run_id": "retry",
        "scope": "simulation_only",
        "opened_s": 1.0,
        "tools": [dict(tool, started_s=value) for value in (1.25, 1.65, 2.15)],
        "executions": [failed, success, unconfirmed],
    }
    (tmp_path / "g1_trace.json").write_text(json.dumps(trace))
    report = json.loads(
        finalize_run(
            RunFinalizationContext(
                output_dir=tmp_path,
                robot_name="g1",
                task_desc={"backend": "mock", "rgbd": False, "run_id": "retry"},
                environment_success=False,
                agent_error="interrupted",
                elapsed_s=2,
                planner="api",
                model="fixture",
                reasoning_effort="low",
                max_turns=3,
                planner_timeout_s=30,
                finish_result=None,
                stats={
                    "model_requests": [
                        {"started_s": start, "elapsed_s": 0.1, "ok": True}
                        for start in (1.1, 1.5, 2.0)
                    ]
                },
            )
        ).read_text()
    )
    assert report["toolkit_to_first_request_ms"] == 100
    assert report["first_request_to_pick_call_ms"] == 150
    assert report["api_cycles"][0]["cycle_ms"] == 350
    assert report["pick_place"]["failed_executor_ms"] == 150
    assert report["pick_place"]["unconfirmed"] == 1
    recovered, unknown = report["pick_place"]["goals"]
    assert recovered["executions"] == 2
    assert not recovered["first_verified"] and recovered["any_verified"]
    assert unknown["executions"] == 1 and not unknown["any_verified"]


def test_local_segmentation_keeps_grid_and_never_sends_model_supplied_paths(tmp_path):
    import base64
    from types import SimpleNamespace

    import imageio.v2 as imageio
    import numpy as np

    from rpent.robots.components.sam3_client import Sam3Client

    image = tmp_path / "view.png"
    rgb = np.zeros((7, 13, 3), dtype=np.uint8)
    imageio.imwrite(image, rgb)
    mask = np.zeros((7, 13), dtype=np.uint8)
    mask[1:6, 3:11] = 255
    requests = []

    def segment(method, *, kwargs, timeout_s):
        assert method == "sam3.segment"
        assert base64.b64decode(kwargs["image_base64"]) == image.read_bytes()
        requests.append(kwargs)
        if kwargs.get("text_prompt") == "missing":
            return {"found": False, "reason": "not detected"}
        selected = mask.T if kwargs.get("text_prompt") == "wrong shape" else mask
        encoded = imageio.imwrite("<bytes>", selected, format="png")
        return {
            "found": True,
            "score": 0.82,
            "mask_png_base64": base64.b64encode(encoded).decode(),
            "mask_shape": list(selected.shape),
        }

    def call(name, args):
        if name == "get_rgbd_view":
            return {
                "camera": "head",
                "frame_id": "fixture",
                "size_px": [13, 7],
                "view_artifact": str(image),
            }
        assert name == "measure_masks" and args["frame_id"] == "fixture"
        assert args["compare"] is True
        first, second = args["masks"]
        assert first["size_px"] == [13, 7]
        packed = np.frombuffer(base64.b64decode(first["bits_base64"]), dtype=np.uint8)
        decoded = np.unpackbits(packed, bitorder="little", count=mask.size)
        np.testing.assert_array_equal(decoded.reshape(mask.shape), mask > 0)
        assert not any(base64.b64decode(second["bits_base64"]))
        return {"matches": [{"status": "unique"}, {"status": "not_found"}]}

    toolkit = get_toolkit(
        "g1",
        runtime_kwargs={
            "client": SimpleNamespace(call=call, close=lambda: None),
            "rgbd": True,
            "sam3": Sam3Client(SimpleNamespace(call=segment)),
        },
        dashboard_events=NullDashboardEventSink(),
        config=SimpleNamespace(output_dir=tmp_path, prompt_vars={}, task_desc={}),
    )
    try:
        assert not toolkit.execute_tool("get_rgbd_view", {"camera": "head"}).is_error
        args = {
            "frame_id": "fixture",
            "compare": True,
            "queries": [
                {"label": "part", "point_px": [9, 3]},
                {"label": "container", "prompt": "missing"},
            ],
        }
        assert toolkit.execute_tool(
            "segment_object", dict(args, frame_id=str(image))
        ).is_error
        assert not requests
        result = toolkit.execute_tool("segment_object", args)
        assert not result.is_error, result.data
        assert requests[0]["point"] == [3, 9]
        assert result.data["matches"][0]["segmentation_score"] == 0.82
        assert "bits_base64" not in result.to_text()
        assert toolkit.execute_tool(
            "segment_object",
            dict(args, queries=[{"label": "bad", "prompt": "wrong shape"}]),
        ).is_error
    finally:
        toolkit.close()


def test_api_planner_uses_native_views_and_recovers_from_an_expired_frame(
    tmp_path, monkeypatch
):
    from types import SimpleNamespace

    import numpy as np
    from pydantic_ai.messages import BinaryContent, ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from rpent.planner.api_loop import ApiAgentLoop

    project = Path(__file__).resolve().parents[6]
    monkeypatch.syspath_prepend(str(project / "src"))
    monkeypatch.syspath_prepend(str(project / "scripts"))
    monkeypatch.setattr("rpent.tools.toolkit.substitute", lambda value: value)
    monkeypatch.setattr("rpent.planner.api_loop.substitute", lambda value: value)
    monkeypatch.setenv("PYDANTIC_AI_NO_BANNER", "1")
    from benchmark_object_harness import Replay
    from gpt_g1.agent_contracts import AgentError

    replay = Replay(tmp_path)
    depth = np.full((replay.camera.height, replay.camera.width), 950, dtype="<u2")
    rgb = np.zeros((*depth.shape, 3), dtype=np.uint8)
    rgb[250:300, 280:360] = [200, 40, 10]
    rgb[350:460, 610:780] = [50, 150, 235]
    depth[250:300, 280:360] = 500
    depth[350:460, 610:780] = 600
    replay.publish(rgb, depth)

    def dispatch(name, args):
        response = replay.tools.dispatch(name, args)
        if not response["ok"]:
            raise AgentError(**response["error"])
        return response["result"]

    def segment(image, *, text_prompt, point, min_score):
        assert image.startswith(b"\x89PNG")
        assert text_prompt == "part" and point is None and min_score == 0.2
        return SimpleNamespace(found=True, mask=rgb[:, :, 0] == 200, score=0.9)

    events = NullDashboardEventSink()
    toolkit = get_toolkit(
        "g1",
        runtime_kwargs={
            "client": SimpleNamespace(
                call=dispatch,
                close=lambda: None,
                ready={"validation_scope": "fake_transport"},
            ),
            "rgbd": True,
            "sam3": SimpleNamespace(segment=segment),
        },
        dashboard_events=events,
        config=SimpleNamespace(output_dir=tmp_path, prompt_vars={}, task_desc={}),
    )
    history = []
    query = [
        {"label": "part", "point_px": [303, 272]},
        {"label": "tray", "rgb": [50, 150, 235]},
    ]

    async def stream(messages, info):
        replies = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not replies:
            name, args = "find_object", {"frame_id": "expired", "queries": query}
        else:
            last = replies[-1]
            payload = json.loads(last.content[0])
            history.append(last.tool_name)
            if last.tool_name == "find_object" and "error" in payload:
                assert payload["code"] == "unknown_frame" and "traceback" not in payload
                name, args = "get_rgbd_view", {"camera": "head"}
            elif last.tool_name == "get_rgbd_view":
                assert isinstance(last.content[1], BinaryContent)
                assert last.content[1].data.startswith(b"\x89PNG")
                assert (
                    "view_artifact" not in payload and "profile_sha256" not in payload
                )
                assert not payload["stale"]
                name, args = (
                    "find_object",
                    {
                        "frame_id": payload["frame_id"],
                        "queries": query,
                        "compare": True,
                    },
                )
            elif last.tool_name == "find_object":
                assert payload["relation"]["available"] and not payload["for_motion"]
                assert payload["base_link_preview"] == {
                    "available": False,
                    "reason": "unverified_camera_to_robot",
                    "for_motion": False,
                }
                ids = [
                    match["candidates"][0]["candidate_id"]
                    for match in payload["matches"]
                ]
                rgb[250:300, 280:360] = 0
                depth[250:300, 280:360] = 950
                rgb[250:300, 305:385] = [200, 40, 10]
                depth[250:300, 305:385] = 500
                replay.publish(rgb, depth)
                name, args = (
                    "refine_object",
                    {"frame_id": payload["frame_id"], "candidate_ids": ids},
                )
            elif last.tool_name == "refine_object":
                assert payload["frame_id"] != payload["previous_frame_id"]
                assert payload["matches"][0]["candidates"][0]["box_px"] == [
                    305,
                    250,
                    385,
                    300,
                ]
                assert isinstance(last.content[1], BinaryContent)
                name, args = (
                    "segment_object",
                    {
                        "frame_id": payload["frame_id"],
                        "queries": [{"label": "part", "prompt": "part"}],
                    },
                )
            elif last.tool_name == "segment_object":
                match = payload["matches"][0]
                assert match["segmentation_score"] == 0.9
                assert not payload["identity_verified"]
                name, args = (
                    "measure_rgbd",
                    {
                        "frame_id": payload["frame_id"],
                        "regions": [
                            {
                                "label": "part",
                                "box_px": match["candidates"][0]["box_px"],
                            }
                        ],
                    },
                )
            else:
                assert last.tool_name == "measure_rgbd"
                assert payload["regions"][0]["ok"] and not payload["for_motion"]
                name, args = (
                    "finish",
                    {
                        "status": "success",
                        "assessment": "agent_observation",
                        "summary": "Measured two surfaces",
                    },
                )
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args))}

    try:
        planner = ApiAgentLoop(
            model=FunctionModel(stream_function=stream), dashboard_events=events
        )
        result = planner.solve(
            system_prompt="Measure visible surfaces without motion.",
            user_message="Check the two roles.",
            toolkit=toolkit,
            max_turns=7,
        )
        assert result.error is None, result.error
        assert history == [
            "find_object",
            "get_rgbd_view",
            "find_object",
            "refine_object",
            "segment_object",
            "measure_rgbd",
        ]
        assert len(result.stats["model_requests"]) == 7
        assert not toolkit.solved()
    finally:
        toolkit.close()
    trace = json.loads((tmp_path / "g1_trace.json").read_text())
    assert trace["tools"][0]["error_code"] == "unknown_frame"
    assert not trace["executions"]
