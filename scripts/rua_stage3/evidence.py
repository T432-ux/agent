"""Reconcile private disturbance evidence with the persisted queue and per-tool world states."""

from collections import Counter
import hashlib
import math
import sqlite3
from contextlib import closing

from recovery_cases import RGB
from regression import audit
from gpt_g1.agent_contracts import digest

ACTION = {"act", "place_object"}
TRANSIENT = {
    "observation_id",
    "captured_at",
    "captured_monotonic_s",
    "source_sequence",
    "can_command",
    "validation_scope",
}
DIRECTIONS = {
    (0, 1): "right",
    (0, -1): "left",
    (1, 1): "image_up",
    (1, -1): "image_down",
    (2, 1): "lift",
    (2, -1): "lower",
}


def persistent(state):
    return {k: v for k, v in state.items() if k not in TRANSIENT}


def entity(row):
    return {k: v for k, v in row.items() if k not in ("rgb", "shape")}


def entities(world):
    result = {e["entity_id"]: e for e in world["entities"]}
    assert len(result) == len(world["entities"])
    return result


def external(world, change):
    """Rebuild the permitted delta on the actual prior world, preserving every other field."""
    kept = [
        dict(row, position_m=change.get("positions_m", {}).get(row["entity_id"], row["position_m"]))
        for row in world["entities"]
        if row["entity_id"] not in change.get("remove", [])
    ]
    return dict(
        world,
        scene_revision=world["scene_revision"] + 1,
        entities=kept + [entity(row) for row in change.get("add", [])],
    )


def visible(view, world, colors, index):
    """Map public refs to tracks by role, measured XYZ and palette, never by array position."""
    remaining = entities(world)
    refs = {}
    for obj in view["objects"]:

        def matches(row):
            x, y, z = row["position_m"]
            z += (1 if row["kind"] == "graspable" else -1) * row["size_m"][2] / 2
            # A placed object can hide the middle of a container floor.
            # Associate a visible surface point within its footprint. Execution
            # accuracy is independently tested against the true goal by path_check.
            u, v, w = obj["surface_base_mm"]
            covered = row["kind"] == "container" and any(
                part["kind"] == "graspable" and part["position_m"][:2] == [x, y] for part in world["entities"]
            )
            xy_ok = (
                abs(u - x * 1000) < row["size_m"][0] * 500 and abs(v - y * 1000) < row["size_m"][1] * 500
                if covered
                else math.dist([x * 1000, y * 1000], [u, v]) <= 2.00001
            )
            color = colors[row["entity_id"]]
            return (
                row["kind"] == obj["role"]
                and xy_ok
                and abs(w - z * 1000) <= 2.00001
                and min(RGB, key=lambda label: math.dist(color, RGB[label])) == obj["color_hint"]
            )

        (key,) = [key for key, row in remaining.items() if matches(row)]
        del remaining[key]
        ref = obj["ref"]
        if ref is not None:
            assert int(ref[1:]) == index and ref not in refs
            refs[ref] = key
        else:
            assert obj["needs_choice"]
    assert not remaining
    if "graspable_vertical_order" in view:
        order = view["graspable_vertical_order"]
        assert order["axis"] == "base_link.z" and order["min_gap_mm"] == 5
        objects = [o for o in view["objects"] if o["role"] == "graspable"]
        for label, fn in (("highest_surface", max), ("lowest_surface", min)):
            extreme = fn(o["surface_base_mm"][2] for o in objects)
            near = [o for o in objects if abs(o["surface_base_mm"][2] - extreme) < 5]
            assert order[label] == (near[0]["ref"] if len(near) == 1 else None)
    return refs


def proposal_matches(name, args, refs, step):
    """Match symbolic alignments and ordered signed distances before any numeric planning."""
    if not step or refs.get(args.get("source_ref")) != step["object_id"]:
        return False
    if "moves_mm" not in step:
        return (
            name == "place_object"
            and refs.get(args.get("target_ref")) == step["target_id"]
            and args.get("relation") == step["relation"]
        )
    if name != "act" or len(args.get("path", [])) != len(step["moves_mm"]):
        return False
    rules = {r["step"]: r for r in step.get("alignments", [])}
    for i, (move, xyz) in enumerate(zip(args["path"], step["moves_mm"], strict=True), 1):
        if i in rules:
            rule = rules[i]
            if move.get("align") != rule["axis"] or refs.get(move.get("target_ref")) != rule["landmark_id"]:
                return False
        else:
            ((axis, delta),) = [(j, d) for j, d in enumerate(xyz) if d]
            if move != {"direction": DIRECTIONS[axis, 1 if delta > 0 else -1], "distance_mm": abs(delta)}:
                return False
    return True


def image_history(folder, metrics, trace, private_keys):
    """Reconstruct the first-plus-latest image budget from tool spans and saved PNGs.

    Earlier trials predate per-image hashes. In those trials we can check only
    byte counts, the complete image multiset and the preflight image hashes.
    """
    files = list((folder / "executor/views").glob("*_labels.png"))
    labels = Counter(audit.fingerprint(f) for f in files)
    spans = trace["tools"]
    assert Counter(f.stat().st_size for f in files) == Counter(s["image_bytes"] for s in spans if s["image_bytes"])
    if "image_sha256" in spans[0]:
        assert labels == Counter(h for s in spans for h in s.get("image_sha256", []))
        for span in spans:
            assert bool(span.get("image_sha256")) == bool(span["image_bytes"])
            if "image_caption" in span:
                caption = span["image_caption"]
                assert (
                    span["image_bytes"] and hashlib.sha256(caption.encode()).hexdigest() == span["caption_sha256"]
                )
                assert not any(key in caption for key in private_keys)
    assert metrics["tool_image_budget"] == 2 and spans[0]["image_bytes"]
    assert metrics["tool_image_bytes"] == sum(s["image_bytes"] for s in spans)
    assert metrics["tool_text_bytes"] == sum(s["text_bytes"] for s in spans)
    for sample, span in zip(metrics["tool_samples"], spans, strict=True):
        assert all(sample[key] == span[key] for key in ("name", "ok", "text_bytes", "image_bytes"))
        assert sample["ms"] == round(1000 * span["elapsed_s"], 3)
    images = [spans[0]["image_bytes"]]
    index = 1
    for turn, cycle in enumerate(metrics["api_cycles"], 1):
        assert cycle["turn"] == turn and cycle["tools"] == cycle["returned_tools"]
        assert cycle["tool_images_in_context"] == min(2, len(images))
        assert cycle["tool_image_bytes_in_context"] == images[0] + (images[-1] if len(images) > 1 else 0)
        assert cycle["omitted_tool_images"] == max(0, len(images) - 2)
        for name in cycle["tools"]:
            span = spans[index]
            assert name == span["name"]
            if span["image_bytes"]:
                images.append(span["image_bytes"])
            index += 1
    assert index == len(spans)
    return labels


def replay(folder, scene, metrics, trace, calls):
    """Yield one verified record per proposal. Absent perturbations earn no recovery credit."""
    log = audit.read(folder / "executor/scene_events.json")
    assert log["schema_version"] == "g1-mock-checks-v1"
    commands = log["commands"]
    assert len({c["owner_thread"] for c in commands}) <= 1
    assert metrics["executions"] == trace["executions"]
    assert len(trace["planning_s"]) == len(log["checks"])
    episodes = audit.command_records(folder, metrics)
    db = (folder / "executor/runtime.sqlite3").resolve().as_uri()
    with closing(sqlite3.connect(db + "?mode=ro&immutable=1", uri=True)) as conn:
        assert [r[0] for r in conn.execute("SELECT plan_id FROM plans ORDER BY rowid")] == [
            e["task"]["plan_id"] for e in episodes
        ]
    steps = audit.read(folder / "states.json")["steps"]
    observations = sorted((folder / "observation.json").glob("*.json"), key=lambda f: int(f.stem))
    assert [audit.read(f) for f in observations] == [s["state"] for s in steps]
    identity = log["final"]["identity"]
    assert identity["validation_scope"] == "simulation_only" and identity["coordinate_frame"] == "base_link"
    world = dict(
        entities=[entity(e) for e in scene["entities"]],
        identity=identity,
        held_object_id=None,
        tcp_position_m=[0.25, 0.3, 0.4],
        gripper_open=False,
        robot_revision=0,
        scene_revision=0,
    )
    checks = log["checks"]
    actions = [(call, result, span) for call, result, span in calls if call["name"] in ACTION]
    ci = ei = sent = edits = last_seq = 0
    for (call, result, span), step in zip(actions, steps, strict=True):
        assert step["command"] == dict(action=call["name"], **call["input"]) and step["result"] == result
        state = step["state"]
        assert state["validation_scope"] == "simulation_only"
        start, end = span["started_s"], state["captured_monotonic_s"]
        assert start < end <= start + span["elapsed_s"]
        before = world
        check = checks[ci] if ci < len(checks) and checks[ci]["before"]["captured_monotonic_s"] <= end else None
        changed = False
        if check:
            ci += 1
            t = check["before"]["captured_monotonic_s"]
            assert start <= t <= end and persistent(check["before"]) == world
            assert (check["after_releases"], check["command_count"]) == (ei, sent)
            changes = scene["changes"]
            changed = edits < len(changes) and changes[edits]["after_releases"] == ei
            assert ("after" in check) == changed
            if changed:
                assert check["change_index"] == edits and t < check["after"]["captured_monotonic_s"] < end
                world = external(world, changes[edits])
                assert persistent(check["after"]) == world
                edits += 1
        assert (result.get("code") == "stale_scene") == changed
        episode = None
        if ei < len(episodes) and episodes[ei]["events"][0]["monotonic_s"] <= end:
            episode = episodes[ei]
            events = episode["events"]
            assert check and not changed and t < events[0]["monotonic_s"] <= events[-1]["monotonic_s"] < end
            assert episode["plan"]["world_binding"] == digest(world)
            assert events[0]["kind"] == "queued" and events[-1]["kind"] == "completed"
            last_seq += len(events)
            assert [e["seq"] for e in events] == list(range(last_seq - len(events) + 1, last_seq + 1))
            assert episode["task"]["last_event_seq"] == last_seq
            assert all(a["monotonic_s"] <= b["monotonic_s"] for a, b in zip(events, events[1:]))
            plan = episode["plan"]
            assert plan["identity"] == identity and plan["feasible"] and not plan["hardware_execution_ready"]
            assert plan["coordinate_frame"] == "base_link" and plan["length_unit"] == "meter"
            assert metrics["executions"][ei]["object_id"] == plan["request"]["object_id"]
            emitted = [e for e in events if e["kind"] == "command_sent"]
            assert len(emitted) == result["command_count"]
            actual = commands[sent : sent + len(emitted)]
            assert sum(c["kind"] == "release" for c in actual) == 1
            requested = [e for e in events if e["kind"] == "command_requested"]
            for c, request, event, action in zip(actual, requested, emitted, plan["actions"], strict=True):
                assert c["name"] == action["name"] == request["data"]["action"] == event["data"]["action"]
                assert c["kind"] == action["kind"]
                assert request["monotonic_s"] <= c["sent_monotonic_s"] <= event["monotonic_s"] <= end
            sent += len(actual)
            source = episode["plan"]["request"]["object_id"]
            measured = entities(state)[source]["position_m"]
            updated = [dict(e, position_m=measured) if e["entity_id"] == source else e for e in world["entities"]]
            world = dict(world, entities=updated, robot_revision=sent, scene_revision=world["scene_revision"] + 1)
            ei += 1
        # An unregistered movement, extra command or stale dispatch invalidates the evidence.
        assert world == persistent(state) and bool(episode) == span["ok"]
        yield before, world, episode, changed, bool(check)
    assert (ci, ei, sent) == (len(checks), len(episodes), len(commands))
    assert persistent(log["final"]) == world
    assert trace["tools"][-1]["started_s"] < log["final"]["captured_monotonic_s"]
