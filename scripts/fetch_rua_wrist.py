"""Optionally fetch only the exact public recording files in a wrist protocol."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
from urllib.request import Request, urlopen
import time

from rua_wrist.windows import DATASET, REVISION, URL, signature, validate


def download(folder, row):
    name = row["path"]
    if not re.fullmatch(
        r"data/RoboDojo_real/\w+/(arx_x5|piper|piper_x)/data/episode_\d{7}\.hdf5", name
    ):
        raise ValueError("Not a public wrist dataset path")
    dst = folder / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_file():
        validate(row, folder)
        return
    target = dst.with_suffix(".part")
    size = row["bytes"]
    for attempt in range(6):
        start = target.stat().st_size if target.exists() else 0
        if start >= size:
            break
        request = Request(URL + name, headers={"Range": f"bytes={start}-{size - 1}"})
        try:
            with urlopen(request, timeout=80) as r:
                expected = f"bytes {start}-{size - 1}/{size}"
                if not (
                    (r.status == 206 and r.headers.get("Content-Range") == expected)
                    or (not start and r.status == 200)
                ):
                    raise ValueError("Expected a response for the requested byte range")
                with target.open("ab") as f:
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
        except OSError:
            if attempt == 5:
                raise
            time.sleep(attempt + 1)
    if target.stat().st_size != size or signature(target) != row["sha256"]:
        raise ValueError(f"Checksum error in {name}. Keeping the partial file.")
    target.rename(dst)
    print("verified", name, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--protocol", type=Path, required=True)
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--workers", type=int, choices=range(1, 7), default=3)
    a = ap.parse_args()
    index = json.loads(a.protocol.read_bytes())["index"]
    if index["source"] != DATASET or index["revision"] != REVISION:
        raise ValueError("Unsupported data source")
    recordings = index["recordings"]
    print("files", len(recordings), "bytes", sum(r["bytes"] for r in recordings))
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        list(pool.map(lambda row: download(a.data, row), recordings))


if __name__ == "__main__":
    main()
