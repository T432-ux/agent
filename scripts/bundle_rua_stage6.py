"""Assemble a portable, local review only. No simulator, weights, or publication."""

import argparse
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from rua_six_audit.grade import REPORT, ROOT

HISTORICAL = (
    "turns",
    "requests",
    "turns-requests",
    "button-veto",
    "upright",
    "pending",
    "recall",
)


def selected():
    # Include all version-pinned RUA sources but never include working directories.
    for folder in [ROOT / "scripts", ROOT / "src"]:
        for path in folder.rglob("*"):
            if path.suffix in (".py", ".sh", ".yml") and (
                folder.name == "src"
                or path.relative_to(folder).parts[0].startswith("rua_")
                or (path.parent == folder and "rua" in path.name)
            ):
                yield path
    yield ROOT / "runs/g1_baseline_20261214/provenance.json"
    yield ROOT / "tests/test_agent_stage6.py"
    yield REPORT.parent / "stage5/requirements-replay.txt"
    for group in HISTORICAL:
        for name in ("study.json", "episodes.jsonl.xz", "outcomes.json"):
            yield REPORT.parent / "stage5" / group / name
    for path in REPORT.rglob("*"):
        if path.suffix in (".md", ".csv", ".json", ".jsonl", ".xz", ".png", ".mp4"):
            yield path


def bundle(target):
    sources = sorted(selected())
    assert len(sources) == len(set(sources))
    assert (REPORT / "RESULTS.md") in sources and (
        REPORT / "video-index.csv"
    ) in sources
    with ZipFile(target, "x", compression=ZIP_DEFLATED) as archive:
        for path in sources:
            if path.is_symlink() or not path.is_file() or path.resolve() != path:
                raise ValueError("Unexpected non-file")
            info = ZipInfo(
                path.relative_to(ROOT).as_posix(), date_time=(2026, 12, 17, 0, 0, 0)
            )
            info.compress_type = ZIP_DEFLATED
            info.external_attr = (0o100755 if path.suffix == ".sh" else 0o100644) << 16
            archive.writestr(info, path.read_bytes())
    with ZipFile(target) as archive:
        assert archive.namelist() == [p.relative_to(ROOT).as_posix() for p in sources]
        for name, path in zip(archive.namelist(), sources, strict=True):
            assert archive.read(name) == path.read_bytes()
    record = sha256(target.read_bytes()).hexdigest()
    with target.with_suffix(".zip.sha256").open("x") as out:
        print(record + "  " + target.name, file=out)
    print(len(sources), "files", target.stat().st_size, "bytes", record)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    a = parser.parse_args()
    if a.output.suffix != ".zip" or a.output.with_suffix(".zip.sha256").exists():
        parser.error("Use a new ZIP file name")
    bundle(a.output)
