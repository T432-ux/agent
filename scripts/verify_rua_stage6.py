"""Check the local camera replay or independently rescore compact stage-six evidence."""

import argparse
from hashlib import sha256
import json
import lzma
from pathlib import Path
import re

from rua_dojo.protocol import digest, read
from rua_six_audit.grade import REPORT, capture, grade


def encode(value):
    return (
        json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        + "\n"
    ).encode()


def publish(data, results, *, root=REPORT):
    label = data["label"]
    folder = root / label
    payload = lzma.compress(encode(data), preset=5)
    outcomes = encode(results)
    study = encode(
        dict(
            group=label,
            protocol=digest(data["study"]["protocol"]),
            sha256=sha256(payload).hexdigest(),
            outcomes=sha256(outcomes).hexdigest(),
        )
    )
    for blob in (encode(data), outcomes):
        if any(x in blob for x in (b"/home/", b"/root/", b"Bearer ", b"/tmp/")):
            raise ValueError("Machine-specific payload")
    folder.mkdir(exist_ok=True)
    for file, content in (
        ("episodes.jsonl.xz", payload),
        ("outcomes.json", outcomes),
        ("study.json", study),
    ):
        path = folder / file
        if path.exists():
            assert path.read_bytes() == content
        else:
            with path.open("xb") as f:
                f.write(content)


def load(label, *, root=REPORT):
    assert re.fullmatch(r"[a-z0-9-]+", label)
    folder = root / label
    spec = read(folder / "study.json")
    payload = (folder / "episodes.jsonl.xz").read_bytes()
    outcomes = (folder / "outcomes.json").read_bytes()
    assert spec["group"] == label and spec["sha256"] == sha256(payload).hexdigest()
    assert spec["outcomes"] == sha256(outcomes).hexdigest()
    data = json.loads(lzma.decompress(payload))
    assert (
        data["label"] == label and digest(data["study"]["protocol"]) == spec["protocol"]
    )
    results = grade(data)
    assert json.loads(outcomes) == results
    return data, results


def portable(data, results, root):
    """Reproduce every command using only exported public frames and checked receipts."""
    base = root / "restart" if "interruption" in data else root
    if grade(data, base) != results:
        raise ValueError("Different result with the portable images")
    return sum(
        1
        for part in [data, data.get("interruption", {})]
        for rows in part.get("policy", [])
        for row in rows
        if row["saved"]
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inspect", required=True)
    parser.add_argument("--local", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument(
        "--cameras", type=Path, help="Extracted public camera archives, offline only"
    )
    parser.add_argument("--replay", action="store_true")
    parser.add_argument("--archive", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Assertions are required")
    if args.cameras is not None and (
        args.local or args.bench or args.replay or args.archive
    ):
        parser.error("--cameras only replays an archived study")
    if args.local:
        if not args.bench or (args.archive and not args.replay):
            parser.error("Use --bench for local data and --replay before archiving")
        data = capture(args.local, args.bench, args.inspect)
        results = grade(data, args.local if args.replay else None)
        if args.archive:
            publish(data, results)
            assert load(args.inspect) == (data, results)
    elif args.replay or args.archive or args.bench:
        parser.error("Local RGB required for replay and publication")
    else:
        data, results = load(args.inspect)
        if args.cameras is not None:
            print("portable RGB frames", portable(data, results, args.cameras))
    print(
        args.inspect,
        digest(data["study"]["protocol"]),
        len(data["policy"]),
        "segments",
        sum(map(len, data["policy"])),
        "observations",
    )
    for result in results:
        print(
            result["layout"],
            *result["key"],
            result["terminal"],
            result["passed"],
            "rescues attempted",
            result["retries"],
            result["reason"] or result["violations"],
        )
    for key in ("physical", "passed", "claim", "native"):
        print(key, sum(r[key] for r in results), "/", len(results))


if __name__ == "__main__":
    main()
