"""Keep fresh fluid starts distinct from the failed starts of the same layouts."""

import argparse
from collections import Counter
from copy import deepcopy
from hashlib import sha256
import json
import lzma
from pathlib import Path

import verify_rua_dojo as base
from rua_dojo.fetch_assets import PREFIX, inventory, valid
from rua_dojo_inventory import positions
from rua_fluid.protocol import code
from rua_runs import store
from verify_rua_dojo_coverage import schedule

REPORT = base.REPORT / "range/fluid"
MODULE = "85da0b0a39931eff3e54cea5ca8987c07d1c903557d87cb609b205ab85f9b3df"
TAGS = {"range-04-27b": "pour_liquid_into_cup", "range-32-27b": "pour_by_language"}


def material_counts(document):
    rows = [
        item["physics"]["particle_material"]
        for seq in document["Fluid"].values()
        for item in seq
    ]
    if not rows or any(item[k] is not None for item in rows for k in ("drag", "lift")):
        raise ValueError("Optional particle attributes cannot be dropped")
    return len(rows)


def catalog():
    rules = schedule(base.read(base.REPORT / "range/catalog.json"))
    return list(positions({k: rules[k] for k in TAGS.values()}, range(3)))


def inputs(root, staged, cache):
    files = inventory(cache)
    data = {}
    for name, *_ in catalog():
        p = root / name
        if not p.exists():
            p = staged / name
        if not valid(p, files[name]):
            raise ValueError(f"Invalid or missing fixture {name}")
        data[name] = [files[name][1], material_counts(base.read(p))]
    return dict(release=base.REV, explicit_nulls=data)


def verify_materials(records):
    assert records["release"] == base.REV
    data = records["explicit_nulls"]
    expected = {name: key for name, key, *_ in catalog()}
    assert len(data) == 300 and data.keys() == expected.keys()
    for name, (layout, n) in data.items():
        assert len(bytes.fromhex(layout)) == 32
        assert type(n) is int and n == (
            3 if expected[name] == "pour_by_language" else 1
        )
    assert sum(n for layout, n in data.values()) == 600


def select(report, names):
    study = base.read(report / "study.json")
    archive = report / base.ARCHIVE
    assert sha256(archive.read_bytes()).hexdigest() == study["sha256"]
    out = {}
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for name in study["batches"]:
            line = f.readline(256 << 20)
            if name in names:
                tag, lock, native, raw = json.loads(line)
                assert tag == name and name not in out and name in study["current"]
                out[name] = (lock, native, raw)
        assert not f.read(1)
    assert set(out) == names
    return out


def same_protocol(original, retry):
    spec = deepcopy(retry)
    extra = spec["software"]["simulator"].pop("pbd_compat")
    assert extra == dict(
        code=code(),
        module=MODULE,
        rule="Omit drag and lift only if None. Reject all other values including numeric zero.",
    )
    assert spec == original and spec["sources"] == base.files()
    assert (
        spec["seed"] == 0
        and spec["profile"] == "27b"
        and spec["engine"] == "compat-6.0.1"
    )


def compare(report, primary, records):
    verify_materials(records)
    before = select(primary, set(TAGS))
    after = select(report, {k + "-pbd" for k in TAGS})
    assert len(base.read(report / "study.json")["batches"]) == 2
    preserved = base.read(report / "summary.json")
    assert preserved["study"] == base.digest(base.read(report / "study.json"))
    assert preserved["runs"].keys() == after.keys()
    summary = Counter()
    for k, task in TAGS.items():
        old, result, missing = before[k]
        new, current, rows = after[k + "-pbd"]
        p = new["protocol"]
        same_protocol(old["protocol"], p)
        assert old["when"] < new["when"]
        assert p["task"] == task and p["layouts"] == [
            records["explicit_nulls"][PREFIX + "0/" + task + "_0.json"][0]
        ]
        assert not missing
        initial = base.grade(old["protocol"], result, missing)
        assert not initial["aligned"] and len(result["details"]) == 1
        original = base.check_result(result)[0]
        assert not original["success"] and "drag" in original["error"]
        v = base.grade(p, current, rows)
        assert (
            v["aligned"]
            and len(rows) == 1
            and "error" not in base.check_result(current)[0]
        )
        assert dict(registration=base.digest(new), **v) == preserved["runs"][k + "-pbd"]
        attempt = v["attempts"][0]
        assert attempt["snapshots"] >= 1
        summary.update(
            starts=1,
            success=int(attempt["native"]),
            actions=attempt["steps"],
            abstained=int(attempt["proposal"] == "X"),
        )
    return dict(summary)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--primary", type=Path, default=base.REPORT)
    ap.add_argument("--write", action="store_true")
    for k in ("root", "staged", "inventory"):
        ap.add_argument("--" + k, type=Path)
    a = ap.parse_args()
    path = a.report / "materials.json"
    if any([a.root, a.staged, a.inventory, a.write]):
        if not a.root or not a.staged or not a.inventory or not a.inventory.is_file():
            ap.error("Material audit requires local roots and the pinned inventory")
        checked = inputs(a.root, a.staged, a.inventory)
        verify_materials(checked)
        if a.write:
            store(path, checked)
        assert base.read(path) == checked
    print(
        "300 verified layout records, 600 pairs of empty fields.",
        compare(a.report, a.primary, base.read(path)),
    )


if __name__ == "__main__":
    main()
