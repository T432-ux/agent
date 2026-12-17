"""Compare saved frames from a shared RoboDojo *development* layout.

Use only for a renderer diagnostic. A shared phase does not imply
identical poses or images. This adds no sample to a task score.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path

import numpy as np

from verify_rua_dojo import CAMERAS, check_episode, read


def take(root, tag, layout):
    folder = root / tag
    plan = folder / "protocol.json"
    if not plan.exists():
        plan = root / f"{tag}-protocol.json"
    p = read(plan)["protocol"]
    if layout not in p["development_ids"]:
        raise ValueError("Only compare a shared development layout")
    key = {k: p[k] for k in ("seed", "task", "task_hash", "engine", "env", "control")}
    key.update(index=layout, layout=p["layouts"][layout])
    d = folder / f"{layout:03d}"
    rows = [json.loads(line) for line in (d / "policy.jsonl").read_bytes().splitlines()]
    check_episode(rows)
    key.update(instruction=rows[0]["instruction"])
    commands = [ev for r in rows for ev in r["events"] if ev["event"] == "program"]
    steps = [r["phase"] for r in rows]
    return (
        key,
        dict(
            profile=p["profile"],
            local_materials="local_materials" in p["software"]["simulator"],
            steps=len(rows),
            program=commands,
            first=rows[0]["images"],
        ),
        steps,
        {r["tick"]: (d, r) for r in rows if r["saved"]},
    )


def pixels(saved):
    d, row = saved
    with np.load(d / f"rgb-{row['tick']:04d}.npz", allow_pickle=False) as f:
        if set(f.files) != CAMERAS:
            raise ValueError("Camera set differs")
        images = {key: np.ascontiguousarray(f[key]) for key in sorted(CAMERAS)}
    for key, rgb in images.items():
        if (
            rgb.ndim != 3
            or rgb.shape[-1] != 3
            or rgb.dtype != np.uint8
            or sha256(rgb).hexdigest() != row["images"][key]
        ):
            raise ValueError("Frame differs from policy record")
    return images


def compare(root, tags, layout):
    if len(set(tags)) != len(tags) or len(tags) < 2:
        raise ValueError("Supply at least two distinct labels")
    data = [take(root, label, layout) for label in tags]
    key, _, trajectory, _ = data[0]
    if any(k != key for k, *_ in data):
        raise ValueError("Mismatched scene or instructions")
    times = sorted(set.intersection(*(set(sample) for *_, sample in data)))
    if not times or times[0] != 0:
        raise ValueError("Missing first observation")
    result = {}
    for label, (_, meta, steps, saved) in zip(tags, data):
        result[label] = dict(
            meta, same_phases=steps == trajectory, saved=len(saved), frames=[]
        )
    for t in times:
        ref = pixels(data[0][-1][t])
        for j, label in enumerate(tags):
            img = pixels(data[j][-1][t]) if j else ref
            frame = {}
            for name, rgb in img.items():
                if ref[name].shape != rgb.shape:
                    raise ValueError("Camera resolution differs")
                diff = np.abs(rgb.astype(np.int16) - ref[name])
                frame[name] = dict(
                    rgb_mean=round(float(rgb.mean()), 5),
                    mae=round(float(diff.mean()), 5),
                    max=int(diff.max()),
                    pixels_above_8=int((diff.max(axis=-1) > 8).sum()),
                    pixels=rgb.shape[0] * rgb.shape[1],
                )
            result[label]["frames"].append(frame)
    return dict(scene=key, common_ticks=times, reference=tags[0], runs=result)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--layout", type=int, default=0)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("labels", nargs="+")
    a = parser.parse_args()
    data = compare(a.root, a.labels, a.layout)
    if a.write:
        with a.report.open("x") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
    elif read(a.report) != data:
        raise ValueError("Rendering comparison has changed")
    for label, r in data["runs"].items():
        v = [frame["cam_head"]["mae"] for frame in r["frames"]]
        print(label, r["steps"], r["same_phases"], len(v), min(v), max(v))


if __name__ == "__main__":
    main()
