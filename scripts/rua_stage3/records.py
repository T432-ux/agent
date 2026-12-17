"""Package and check only synthetic stage-three trials. Never import code from a bundle."""

import argparse
from collections import Counter
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import tarfile

from audit_recovery import score as recovery_score
from regression import BASE, ROOT, SUITES, audit, motion_check, score as static_score
from gpt_g1.agent_contracts import digest

REPORT = ROOT / "docs/agent-rua/stage3_5090"
ARCHIVE = "replay.tar.xz"
# Allow only simulation records consumed by the reviewers, excluding console logs,
# credentials, environment dumps, unrelated observations and native recordings.
TRIAL = (
    "g1_metrics.json",
    "g1_trace.json",
    "transcript_g1_task.json",
    "states.json",
    "exec_*.json",
    "observation.json/*.json",
    "executor/runtime.sqlite3",
    "executor/views/*_labels.png",
)


def trials(folder, kind):
    if kind == "recovery":
        for name in ("snapshot.json", "manifest.json", "goals.json", "preflight.json", "summary.json"):
            yield folder / name
        for case in audit.read(folder / "manifest.json")["cases"]:
            yield folder / "scenes" / case["scene"]
            raw = folder / "trials" / Path(case["scene"]).stem
            yield raw / "executor/scene_events.json"
            yield from trial_files(raw)
    elif kind == "partial":
        for suite in SUITES:
            group = folder / suite
            if not (group / "manifest.json").is_file():
                break
            for name in ("snapshot.json", "manifest.json"):
                yield group / name
            for row in audit.read(group / "manifest.json"):
                metrics = group / row["case"] / "g1_metrics.json"
                if not metrics.is_file():
                    return
                yield metrics
    elif kind in ("static", "interrupted"):
        if kind == "static":
            for name in ("paired_preflight.json", "triple_preflight.json", "summary.json"):
                yield folder / name
        for suite in SUITES:
            group = folder / suite
            for name in ("snapshot.json", "manifest.json", "goals.json", "checks.json"):
                yield group / name
            for case in audit.read(group / "manifest.json"):
                raw = group / case["case"]
                if kind == "static":
                    yield from trial_files(raw)
                else:
                    # This interrupted run has an uncheckpointed WAL. Retain its
                    # failure metrics but never submit it as a replayable score.
                    yield raw / "g1_metrics.json"
    else:
        raise ValueError(kind)


def trial_files(folder):
    for pattern in TRIAL:
        for path in sorted(folder.glob(pattern)):
            if not path.name.endswith("_evaluation.json"):
                yield path


def snapshots(root, study):
    baseline = audit.read(BASE / "provenance.json")["runtime"]
    needed = {}
    for name, kind in study["batches"].items():
        assert re.fullmatch("[a-z0-9-]+", name)
        path = "snapshot.json" if kind == "recovery" else "triple/snapshot.json"
        snap = audit.read(root / name / path)
        if name == study["baseline"]:
            assert snap["sources"] == baseline
        for path, checksum in snap["sources"].items():
            if baseline.get(path) != checksum:
                needed[checksum] = path
        for driver, checksum in snap.get("driver", {}).items():
            path = BASE / driver if driver == "motion_check.py" else Path(__file__).with_name(driver)
            if driver == "motion_check.py":
                assert audit.fingerprint(path) == checksum
            else:
                needed[checksum] = path.relative_to(ROOT).as_posix()
    return needed


def store(bundle, name, data):
    info = tarfile.TarInfo(name)
    info.size = len(data)
    if info.size > 4 << 20 or b"/home/" in data or b"/dev/shm/" in data:
        raise ValueError(f"Unexpected local or oversized content: {name}")
    bundle.addfile(info, BytesIO(data))


def pack(root, report, study, versions):
    needed = snapshots(root, study)
    sources = {}
    for directory in (ROOT, *versions):
        files = [directory] if directory.is_file() else [directory / rel for rel in set(needed.values())]
        for file in files:
            if file.is_file() and (checksum := audit.fingerprint(file)) in needed:
                sources[checksum] = file
    if needed.keys() - sources.keys():
        raise ValueError({name: h for h, name in needed.items() if h not in sources})
    archive = report / ARCHIVE
    with tarfile.open(archive, "x:xz", preset=6) as bundle:
        for key, file in sorted(sources.items()):
            store(bundle, f"sources/{key}.txt", file.read_bytes())
        for name, kind in study["batches"].items():
            for path in trials(root / name, kind):
                if not path.resolve().is_relative_to((root / name).resolve()):
                    raise ValueError(path)
                store(bundle, path.relative_to(root).as_posix(), path.read_bytes())
    archive.with_suffix(".xz.sha256").write_text(f"{audit.fingerprint(archive)}  {ARCHIVE}\n", encoding="ascii")


def extract(report, work, study, only=None):
    path = report / ARCHIVE
    checksum = path.with_suffix(".xz.sha256").read_text(encoding="ascii").split()[0]
    if audit.fingerprint(path) != checksum:
        raise ValueError("Stage-three archive checksum mismatch")
    size = 0
    with tarfile.open(path, "r:xz") as bundle:
        for entry in bundle:
            item = PurePosixPath(entry.name)
            size += entry.size
            if (
                not entry.isfile()
                or len(item.parts) < 2
                or ".." in item.parts
                or "\\" in entry.name
                or item.parts[0] not in {"sources", *study["batches"]}
                or item.is_absolute()
                or item.suffix not in {".txt", ".json", ".png", ".sqlite3"}
                or entry.size > 4 << 20
                or size > 512 << 20
            ):
                raise ValueError(f"Unexpected entry: {entry.name}")
            if only and not entry.name.startswith(only):
                continue
            dest = work / item
            dest.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(entry) as source, dest.open("xb") as output:
                output.write(source.read())


def interrupted(folder):
    """Describe an unscored attempt without inferring its unpersisted actions."""
    statuses = Counter()
    failures = []
    for suite in SUITES:
        for row in audit.read(folder / suite / "checks.json"):
            metrics = audit.read(folder / suite / row["case"] / "g1_metrics.json")
            assert metrics["backend"] == "mock" and row["run"] == metrics["run_id"]
            statuses[row["outcome"]] += 1
            if metrics["planner_error"]:
                failures.append([suite, row["case"]])
    assert failures
    return {"scored": False, "planner_errors": failures, "recorded_outcomes": dict(statuses)}


def partial(folder):
    """Inventory the verified prefix of an interrupted run without assigning a score."""
    source = audit.read(folder / "triple/snapshot.json")["sources"]
    available = []
    for suite in SUITES:
        group = folder / suite
        if not group.is_dir():
            break
        assert audit.read(group / "snapshot.json")["sources"] == source
        for row in audit.read(group / "manifest.json"):
            path = group / row["case"] / "g1_metrics.json"
            if not path.is_file():
                return {"scored": False, "recorded_prefix": available, "interrupted_at": [suite, row["case"]]}
            metrics = audit.read(path)
            assert metrics["backend"] == "mock"
            available.append([suite, row["case"], metrics["run_id"], len(metrics["api_cycles"])])
    raise ValueError("Expected a partial suite")


def alignment_counts(folder, rows):
    """Count actual landmark/axis checks separately from success by endpoint."""
    goals = audit.read(folder / "goals.json")
    expected = matched = strict = reached = 0
    for row in rows:
        steps = goals[row["name"]]["steps"]
        moves = [p for p in row["proposals"] if p["dispatched"]]
        task_ok = row["complete"]
        for index, step in enumerate(steps):
            if not step.get("alignments"):
                continue
            expected += 1
            ok = index < len(moves) and moves[index]["measured_alignment"]
            matched += int(ok)
            reached += int(ok and moves[index]["geometry"])
            task_ok &= ok
        strict += int(task_ok)
    return {
        "requested": expected,
        "bound_to_requested_landmark": matched,
        "also_reached": reached,
        "complete_with_required_measurements": strict,
    }


def review(root, study, *, current=True):
    """Recompute each group, never pool trials from different prompts or versions."""
    assert study["schema"] == "g1-stage-three-5090-v1"
    sources = snapshots(root, study)
    assert set(f.stem for f in (root / "sources").glob("*.txt")) == set(sources)
    for checksum in sources:
        assert audit.fingerprint(root / "sources" / (checksum + ".txt")) == checksum
    batches, preflights, ids = {}, {}, set()
    for name, kind in study["batches"].items():
        folder = root / name
        runs = []
        if kind == "partial":
            batches[name] = partial(folder)
            continue
        if kind == "interrupted":
            batches[name] = interrupted(folder)
            continue
        if kind == "recovery":
            result = recovery_score(folder)
            split = result["split"]
            preflight = audit.read(folder / "preflight.json")
            assert preflights.setdefault(split, preflight) == preflight
            rows = result["rows"]
            batches[name] = {
                **{k: result[k] for k in ("split", "suite", "snapshot", "runtime", "overall", "costs")},
                "alignments": alignment_counts(folder, rows),
                "incomplete": [r["name"] for r in rows if not r["complete"]],
                "wrong_executions": [r["name"] for r in rows if r["wrong_executions"]],
                "false_success": [r["name"] for r in rows if r["false_success"]],
            }
            runs = [r["run_id"] for r in rows]
        elif kind == "static":
            result = static_score(folder)
            batches[name] = {"runtime": digest(result["sources"])}
            for key in ("triple", "regression"):
                overall, costs, rows = (result[key][k] for k in ("overall", "costs", "rows"))
                batches[name][key] = {
                    "overall": {k: v["total"] if isinstance(v, dict) else v for k, v in overall.items()},
                    "costs": costs,
                    "incomplete": [r["case"] for r in rows if not r["passed"]],
                }
                runs.extend(r["run_id"] for r in rows)
        else:
            raise ValueError(kind)
        if audit.read(folder / "summary.json") != result:
            raise ValueError(f"Saved results disagree with raw evidence: {name}")
        assert len(runs) == len(set(runs)) and not ids.intersection(runs)
        ids.update(runs)
    for freeze in study["freeze"]:
        frozen = [batches[key] for key in freeze]
        assert len({b["runtime"] for b in frozen}) == len({b["snapshot"] for b in frozen if "snapshot" in b}) == 1
    for record in study.get("first_attempts", []):
        batch = batches[record["name"]]
        assert batch["snapshot"] == record["snapshot"] and batch["runtime"] == record["runtime"]
        assert batch["suite"] == record[batch["split"]]
        assert all(batches[k]["runtime"] == record["runtime"] for k in record["evaluated"])
    if current and study.get("candidate"):
        published = audit.read(root / study["candidate"] / "snapshot.json")
        runtime = motion_check.snapshot()
        if runtime != published["sources"]:
            changed = [
                f
                for f in runtime.keys() | published["sources"].keys()
                if runtime.get(f) != published["sources"].get(f)
            ]
            raise ValueError(f"Working tree differs from published candidate: {sorted(changed)}")
        for name, checksum in published["driver"].items():
            path = BASE / name if name == "motion_check.py" else Path(__file__).with_name(name)
            if audit.fingerprint(path) != checksum:
                raise ValueError(f"Experiment driver changed: {name}")
    return {"study_sha256": digest(study), "batches": batches}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Local independent run directories")
    parser.add_argument("--report", type=Path, default=REPORT, help="Directory containing study.json")
    parser.add_argument(
        "--versions", type=Path, nargs="*", default=[], help="Frozen earlier workspaces or individual source files"
    )
    args = parser.parse_args()
    study = audit.read(args.report / "study.json")
    pack(args.root, args.report, study, args.versions)


if __name__ == "__main__":
    main()
