"""Check the complete X5 release manifest independently of any episode score.

With --root, also read every byte of the local layouts and required assets.
The offline path checks the archived inventory, including both robots' files.
It cannot establish simulator compatibility, task completion or policy accuracy.
"""

import argparse
from collections import Counter
import json
import lzma
from pathlib import Path
import re

from rua_dojo_inventory import (
    base,
    companions,
    data,
    inspect,
    peer_audit,
    PEER_CONFIG,
    PEER_TASKS,
    positions,
    schedule,
)
from rua_runs import line, store

if not __debug__:
    raise RuntimeError("Keep assertions enabled")

REPORT = base.REPORT / "range"


def summarize(targets, files):
    layout = {p for p, *_ in targets}
    assert len(layout) == len(targets) and layout <= files.keys()
    for key, (size, digest) in files.items():
        assert key.startswith("Assets/") and ".." not in Path(key).parts
        assert Path(key).as_posix() == key and "\\" not in key
        assert type(size) is int and size >= 0 and re.fullmatch("[0-9a-f]{64}", digest)
    assets = set(files) - layout
    assert not any(p.startswith(data.PREFIX) for p in assets)
    count = Counter(f"{seed}/{name}" for _, name, seed, _ in targets)

    def fingerprint(paths):
        return base.digest({k: files[k] for k in paths})

    return dict(
        release=data.REV,
        positions=len(layout),
        layout_bytes=sum(files[p][0] for p in layout),
        in_use_tree=len(layout),
        in_staging=0,
        verified_layouts=len(layout),
        verified_hash=fingerprint(layout),
        layout_inventory_hash=fingerprint(layout),
        required_assets=len(assets),
        asset_bytes=sum(files[p][0] for p in assets),
        asset_hash=fingerprint(assets),
        missing_assets=0,
        missing_bytes=0,
        missing_hash=fingerprint([]),
        layouts_with_assets=len(layout),
        groups={
            k: dict(expected=n, local=n, staged=0, resolved=n, with_assets=n)
            for k, n in count.items()
        },
    )


def verify(report, *, root=None, bench=None, inventory=None, pack=False):
    catalog = base.read(report / "catalog.json")
    limits = schedule(catalog, bench)
    targets = list(positions(limits, catalog["rules"]["EXPECTED_SEEDS"]))
    expected = base.read(report / "complete.json")
    assert len(targets) == 6300
    assert set(PEER_TASKS) <= limits.keys()
    components = sorted({p for k in PEER_TASKS for p in companions(k)})
    if bench:
        assert peer_audit(bench) == sorted(PEER_TASKS)
    archive = report / "required.json.xz"
    if root is not None:
        if not inventory or not inventory.is_file():
            raise ValueError("Use the local inventory of the pinned release")
        full = data.inventory(inventory)
        refs = {}
        current = inspect(root, root, targets, full, references=refs)
        assert current == expected
        used = set(refs).union(*refs.values())
        found = {p: list(full[p]) for p in sorted(used)}
        assert all(p in found for p in full if any(p.startswith(c) for c in components))
        if pack:
            assert summarize(targets, found) == expected
            with lzma.open(archive, "xb") as out:
                out.write(line(found))
    elif inventory or pack:
        raise ValueError("Supply the independent local tree as --root")
    files = json.loads(lzma.decompress(archive.read_bytes()))
    assert summarize(targets, files) == expected
    if root is not None:
        assert files == found
    first = base.read(report / "assets.json")
    assert first["release"] == data.REV
    assert all(files[p] == info for p, info in first["files"].items())
    peers = {c: sum(p.startswith(c) for p in files) for c in components}
    assert all(peers.values())
    unique = set(map(tuple, files.values()))
    summary = dict(
        benchmark=base.PINS["."],
        release=data.REV,
        second_robot_config=PEER_CONFIG,
        second_robot_files=peers,
        paths=len(files),
        distinct_payloads=len(unique),
        distinct_payload_bytes=sum(size for size, _ in unique),
        inventory_sha256=base.digest(files),
    )
    output = report / "payloads.json"
    if pack:
        store(output, summary)
    assert base.read(output) == summary
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--bench", type=Path)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--inventory", type=Path)
    ap.add_argument("--pack", action="store_true")
    result = verify(**vars(ap.parse_args()))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
