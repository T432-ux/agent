"""Verify the Agent-RUA handoff offline, without writing to the checkout.

Uses Python 3.10+ with sqlite3 and lzma. Replays the frozen synthetic evidence
with its existing audit.py. Does not start a model, simulator or robot service.
"""

import json
import subprocess
import sys
import tarfile
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
BATCH = Path("runs/g1_baseline_20261214")
SOURCE = ROOT / BATCH
REPORTS = ("decisions", "transfer", "retest", "paired", "height", "always", "latest", "triple")


def checked(path, digest):
    data = path.read_bytes()
    # Restore only verified text from a Git checkout with newline conversion.
    if sha256(data).hexdigest() != digest:
        data = data.replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"Different from the frozen baseline: {path.relative_to(ROOT)}")
    return data


def extract_records(work):
    archive = SOURCE / "replay.tar.xz"
    expected = (SOURCE / "replay.tar.xz.sha256").read_text(encoding="ascii").split()[0]
    if sha256(archive.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Checksum mismatch for {archive.name}")
    with tarfile.open(archive, "r:xz") as bundle:
        for item in bundle:
            path = (work / item.name).resolve()
            if (
                not item.isfile()
                or not path.is_relative_to(work / BATCH)
                or path.suffix not in {".json", ".sqlite3", ".png"}
            ):
                raise ValueError(f"Unexpected replay entry: {item.name}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with bundle.extractfile(item) as src, path.open("xb") as dest:
                dest.write(src.read())


def prepare(work):
    provenance = json.loads((SOURCE / "provenance.json").read_bytes())
    runtime = provenance["runtime"]
    scenes = provenance["scenes"]
    inputs = runtime.copy()
    for folder in (Path("config"), Path("docs/examples"), BATCH, BATCH / "paired_scenes"):
        for file in (ROOT / folder).glob("*.json"):
            if file.name in scenes:
                inputs[file.relative_to(ROOT).as_posix()] = scenes[file.name]
    if len(runtime) != 62 or len(inputs) != len(runtime) + len(scenes):
        raise ValueError("The recorded runtime or synthetic scenes are incomplete")
    for rel, digest in inputs.items():
        destination = (work / rel).resolve()
        if not destination.is_relative_to(work):
            raise ValueError(f"Unexpected path in provenance: {rel}")
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(checked(ROOT / rel, digest))

    extract_records(work)
    # Some examples linked by the report live in Git alongside the archive.
    for rel in (
        Path("scripts/render_harness_report.py"),
        Path("scripts/harness_report.html"),
        BATCH / "audit.py",
        BATCH / "motion_check.py",
        BATCH / "paired_cases.py",
        BATCH / "compare_original.py",
        BATCH / "paired_preflight.json",
        BATCH / "triple_preflight.json",
    ):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_bytes((ROOT / rel).read_bytes())
    for batch in (work / BATCH).iterdir():
        if not (batch / "manifest.json").is_file():
            continue
        for pattern in (
            "comparison.json",
            "*/g1_metrics.json",
            "*/transcript_g1_task.json",
            "*/*/transcript_g1_task.json",
        ):
            for file in (SOURCE / batch.name).glob(pattern):
                dest = work / file.relative_to(ROOT)
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(file.read_bytes())


def read(file):
    if file.suffix == ".json":
        return json.loads(file.read_bytes())
    return file.read_text(encoding="utf8")


def main():
    with TemporaryDirectory(prefix="rua-") as folder:
        work = Path(folder).resolve()
        prepare(work)
        output = work / "review"
        subprocess.run(
            [sys.executable, "-B", "-E", "-S", str(work / BATCH / "audit.py"), "--output", str(output)],
            cwd=work,
            check=True,
        )
        names = {"summary.json"} | {k + ext for k in REPORTS for ext in (".json", ".html")}
        if {p.name for p in output.iterdir()} != names:
            raise ValueError("Unexpected set of audit outputs")
        for name in sorted(names):
            if read(output / name) != read(SOURCE / name):
                raise ValueError(f"Replay differs from the published result: {name}")
        report = json.loads((output / "summary.json").read_bytes())
        for key in ("latest", "triple"):
            s = report[key]["overall"]
            print(
                f"{key}: {s['positive_pass']}/{s['positive_n']} tasks, "
                f"{s['stop_pass']}/{s['negative_n']} stops, {s['requests']['total']} requests"
            )
        print(f"Verified {len(names)} historical outputs. No new inference or hardware execution.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Handoff check failed: {exc}") from exc
