"""Verify a pristine archive, then compare the two actual role resolvers on identical fixtures."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
CURRENT = HERE.parents[1]
sys.path[:0] = [str(CURRENT), str(CURRENT / "src")]
from scripts.benchmark_role_binding import scenes

WORKER = """
import json, sys
from gpt_g1.agent_backend import MockBackend
from gpt_g1 import agent_policy as policy
from gpt_g1.agent_contracts import AgentError
world = MockBackend().observe().to_dict()
for key in ("observation_id", "captured_monotonic_s", "captured_at", "source_sequence"):
    del world[key]
answers = []
for case in json.load(sys.stdin):
    obs = dict(world, entities=case['entities'], observation_id='obs_check', validation_scope='simulation_only')
    intent = getattr(policy,'demo_intent', policy.bread_demo_intent)()
    if case["explicit"]:
        intent.update(object_id=case["expected"][0],target_id=case["expected"][1])
    try:
        result = policy.resolve_intent(intent,obs)
    except AgentError as exc:
        answers.append(exc.code)
    else:
        answers.append([result["object_id"],result["target_id"]])
print(json.dumps(dict(world=world,answers=answers)))
"""


def fingerprint(path):
    return sha256(os.readlink(path).encode() if path.is_symlink() else path.read_bytes()).hexdigest()


def verify_archive(archive, original):
    checksum = sha256()
    with archive.open("rb") as source:
        while buf := source.read(2**20):
            checksum.update(buf)
    with ZipFile(archive) as z:
        revision = z.comment.decode().strip()
        items = {
            "/".join(f.filename.split("/")[1:]): sha256(z.read(f)).hexdigest()
            for f in z.infolist()
            if not f.is_dir()
        }
    actual = {
        p.relative_to(original).as_posix(): fingerprint(p)
        for p in original.rglob("*")
        if p.is_file() or p.is_symlink()
    }
    if actual != items:
        raise RuntimeError(
            "Working copy does not match archive: "
            + str([k for k in items.keys() | actual.keys() if items.get(k) != actual.get(k)][:8])
        )
    return dict(
        zip_name=archive.name,
        revision=revision,
        zip_sha256=checksum.hexdigest(),
        checked_files=len(items),
        unexpected_files=0,
    ), items


def compare_policy(source, fixtures):
    proc = subprocess.run(
        [sys.executable, "-B", "-c", WORKER],
        env=dict(os.environ, PYTHONPATH="src:vendor/python", PYTHONDONTWRITEBYTECODE="1"),
        cwd=source,
        text=True,
        input=json.dumps(fixtures),
        capture_output=True,
        check=True,
    )
    record = json.loads(proc.stdout)
    results = defaultdict(Counter)
    assert len(fixtures) == len(record["answers"])
    for case, answer in zip(fixtures, record["answers"]):
        outcome = (
            ("bound_correctly" if answer == case["expected"] else "unexpected_binding")
            if isinstance(answer, list)
            else answer
        )
        results[case["name"]][outcome] += 1
    return record["world"], results


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--original", type=Path, required=True)
    args = parser.parse_args()
    base, items = verify_archive(args.archive, args.original)
    rng = random.Random(42)
    fixtures = []
    for i in range(20):
        for label, scene, _, expected in scenes(rng):
            if label not in ("original_ids", "renamed", "two_objects", "two_targets", "missing_target"):
                continue
            for explicit in (False, True) if expected else (False,):
                fixtures.append(
                    dict(
                        name=label + ("_explicit" if explicit else "_default"),
                        explicit=explicit,
                        entities=scene["entities"],
                        expected=list(expected) if expected else None,
                    )
                )
    old, baseline = compare_policy(args.original, fixtures)
    updated, current = compare_policy(CURRENT, fixtures)
    added_labels = {
        row["entity_id"]: row.pop("aliases") for row in updated["entities"] if row.get("aliases")
    }
    assert old == updated, (old, updated)
    assert current["renamed_default"] == {"bound_correctly": 20}
    for label in ("two_objects", "two_targets", "missing_target"):
        assert current[label + "_default"] == {"ambiguous_intent": 20}
    for row in (baseline, current):
        for label in ("original_ids_explicit", "original_ids_default", "renamed_explicit"):
            assert row[label] == {"bound_correctly": 20}
    py_roots = ("src/gpt_g1/", "scripts/", "tests/", "integrations/RPent/")
    reference = {k: v for k, v in items.items() if k.startswith(py_roots) and k.endswith(".py")}
    local = {
        f.relative_to(CURRENT).as_posix(): fingerprint(f)
        for prefix in py_roots
        for f in (CURRENT / prefix).rglob("*.py")
        if ".venv" not in f.parts and "__pycache__" not in f.parts
    }
    changes = {
        k: {"before": reference.get(k), "after": local.get(k)}
        for k in sorted(reference.keys() | local.keys())
        if reference.get(k) != local.get(k)
    }
    native = "src/gpt_g1/g1_skill.py"
    report = dict(
        scope="policy_binding_only",
        seed=42,
        model_requests=0,
        executions=0,
        original_archive=base,
        identical_default_geometry_and_state=old,
        added_text_labels=added_labels,
        original=baseline,
        current=current,
        source_roots=py_roots,
        modified_python=changes,
        native_skill_identical=reference[native] == local[native],
    )
    (HERE / "binding.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )
    print(base)
    print("Renamed IDs", baseline["renamed_default"], current["renamed_default"])
    print("Changed Python files", len(changes), "native skill equal", report["native_skill_identical"])


if __name__ == "__main__":
    main()
