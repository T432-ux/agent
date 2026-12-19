"""Install the optional browser runtime or the 28 checksummed Stage 6 video packs."""

from __future__ import annotations

import argparse
import csv
import hashlib
import os
import shutil
import tarfile
import tempfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
CACHE = ROOT / ".cache/rua-board"
STAGE = ROOT / "docs/agent-rua/stage6"
RUNTIME = "pyodide-314.0.8.tgz"
RUNTIME_SHA = "9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb"
RUNTIME_FILES = (
    "pyodide.mjs",
    "pyodide.asm.mjs",
    "pyodide.asm.wasm",
    "pyodide-lock.json",
    "python_stdlib.zip",
)
RELEASE = (
    "https://github.com/T432-ux/agent/releases/download/agent-rua-stage6-20261218/"
)


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def digest(path):
    sha = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(1 << 20), b""):
            sha.update(data)
    return sha.hexdigest()


def obtain(url, name, checksum, offline):
    dest = CACHE / name
    if dest.is_file() and digest(dest) == checksum:
        return dest
    if offline:
        raise RuntimeError(f"Missing or invalid cache: {name}")
    error = None
    for _ in range(3):
        try:
            with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
                part = Path(tmp) / "download"
                with urlopen(url, timeout=90) as resp, part.open("wb") as out:
                    shutil.copyfileobj(resp, out)
                if digest(part) != checksum:
                    raise ValueError(f"SHA-256 mismatch: {name}")
                os.replace(part, dest)
                return dest
        except (OSError, ValueError) as exc:
            error = exc
    raise RuntimeError(f"Download failed: {name}") from error


def install_python(offline):
    archive = obtain(
        "https://registry.npmjs.org/pyodide/-/" + RUNTIME, RUNTIME, RUNTIME_SHA, offline
    )
    folder = CACHE / "pyodide"
    folder.mkdir(exist_ok=True)
    with tarfile.open(archive, "r:gz") as pack:
        for name in RUNTIME_FILES:
            entry = pack.getmember("package/" + name)
            if not entry.isfile():
                raise ValueError(name)
            path = folder / name
            data = pack.extractfile(entry).read()
            if path.is_file() and path.read_bytes() == data:
                continue
            with tempfile.TemporaryDirectory(dir=CACHE) as tmp:
                part = Path(tmp) / name
                part.write_bytes(data)
                os.replace(part, path)
    print("Browser Python verified", flush=True)


def videos(offline, selected=None):
    packs = {}
    for line in (STAGE / "DOWNLOADS.sha256").read_text(encoding="utf8").splitlines():
        sha, name = line.split()
        if name.endswith("-videos.zip"):
            group = name.removesuffix("-videos.zip")
            if not selected or group in selected:
                packs[group] = (name, sha)
    if selected and set(selected) - packs.keys():
        raise ValueError("Unknown group")
    index = rows(STAGE / "video-index.csv")

    def unpack(group):
        name, sha = packs[group]
        entries = [r for r in index if r["group"] == group]
        archive = obtain(RELEASE + name, name, sha, offline)
        with zipfile.ZipFile(archive) as pack:
            for entry in entries:
                path = entry["path"]
                if Path(path).parent.as_posix() != group or not path.endswith(".mp4"):
                    raise ValueError(path)
                data = pack.read(path)
                if (
                    len(data) != int(entry["bytes"])
                    or hashlib.sha256(data).hexdigest() != entry["sha256"]
                ):
                    raise ValueError(path)
                dest = CACHE / "videos" / path
                dest.parent.mkdir(exist_ok=True, parents=True)
                if not dest.is_file() or digest(dest) != entry["sha256"]:
                    dest.write_bytes(data)
        return len(entries)

    with ThreadPoolExecutor(max_workers=4) as pool:
        count = sum(pool.map(unpack, packs))
    print(f"Verified {count} videos in {len(packs)} groups", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--videos", action="store_true", help="All Stage 6 recordings, about 360 MiB"
    )
    parser.add_argument(
        "--group", action="append", help="Only this group, e.g. clarified-held-27b"
    )
    parser.add_argument(
        "--offline", action="store_true", help="Use existing archives only"
    )
    parser.add_argument("--skip-python", action="store_true", help="Replay only")
    opts = parser.parse_args()
    CACHE.mkdir(exist_ok=True, parents=True)
    if not opts.skip_python:
        install_python(opts.offline)
    if opts.videos or opts.group:
        videos(opts.offline, opts.group)


if __name__ == "__main__":
    main()
