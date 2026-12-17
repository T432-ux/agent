"""Append only missing simulation cases. Keep evidence from interrupted attempts."""

from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path


def source():
    return {"scripts/rua_runs.py": sha256(Path(__file__).read_bytes()).hexdigest()}


def line(value):
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        + "\n"
    ).encode()


def store(file, value):
    with file.open("xb") as stream:
        stream.write(line(value))


def begin(root, manifest, resume):
    """No re-run or overwriting a complete case, even after a process interruption."""
    if not resume:
        root.mkdir(parents=True)
        store(root / "manifest.json", manifest)
        return 0
    if line(json.loads((root / "manifest.json").read_bytes())) != line(manifest):
        raise ValueError("Resuming requires an unchanged manifest, including sources")
    multi = "tasks" in manifest
    length = len(manifest["tasks" if multi else "cases"])
    files = ("public.json", "trace.json", "judge.json") if multi else ("record.json",)
    hashes = []
    incomplete = {}
    for i in range(length):
        folder = root / f"{i:03}"
        if not folder.exists():
            continue
        if len(hashes) != i:
            raise ValueError("Only an uninterrupted prefix can be reused")
        paths = [folder / f for f in files]
        if all(p.is_file() for p in paths):
            contents = [json.loads(p.read_bytes()) for p in paths]
            hashes.append(sha256(line(contents if multi else contents[0])).hexdigest())
        else:
            incomplete = {
                str(p.relative_to(folder)): sha256(p.read_bytes()).hexdigest()
                for p in sorted(folder.rglob("*"))
                if p.is_file()
            }
    k = len(hashes)
    if k == length:
        raise ValueError("This batch is already complete")
    attempts = sorted(root.glob("resume-*.json"))
    for p in attempts:
        previous = json.loads(p.read_bytes())["previous"]
        if previous != hashes[: len(previous)]:
            raise ValueError("The original prefix was modified")
    tag = f"{len(attempts):03}-{k:03}"
    partial = root / f"{k:03}"
    target = root / f"partial-{tag}"
    if partial.exists():
        if target.exists():
            raise FileExistsError(target)
        partial.rename(target)
    store(
        root / f"resume-{tag}.json",
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            previous=hashes,
            missing=list(range(k, length)),
            partial=incomplete,
        ),
    )
    return k


def restarts(directory):
    items = []
    for p in sorted(directory.glob("resume-*.json")):
        obj = json.loads(p.read_bytes())
        if "partial" in obj:
            folder = p.parent / p.stem.replace("resume-", "partial-", 1)
            files = {
                str(f.relative_to(folder)): sha256(f.read_bytes()).hexdigest()
                for f in folder.rglob("*")
                if f.is_file()
            }
            if files != obj["partial"]:
                raise ValueError("Partial evidence changed")
        items.append(obj)
    return sorted(items, key=lambda item: len(item["previous"]))
