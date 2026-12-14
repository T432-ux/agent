"""Build an offline overlay on top of the verified original project. No models or CLI logs."""

from __future__ import annotations
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXTRA = [
    "README.md",
    "config/mock_scene.json",
    "config/robot.json",
    "docs/FAST_RUA.md",
    "docs/examples/visual_tabletop.json",
    "docs/examples/visual_motion.json",
    "docs/examples/generic_scene.json",
    "integrations/RPent/robots/g1/README.md",
    "scripts/harness_report.html",
]
PROOF = [
    "frozen",
    "frozen_transfer",
    "guarded",
    "guarded_transfer",
    "motion05",
    "unseen02",
    "free01",
    "motion07",
    "unseen07",
    "free07",
    "transfer01",
    "transfer04",
    "paired01",
    "paired02",
    "motion08",
    "unseen08",
    "free08",
    "transfer08",
    "paired08",
    "triple01",
    "motion09",
    "unseen09",
    "free09",
    "transfer09",
    "paired09",
]


def entries():
    data = json.loads((HERE / "binding.json").read_bytes())
    for name, row in data["modified_python"].items():
        f = ROOT / name
        if not row["after"] or sha256(f.read_bytes()).hexdigest() != row["after"]:
            raise RuntimeError(f"Changed source since binding audit: {name}")
        yield f
    for name in EXTRA:
        yield ROOT / name
    for name in (
        "RESULTS.md",
        "audit.py",
        "compare_original.py",
        "verify_binding.py",
        "pack_local.py",
        "motion_check.py",
        "paired_cases.py",
        "summary.json",
        "validation.json",
        "binding.json",
        "provenance.json",
        "plane_final.json",
        "paired_preflight.json",
        "triple_preflight.json",
        "free_motion.json",
        "shifted_motion.json",
        "transfer_motion.json",
        "unseen_motion.json",
    ):
        yield HERE / name
    for report in ("decisions", "transfer", "retest", "paired", "height", "always", "latest", "triple"):
        for suffix in (".json", ".html"):
            yield HERE / (report + suffix)
    for group in ("paired", "triple"):
        cases = json.loads((HERE / (group + "_preflight.json")).read_bytes())["images"]
        for case in cases:
            yield HERE / "paired_scenes" / (case + ".json")
    for folder in PROOF:
        path = HERE / folder
        yield path / "manifest.json"
        if folder.startswith(("guarded", "frozen")):
            yield path / "comparison.json"
        else:
            for name in ("checks.json", "goals.json", "evaluation.json"):
                yield path / name
            if (path / "snapshot.json").is_file():
                yield path / "snapshot.json"
        for pattern in (
            "*/g1_metrics.json",
            "*/g1_trace.json",
            "*/metrics/g1_metrics_*.json",
            "*/transcript_g1_task.json",
            "*/exec_*.json",
            "*/observation.json/*.json",
            "*/executor/runtime.sqlite3",
            "*/executor/views/*_labels.png",
            "*/*/transcript_g1_task.json",
            "*/*/wire.json",
            "*/*/exec_*.json",
            "*/*/observation.json/*.json",
        ):
            yield from path.glob(pattern)
    for folder in ("matched", "conditioned", "repeat", "heldout"):
        yield HERE / folder / "comparison.json"
    for folder in (
        "motion01",
        "motion02",
        "motion03",
        "motion04",
        "unseen01",
        "transfer02",
        "transfer03",
        "motion06",
        "unseen06",
        "free06",
    ):
        yield HERE / folder / "checks.json"
    prior = HERE.parent / "g1_visual_agent_20261213"
    for name in (
        "RESULTS.md",
        "trial_index.csv",
        "provenance.json",
        "build_index.py",
        "verify_plane.py",
        "plane_regression.json",
        "tool_menus.json",
        "transport_check.json",
        "strict_12041/goals.json",
        "strict_12041/three_00/described/g1_metrics.json",
        "strict_12041/three_00/described/transcript_g1_task.json",
        "choice_15383/unique_with_other_01/described/transcript_g1_task.json",
        "choice_note_13217/ambiguous_target_01/described/transcript_g1_task.json",
        "zh_15413/ambiguous_02_0/described/transcript_g1_task.json",
        "zh_15413/ambiguous_03_0/described/transcript_g1_task.json",
    ):
        yield prior / name
    yield from prior.glob("*/audit.json")
    for name in (
        "VALIDATION.md",
        "harness-report.html",
        "decision_trials/comparison.json",
        "decision_trials/goal_evaluation.json",
        "perception.json",
        "rgbd_tools.json",
        "role_binding.json",
        "selection_trials/comparison.json",
        "selection_trials/goals.json",
        "selection_trials/selection_scene.json",
        "verified_summary.json",
    ):
        yield HERE.parent / "harness_offline_20261212" / name


def build():
    binding = json.loads((HERE / "binding.json").read_bytes())
    audit = json.loads((HERE / "summary.json").read_bytes())
    snapshot = json.loads((HERE / "provenance.json").read_bytes())["runtime"]
    if not audit["same_runtime_as_triple"] or audit["latest_snapshot"] != snapshot:
        raise RuntimeError("The final regression and depth trials must share the documented runtime.")
    for name, digest in snapshot.items():
        if sha256((ROOT / name).read_bytes()).hexdigest() != digest:
            raise RuntimeError(f"Runtime changed after evaluation: {name}")
    files = sorted(set(entries()))
    manifest = dict(
        base=binding["original_archive"],
        mode="overlay_for_clean_base",
        source_files=len(binding["modified_python"]) + len(EXTRA),
        sha256={},
    )
    for path in files:
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(ROOT):
            raise ValueError(path)
        manifest["sha256"][path.relative_to(ROOT).as_posix()] = sha256(path.read_bytes()).hexdigest()
    meta = HERE / "overlay_manifest.json"
    meta.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    target = HERE / "agent-rua-local-changes.zip"
    tmp = target.with_suffix(".zip.building")
    with ZipFile(tmp, "x", compression=ZIP_DEFLATED) as z:
        for path in sorted([*files, meta]):
            entry = ZipInfo(path.relative_to(ROOT).as_posix(), date_time=(2026, 12, 14, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, path.read_bytes(), compress_type=ZIP_DEFLATED, compresslevel=6)
    with ZipFile(tmp) as z:
        if z.testzip() is not None or len(z.infolist()) != len(files) + 1:
            raise ValueError("Archive integrity failure")
        for name, digest in manifest["sha256"].items():
            if sha256(z.read(name)).hexdigest() != digest:
                raise ValueError(name)
    tmp.replace(target)
    digest = sha256(target.read_bytes()).hexdigest()
    target.with_suffix(".zip.sha256").write_text(digest + "  " + target.name + "\n", encoding="ascii")
    print(
        manifest["source_files"],
        "project files,",
        len(files),
        "files including evidence,",
        target.stat().st_size,
        "bytes",
        digest,
    )


if __name__ == "__main__":
    build()
