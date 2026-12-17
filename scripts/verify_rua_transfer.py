"""Audit local LIBERO transfer traces using the standard library, optionally re-run physics."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs/agent-rua/transfer"
ARCHIVE = "actions.tar.xz"
FILES = ("public.json", "trace.json", "judge.json", "model.json")
if not __debug__:
    raise RuntimeError("The verifier requires assertions. Run without -O")


def read(path):
    return json.loads(path.read_bytes())


def digest(value):
    return sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def fingerprint(file):
    return sha256(file.read_bytes()).hexdigest()


def predicates(source, tasks):
    """Extract the independent goal only for scoring. No target keys go to the policy."""
    mapping = {}
    for suite in {t["suite"] for t in tasks}:
        root = source / "libero/libero/bddl_files" / suite
        mapping.update({fingerprint(f): f for f in root.glob("*.bddl")})
    result = {}
    for t in tasks:
        key = t["bddl_sha256"]
        text = mapping[key].read_text(encoding="utf8").split("(:goal", 1)[1]
        match = re.fullmatch(
            r"\s*\(And\s+\(In\s+(\w+)\s+(\w+)_contain_region\)\s*\)\s*\)\s*\)\s*", text
        )
        if not match:
            raise ValueError(
                "This study scores single native containment predicates only"
            )
        result[key] = list(match.groups())
    return result


def validate_history(model, public):
    messages = model["messages"]
    stats = model["stats"]
    cycles = stats["model_requests"]
    assert 0 < len(cycles) == stats["turns_used"] <= 9
    assert all(
        c["tool_images_in_context"] <= 2 and c["output_tokens"] <= 400 for c in cycles
    )
    assert sum(c["input_tokens"] for c in cycles) == stats["total_input_tokens"]
    assert sum(c["output_tokens"] for c in cycles) == stats["total_output_tokens"]
    assert (
        messages[0]["role"] == "user"
        and messages[0]["content"] == public["instruction"]
    )
    initial = messages[0]["initial_observation"]
    calls = public["calls"]
    assert (
        initial["name"] == calls[0]["tool"] == "look"
        and json.loads(initial["content"]) == calls[0]["data"]
    )
    issued = {}
    at = 1
    finish = None
    rejected = 0
    for m in messages[1:]:
        if m["role"] == "assistant":
            for a in m["content"]:
                if isinstance(a, dict) and a.get("type") == "tool_use":
                    assert a["id"] not in issued
                    issued[a["id"]] = a
        if m["role"] != "tool":
            continue
        sent = issued.pop(m["tool_call_id"])
        assert sent["name"] == m["name"]
        data = json.loads(m["content"])
        if m["name"] == "finish":
            if data.get("_finish"):
                assert finish is None and sent["input"]["status"] == data["status"]
                finish = data
            elif sent["input"].get("status") == "success":
                rejected += 1
        else:
            actual = calls[at]
            assert (sent["name"], sent["input"], data) == (
                actual["tool"],
                actual["args"],
                actual["data"],
            )
            at += 1
    assert not issued and at == len(calls) and finish == model["finish"]
    return rejected


def grade(folder, identity, predicate):
    p, t, j, m = (read(folder / f) for f in FILES)
    assert identity == j["identity"] and identity["language"] == p["instruction"]
    rejected = validate_history(m, p)
    inventory = p["calls"][0].get("inventory")
    if inventory:
        first = p["calls"][0]
        assert first["data"]["appearance_hints"] == inventory["labels"]
        assert set(inventory["labels"]) == {r["ref"] for r in first["data"]["objects"]}
        assert any(
            f["reason"] == "detail" and first["inventory_frame"] == f["fingerprint"]
            for f in t["frames"]
        )
        assert inventory["output_tokens"] <= 400 and m["stats"]["turns_used"] <= 8
    actions = t["controls"]
    states = j["native_trace"]
    assert 10 <= len(actions) <= 300 and len(states) == len(actions) + 1
    assert [r["step"] for r in states] == list(range(len(states)))
    for index, a in enumerate(actions, 1):
        assert a["step"] == index and len(a["action"]) == 7 and len(a["proprio"]) == 8
        assert all(math.isfinite(v) and abs(v) <= 1 for v in a["action"])
        assert all(math.isfinite(v) for v in a["proprio"])
        if index <= 10:
            assert a["phase"] == "settle" and a["action"] == [
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                0.0,
                -1.0,
            ]
    assert all(not r["native"] for r in states[:11])
    frames = t["frames"]
    assert [f["step"] for f in frames] == sorted(f["step"] for f in frames)
    assert all(
        10 <= f["step"] <= len(actions) and f["name"] == f"frame-{i:02}.npz"
        for i, f in enumerate(frames)
    )
    frame_ids = {(f["fingerprint"], f["step"]) for f in frames}
    clock = 10
    proposals = 0
    sent = []
    refs = {}
    last_hash = None
    scope = json.dumps([p, m], ensure_ascii=False)
    for key in (
        "native_trace",
        "bddl_sha256",
        "state_sha256",
        "init_file_sha256",
        "goal_state",
        "_1_pos",
    ):
        assert key not in scope
    for call in p["calls"]:
        data = call["data"]
        count = call["command_count"]
        assert type(count) is int and count >= 0
        if call["tool"] != "look":
            proposals += 1
        if count:
            assert call["tool"] in ("act", "place_object")
            assert call["args"]["source_ref"] in refs
            if call["tool"] == "place_object":
                assert call["args"]["target_ref"] in refs
            assert any(
                f["reason"] == "recheck"
                and f["step"] == clock
                and f["fingerprint"] == last_hash
                for f in frames
            )
            segment = actions[clock : clock + count]
            sent.append((call, segment))
            assert len(segment) == count
            if "execution" in data:
                assert call["marks"][-1]["phase"] == "released"
                assert (
                    segment[-1]["proprio"][-1] > 0.066 and segment[-1]["action"][-1] < 0
                )
                ordered = list(dict.fromkeys(a["phase"] for a in segment))
                required = [
                    "approach",
                    "descend",
                    "close",
                    "waypoint_1",
                    "open",
                    "withdraw",
                    "clear",
                ]
                assert [k for k in ordered if k in required] == required
            clock += count
        if "frame_sha256" in call:
            last_hash = call["frame_sha256"]
            assert (last_hash, clock) in frame_ids and data["step"] == clock
            assert re.fullmatch("[0-9a-f]{64}", call["image_sha256"])
            refs = {row["ref"]: row for row in data["objects"]}
            assert len(refs) == len(data["objects"])
        for field, reason in (
            ("detail_sha256", "detail"),
            ("wrist_sha256", "released_wrist"),
            ("empty_sha256", "empty_wrist"),
        ):
            if field in call:
                assert any(
                    f["reason"] == reason and f["fingerprint"] == call[field]
                    for f in frames
                )
    assert clock == len(actions)
    origin = states[10]["poses"]
    keys = {k for k in origin if "_to_robot" not in k}
    source, target = (s + "_pos" for s in predicate)
    assert source in keys and target in keys and source != target
    offsets = {
        k: max(math.dist(r["poses"][k], origin[k]) for r in states[10:]) for k in keys
    }
    bystanders = sorted(k for k in keys - {source} if offsets[k] > 0.015)
    finish = (m.get("finish") or {}).get("status")
    released = any("execution" in c["data"] for c, _ in sent)
    stable = all(r["native"] for r in states[-10:])
    native = states[-1]["native"]
    evidence = [c["data"]["depth_check"] for c, _ in sent if "depth_check" in c["data"]]
    supported = evidence[-1]["supported"] if evidence else None
    full = (
        stable
        and released
        and not bystanders
        and len(sent) == 1
        and offsets[source] > 0.03
        and finish == "success"
        and supported is not False
        and not m["error"]
        and not m["stats"]["request_budget_exhausted"]
        and not m["stats"]["planner_timeout"]
    )
    cycles = m["stats"]["model_requests"]
    model_ms = ([inventory["elapsed_ms"]] if inventory else []) + [
        round(c["elapsed_s"] * 1000, 3) for c in cycles
    ]
    assert all(math.isfinite(ms) and ms > 0 for ms in [*model_ms, p["elapsed_ms"]])
    motion = next(
        (
            c
            for c in cycles
            if {"act", "place_object"} & set(c.get("returned_tools", []))
        ),
        None,
    )
    # Include imaging and any blind read, plus look round trips up to the first proposed
    # motion. This excludes process startup and gaps before the first planner request.
    first = None
    if motion:
        first = p["calls"][0]["elapsed_ms"] + 1000 * (
            motion["started_s"] + motion["elapsed_s"] - cycles[0]["started_s"]
        )
    phases = {a["phase"] for a in actions}
    return dict(
        index=identity["index"],
        state=identity["state"],
        instruction=identity["language"],
        native=native,
        ever=any(r["native"] for r in states),
        stable=stable,
        complete=full,
        source_motion_mm=round(1000 * offsets[source], 2),
        other_moved=bystanders,
        max_other_mm=round(
            1000 * max((offsets[k] for k in keys - {source}), default=0), 2
        ),
        proposals=proposals,
        dispatched=len(sent),
        released=released,
        reclosed="reclose" in phases,
        detail="detail" in {f["reason"] for f in frames},
        depth_supported=supported,
        finish=finish,
        rejected_success=rejected,
        false_success=finish == "success" and not native,
        steps=len(actions),
        requests=m["stats"]["turns_used"] + int(bool(inventory)),
        input_tokens=m["stats"]["total_input_tokens"]
        + (inventory or {}).get("input_tokens", 0),
        output_tokens=m["stats"]["total_output_tokens"]
        + (inventory or {}).get("output_tokens", 0),
        model_ms=model_ms,
        inventory_ms=inventory["elapsed_ms"] if inventory else None,
        first_action_ms=round(first, 3) if first is not None else None,
        elapsed_ms=p["elapsed_ms"],
        errors=[c["data"]["code"] for c in p["calls"] if "code" in c["data"]],
        exhausted=m["stats"]["request_budget_exhausted"],
        timeout=m["stats"]["planner_timeout"],
        planner_error=bool(m["error"]),
    )


def aggregate(rows):
    result = {
        k: sum(r[k] for r in rows)
        for k in (
            "native",
            "ever",
            "stable",
            "complete",
            "proposals",
            "dispatched",
            "released",
            "reclosed",
            "detail",
            "false_success",
            "rejected_success",
            "steps",
            "requests",
            "input_tokens",
            "output_tokens",
            "exhausted",
            "timeout",
            "planner_error",
        )
    }
    result.update(
        n=len(rows),
        with_other_motion=sum(bool(r["other_moved"]) for r in rows),
        with_rejected_success=sum(bool(r["rejected_success"]) for r in rows),
        confirmed_depth=sum(r["depth_supported"] is True for r in rows),
    )
    for key in (
        "elapsed_ms",
        "model_ms",
        "first_action_ms",
        "inventory_ms",
        "steps",
        "requests",
    ):
        if key == "model_ms":
            values = sorted(ms for r in rows for ms in r[key])
        else:
            values = sorted(r[key] for r in rows if r[key] is not None)
        result[key + "_n"] = len(values)
        result[key + "_p50_p95"] = (
            [values[math.ceil(len(values) * q) - 1] for q in (0.50, 0.95)]
            if values
            else []
        )
    return result


def replay_physics(trial, identity, *, images=True, environment=None, inspect=None):
    """Apply the stored 7-D controls to the original state. Do not load a planner or an agent-selected pose."""
    import numpy as np

    sys.path.insert(0, str(ROOT / "scripts/rua_transfer"))
    from simulator import simulate

    expected = read(trial / "trace.json")
    judge = read(trial / "judge.json")["native_trace"]
    actions = expected["controls"]
    frames = expected["frames"]
    with TemporaryDirectory() as tmp:
        with (environment or simulate)(Path(tmp), identity) as episode:
            pos = 0
            for step in range(len(episode.trace), len(actions) + 1):
                if step > 10:
                    action = actions[step - 1]
                    episode.advance(action["action"], action["phase"])
                if images:
                    while pos < len(frames) and frames[pos]["step"] == step:
                        f = frames[pos]
                        frame = episode.photo(f["reason"])
                        if frame.fingerprint != f["fingerprint"]:
                            raise ValueError(
                                f"Changed RGB-D frame at {trial.name}/{pos}"
                            )
                        if inspect is not None:
                            inspect(f["reason"], frame)
                        pos += 1
            assert pos == len(frames) or not images
            assert len(episode.privileged) == len(judge)
            for obs, stored in zip(episode.privileged, judge, strict=True):
                assert (
                    stored["native"] == obs["native"] and stored["step"] == obs["step"]
                )
                for key, xyz in obs["poses"].items():
                    assert math.dist(xyz, stored["poses"][key]) <= 1e-6
            np.testing.assert_allclose(
                [a["proprio"] for a in episode.trace],
                [a["proprio"] for a in actions],
                rtol=0,
                atol=1e-6,
            )
    return len(actions), pos


def bundle_files(root, study):
    sources = {}
    for name in study["batches"]:
        if not re.fullmatch("[a-z0-9-]+", name):
            raise ValueError("Unexpected batch name")
        group = root / name
        manifest = read(group / "manifest.json")
        for rel, checksum in manifest["snapshot"]["sources"].items():
            if rel.startswith("scripts/rua_transfer/"):
                file = root / (name + "-src") / Path(rel).name
                assert fingerprint(file) == checksum
                sources[checksum] = file
            else:
                assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                assert fingerprint(ROOT / rel) == checksum
        yield f"{name}/manifest.json", group / "manifest.json"
        for i in range(len(manifest["tasks"])):
            interrupted = name in study.get("interrupted", {})
            if interrupted and i > 0:
                break
            for f in FILES:
                if interrupted and f == "model.json":
                    continue
                yield f"{name}/{i:03}/{f}", group / f"{i:03}" / f
    for key, file in sorted(sources.items()):
        yield f"sources/{key}.txt", file


def pack(root, report, study, source):
    """Store simulation JSON and immutable source text only. Exclude logs and simulator assets."""
    tasks = [
        t for n in study["batches"] for t in read(root / n / "manifest.json")["tasks"]
    ]
    goals = predicates(source, tasks)
    archive = report / ARCHIVE
    with tarfile.open(archive, "x:xz", preset=6) as tar:

        def put(rel, b):
            if b"/home/" in b or b"/dev/shm/" in b or len(b) > 4 << 20:
                raise ValueError(rel)
            info = tarfile.TarInfo(rel)
            info.size = len(b)
            tar.addfile(info, BytesIO(b))

        put("predicates.json", json.dumps(goals, sort_keys=True).encode())
        for rel, file in bundle_files(root, study):
            put(rel, file.read_bytes())
    archive.with_suffix(".xz.sha256").write_text(
        f"{fingerprint(archive)}  {ARCHIVE}\n", encoding="ascii"
    )


def unpack(report, study, root):
    archive = report / ARCHIVE
    if fingerprint(archive) != archive.with_suffix(".xz.sha256").read_text().split()[0]:
        raise ValueError("Archive checksum mismatch")
    total = 0
    with tarfile.open(archive, "r:xz") as tar:
        for f in tar:
            p = PurePosixPath(f.name)
            total += f.size
            if (
                not f.isfile()
                or p.is_absolute()
                or ".." in p.parts
                or "\\" in f.name
                or not p.parts
                or p.parts[0] not in {*study["batches"], "sources", "predicates.json"}
                or p.suffix not in (".json", ".txt")
                or f.size > 4 << 20
                or total > 512 << 20
            ):
                raise ValueError(f"Unexpected archive member: {f.name}")
            dest = root / p
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(f) as src, dest.open("xb") as output:
                output.write(src.read())


def review(root, study, *, current=True):
    goals = read(root / "predicates.json")
    batches = {}
    manifests = {}
    from rua_transfer.serve_models import spec

    profiles = study.get("profiles", {})
    for name in study["batches"]:
        directory = root / name
        manifest = read(directory / "manifest.json")
        manifests[name] = manifest
        snap = manifest["snapshot"]
        assert snap["libero"] == "8f1084e3132a39270c3a13ebe37270a43ece2a01"
        assert snap["server"] == spec(profiles.get(name, "4b"))
        for path, key in snap["sources"].items():
            assert not Path(path).is_absolute() and ".." not in Path(path).parts
            if path.startswith("scripts/rua_transfer/"):
                assert fingerprint(root / "sources" / (key + ".txt")) == key
            if current and name == study["candidate"]:
                if fingerprint(ROOT / path) != key:
                    raise ValueError(f"Candidate source differs: {path}")
        assert snap["config"]["max_steps"] == 300 and snap["config"]["settle"] == 10
        tasks = manifest["tasks"]
        ids = [(t["suite"], t["index"], t["state"]) for t in tasks]
        assert len(ids) == len(set(ids)) and ids
        if name in study.get("interrupted", {}):
            attempt = directory / "000"
            trace = read(attempt / "trace.json")["controls"]
            assert (
                len(trace) == 300
                and read(attempt / "judge.json")["identity"] == tasks[0]
            )
            batches[name] = dict(
                scored=False,
                steps_recorded=len(trace),
                reason=study["interrupted"][name],
            )
            continue
        rows = []
        for i, task in enumerate(tasks):
            try:
                rows.append(
                    grade(directory / f"{i:03}", task, goals[task["bddl_sha256"]])
                )
            except Exception as exc:
                raise ValueError(f"Inconsistent evidence for {name}/{i:03}") from exc
        batches[name] = dict(
            split=manifest["split"],
            snapshot=digest(snap),
            overall=aggregate(rows),
            rows=rows,
        )
    for names in study["frozen"]:
        assert len({batches[name]["snapshot"] for name in names}) == 1
    for name, freeze in study["first_attempts"].items():
        expected = [
            (i, j) for j in freeze["initial_states"] for i in freeze["task_indices"]
        ]
        assert digest(manifests[freeze["development"]]) == freeze["manifest_digest"]
        assert batches[name]["snapshot"] == freeze["snapshot_digest"]
        assert [(r["index"], r["state"]) for r in batches[name]["rows"]] == expected
        assert all(t["suite"] == freeze["suite"] for t in manifests[name]["tasks"])
    result = {"study_sha256": digest(study), "batches": batches}
    if "paired" in study:
        result["paired"] = {
            label: check_pair(root, pair, manifests, batches)
            for label, pair in study["paired"].items()
        }
    return result


def check_pair(root, pair, manifests, batches):
    left, right = pair["groups"]
    expected = pair["protocol"]
    a, b = (manifests[name] for name in (left, right))
    assert a["tasks"] == b["tasks"]
    assert {k: v for k, v in a["snapshot"].items() if k != "server"} == {
        k: v for k, v in b["snapshot"].items() if k != "server"
    }
    assert [a["snapshot"]["server"], b["snapshot"]["server"]] == [
        expected["models"][profile] for profile in ("4b", "27b")
    ]
    assert digest(a["snapshot"]) == expected["snapshot_digest"]
    assert digest(manifests[expected["development"]]) == expected["manifest_digest"]
    assert [(t["suite"], t["index"], t["state"]) for t in a["tasks"]] == [
        (expected["suite"], idx, state)
        for state in expected["initial_states"]
        for idx in expected["task_indices"]
    ]
    changes = {"both": 0, "only_4b": 0, "only_27b": 0, "neither": 0}
    for i, (x, y) in enumerate(
        zip(batches[left]["rows"], batches[right]["rows"], strict=True)
    ):
        u, v = (
            read(root / k / f"{i:03}" / "public.json")["calls"][0]
            for k in (left, right)
        )
        for key in ("frame_sha256", "inventory_frame", "image_sha256"):
            assert u[key] == v[key]
        for key in ("image_sha256", "prompt"):
            assert u["inventory"][key] == v["inventory"][key]
        changes[
            ("neither", "only_27b", "only_4b", "both")[
                2 * int(x["complete"]) + int(y["complete"])
            ]
        ] += 1
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument(
        "--records-only",
        action="store_true",
        help="Do not require current candidate hashes",
    )
    parser.add_argument(
        "--pack-root",
        type=Path,
        help="Make a new evidence archive from fresh local runs",
    )
    parser.add_argument(
        "--libero-source", type=Path, help="Original LIBERO checkout for goal hashes"
    )
    parser.add_argument(
        "--simulate",
        nargs="+",
        metavar="GROUP",
        help="Require the exact simulator and replay selected groups",
    )
    parser.add_argument(
        "--no-image-check",
        action="store_true",
        help="When replaying physics compare actions and state only",
    )
    args = parser.parse_args()
    study = read(args.report / "study.json")
    if args.pack_root:
        if not args.libero_source:
            parser.error("--pack-root needs --libero-source")
        pack(args.pack_root, args.report, study, args.libero_source)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        unpack(args.report, study, root)
        result = review(root, study, current=not args.records_only)
        summary = args.report / "summary.json"
        if args.pack_root:
            with summary.open("x", encoding="utf8") as file:
                json.dump(result, file, indent=2, ensure_ascii=False, allow_nan=False)
                file.write("\n")
        if result != read(summary):
            raise ValueError("Published scores differ from recorded actions")
        for name, d in result["batches"].items():
            if not d.get("scored", True):
                print(name, "unscored", d["reason"])
                continue
            s = d["overall"]
            print(
                name,
                "native",
                s["native"],
                "/",
                s["n"],
                "complete",
                s["complete"],
                "other motion",
                s["with_other_motion"],
                "false success",
                s["false_success"],
            )
        for name in args.simulate or ():
            if name not in result["batches"] or not result["batches"][name].get(
                "scored", True
            ):
                parser.error("Select a complete batch from study.json")
            directory = root / name
            tasks = read(directory / "manifest.json")["tasks"]
            if args.libero_source:
                public = predicates(args.libero_source, tasks)
                recorded = read(root / "predicates.json")
                assert all(recorded[k] == v for k, v in public.items())
            for i, t in enumerate(tasks):
                steps, frames = replay_physics(
                    directory / f"{i:03}", t, images=not args.no_image_check
                )
                print(
                    name, i, "replayed", steps, "steps,", frames, "frames", flush=True
                )
    print(
        "Verified local simulation records. No new model requests or hardware commands."
    )


if __name__ == "__main__":
    main()
