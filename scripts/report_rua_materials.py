"""Map renderer errors to installed materials. Report image differences separately."""

import argparse
from collections import Counter
import csv
from hashlib import sha256
from pathlib import Path
import re

from report_rua_stage6 import labels, ledger
from rua_restored.materials import PREFIX, check, template
from verify_rua_stage6 import load, REPORT

BEFORE = "precontact-clutter-27b"
AFTER = "restored-clutter-27b"


def logs(root, tag, data):
    parts = [root / (tag + ".log")]
    if "resumed" in data:
        parts.append(root / ("resumed-" + tag) / (tag + ".log"))
    if "interruption" in data:
        parts.append(root / "restart" / (tag + ".log"))
    return parts


def diagnose(raw, bench):
    for tag in labels():
        data, results = load(tag)
        p = data["study"]["protocol"]
        text = "\n".join(f.read_text(errors="replace") for f in logs(raw, tag, data))
        missing = set(
            re.findall(r"Unable to find SdrShaderNode[^\n]+<([^<>]+)><mdl>", text)
        )
        imports = set(
            re.findall(
                r"Assets/Material/(material_\d+)/[^/\n]+\.mdl\(\d+,\d+\): C120 could not find module '\.\.::Templates::OmniUber_Automotive'",
                text,
            )
        )
        identified, targets = set(), set()
        for i, key in enumerate(p["layouts"]):
            name = PREFIX + f"{p['seed']}/{p['task']}_{i}.json"
            refs = check(bench, name, key)
            if tag == AFTER:
                assert p["material_references"][i] == refs
            row = dict(
                group=tag,
                task=p["task"],
                seed=p["seed"],
                layout=i,
                layout_sha256=key,
                template_pinned=int("material_template" in p),
            )
            for area, descriptor in refs.items():
                material = descriptor["material"]
                names = {
                    f.stem for f in (bench / "Assets/Material" / material).glob("*.mdl")
                }
                lost = names & missing
                row[area] = material
                row[area + "_imports_template"] = int(bool(descriptor["modules"]))
                row[area + "_missing_module"] = int(material in imports)
                row[area + "_missing_shader"] = "|".join(sorted(lost))
                identified.update(lost)
                targets.add(material)
            yield row
        assert imports <= targets and missing <= identified, (
            tag,
            missing - identified,
            imports - targets,
        )


def reports():
    with (REPORT / "rendering.csv").open() as f:
        rows = list(csv.DictReader(f))
    index = {(r["group"], int(r["layout"])): r for r in rows}
    assert len(rows) == len(index)
    count = Counter()
    for tag in labels():
        data, _ = load(tag)
        p = data["study"]["protocol"]
        if tag == AFTER:
            assert p["material_template"] == template()
        for i, key in enumerate(p["layouts"]):
            row = index.pop((tag, i))
            assert (row["task"], int(row["seed"]), row["layout_sha256"]) == (
                p["task"],
                p["seed"],
                key,
            )
            assert int(row["template_pinned"]) == int("material_template" in p)
            for part in ("table", "ground"):
                if row[part + "_missing_shader"]:
                    count[part, "shader"] += 1
                if int(row[part + "_missing_module"]):
                    assert int(row[part + "_imports_template"])
                    count[part, "module"] += 1
                if tag == AFTER:
                    spec = p["material_references"][i][part]
                    assert row[part] == spec["material"]
                    assert int(row[part + "_imports_template"]) == int(
                        bool(spec["modules"])
                    )
    assert not index
    print("Recorded material associations", dict(count))


def frames(local, write):
    import cv2
    import numpy as np
    from probe_rua_precontact import picture, pixels

    cv2.setNumThreads(1)
    earlier, first = load(BEFORE)
    final, second = load(AFTER)
    a, b = [x["study"]["protocol"] for x in (earlier, final)]
    for k in (
        "adapter",
        "task",
        "task_hash",
        "seed",
        "gpu",
        "endpoint",
        "engine",
        "repos",
        "assets",
    ):
        assert a[k] == b[k]
    assert a["sources"].items() <= b["sources"].items()
    assert a["layouts"] == b["layouts"][:7] and len(b["layouts"]) == 10
    assert set(b["sources"]) - set(a["sources"]) and all(
        k.startswith("scripts/rua_restored/")
        for k in set(b["sources"]) - set(a["sources"])
    )
    for i in range(10):
        views = []
        # Prefer the pre-contact survey pose. A refusal before survey only has reset images.
        samples = [
            data["policy"][i] for data in (earlier, final) if i < len(data["policy"])
        ]
        tick = 28 if all(len(seq) > 28 and seq[28]["saved"] for seq in samples) else 0
        record = dict(
            layout=i, seen=int(i < 7), tick=tick, layout_sha256=b["layouts"][i]
        )
        for label, data, scores in (
            ("before", earlier, first),
            ("restored", final, second),
        ):
            if i >= len(data["policy"]):
                continue
            row = data["policy"][i][tick]
            assert row["tick"] == tick and row["saved"]
            camera = "cam_head"
            name = f"material-{i:02d}-{label}"
            dst = REPORT / "views" / (name + ".png")
            if local:
                raw = pixels(local, data["label"], i, row, camera)
                if write and not dst.exists():
                    ok, buf = cv2.imencode(".png", raw[:, :, ::-1])
                    assert ok
                    with dst.open("xb") as f:
                        f.write(buf.tobytes())
            rgb = picture(name)
            assert sha256(rgb.tobytes()).hexdigest() == row["images"][camera]
            views.append(rgb.astype(np.int16))
            record[label + "_sha256"] = row["images"][camera]
            record[label + "_native"] = int(scores[i]["native"])
            record[label + "_reason"] = scores[i]["reason"]
        if len(views) == 2:
            delta = np.abs(views[0] - views[1])
            record["mean_absolute_delta"] = round(float(delta.mean()), 4)
            record["percent_over_32"] = round(
                100 * float((delta.max(2) > 32).mean()), 4
            )
        yield record


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertion checks required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", type=Path)
    parser.add_argument("--bench", type=Path)
    parser.add_argument("--cameras", type=Path)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    if bool(a.raw) != bool(a.bench) or (a.write and not (a.raw and a.cameras)):
        parser.error("Use --raw and --bench together. Rebuilding also needs --cameras.")
    if a.raw:
        ledger("rendering.csv", list(diagnose(a.raw, a.bench)), a.write)
    reports()
    ledger("material-pairs.csv", list(frames(a.cameras, a.write)), a.write)
