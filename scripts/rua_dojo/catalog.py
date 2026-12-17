"""Local asset preflight for the pinned official task inventory. No policy or rendering."""

import argparse
import ast
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rua_dojo.fetch_assets import PREFIX, REV, required, valid  # noqa:E402
from rua_dojo.protocol import PINS, read, check_repos, digest  # noqa:E402
from rua_kit_cache.materials import ASSETS, BASE  # noqa:E402

CONTROL = "scripts/internal/summarize_result.py"


def roster(source):
    """Read constants only. Never start the summarizer or touch leaderboard files."""
    tree = ast.parse(source)
    wanted = {
        "DIMENSIONS",
        "STANDALONE_EPISODES",
        "PAIRED_HALF_EPISODES",
        "EXPECTED_SEEDS",
    }
    names = {}
    for x in tree.body:
        if (
            isinstance(x, ast.Assign)
            and len(x.targets) == 1
            and isinstance(x.targets[0], ast.Name)
        ):
            k = x.targets[0].id
            if k in wanted:
                names[k] = ast.literal_eval(x.value)
    if set(names) != wanted:
        raise ValueError("Missing task dimension or evaluation budget")
    groups = names["DIMENSIONS"]
    if (
        len(groups) != 5
        or len(groups["Generalization"]) != 12
        or names["EXPECTED_SEEDS"] != [0, 1, 2]
        or names["STANDALONE_EPISODES"] != 50
        or names["PAIRED_HALF_EPISODES"] != 25
    ):
        raise ValueError("Unexpected evaluation schedule")
    labels = [item for v in groups.values() for item in v]
    if len(labels) != 42 or len(set(labels)) != len(labels):
        raise ValueError("Nonunique task roster")
    return names


def references(root, files):
    """Read the dependency names from each USD layer without creating a stage."""
    from pxr import Usd, UsdUtils

    data = {}
    for name in sorted(files):
        suffixes = {".usd", ".usda", ".usdc"}
        layer = str(root / name)
        if Path(name).suffix.lower() == ".usdz":
            with ZipFile(layer) as bundle:
                layers = [
                    f"{layer}[{item}]"
                    for item in bundle.namelist()
                    if Path(item).suffix.lower() in suffixes
                ]
            if not layers:
                raise ValueError("No scenes in USDZ")
        elif Path(name).suffix.lower() in suffixes:
            layers = [layer]
        else:
            continue
        paths = sorted(
            {
                k
                for src in layers
                for part in UsdUtils.ExtractExternalReferences(src)
                for k in part
            }
        )
        data[name] = dict(
            remote=[k for k in paths if "://" in k],
            # Only count nonportable absolute paths. Do not open any of them.
            absolute=sum(Path(p).is_absolute() for p in paths),
        )
    return dict(usd=list(Usd.GetVersion()), layers=data)


def audit(bench, lock, seed):
    check_repos(bench)
    file = bench / CONTROL
    cfg = roster(file.read_text())
    if lock["release"] != REV:
        raise ValueError("Different asset release")
    files = lock["files"]
    for name, info in files.items():
        path = Path(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.parts[0] != "Assets"
            or not valid(bench / name, info)
        ):
            raise ValueError("Invalid asset bundle entry")
    layers = references(bench, files)
    known = {BASE + name for name in ASSETS}
    # Sensor/ includes optional camera meshes. The pinned arx_x5 head is a
    # pinhole and the wrists are attached to the robot, not RealSense meshes.
    device = (bench / "env_cfg/arx_x5.yml").read_text()
    camera = (bench / "env_cfg/camera/camera_config.yml").read_text()
    meshes = [
        s.split(":", 1)[1].strip()
        for s in camera.splitlines()
        if s.strip().startswith("mesh:")
    ]
    if "  camera: camera_config" not in device.splitlines() or meshes != ["pinhole"]:
        raise ValueError("Camera configuration changed")
    inactive = {"Assets/Sensor/Camera/realsense.usd"}
    tasks = {}
    seen = set()
    for dimension, names in cfg["DIMENSIONS"].items():
        for task in names:
            path = PREFIX + f"{seed}/{task}_0.json"
            layout = read(bench / path)
            assets = required(files, [layout])
            seen.update(assets | {path})
            urls = {
                url
                for f in assets
                if f in layers["layers"] and f not in inactive
                for url in layers["layers"][f]["remote"]
            }
            tasks[task] = dict(
                dimension=dimension,
                layout=files[path][1],
                files=len(assets),
                subset=digest({k: files[k] for k in assets}),
                unresolved=sorted(urls - known),
                layout_index=0,
            )
    if seen != set(files):
        raise ValueError("Plan and asset archive differ")
    return dict(
        benchmark=PINS["."],
        schedule=sha256(file.read_bytes()).hexdigest(),
        inactive_layers=sorted(inactive),
        camera=digest([device, camera]),
        rules=cfg,
        seed=seed,
        release=REV,
        lock=digest(lock),
        bytes=sum(n for n, _ in files.values()),
        layers=layers,
        tasks=tasks,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bench", type=Path, required=True)
    ap.add_argument("--lock", type=Path, required=True)
    ap.add_argument("--seed", type=int, choices=(0, 1, 2), default=0)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--verify", action="store_true")
    args = ap.parse_args()
    result = audit(args.bench, read(args.lock), args.seed)
    if args.verify:
        if result != read(args.out):
            raise ValueError("Catalog changed")
    else:
        with args.out.open("x") as f:
            json.dump(result, f, indent=2)
            f.write("\n")
    print("verified", len(result["tasks"]), "tasks", result["bytes"], "total bytes")
    issues = Counter(r for t in result["tasks"].values() for r in t["unresolved"])
    blocked = [k for k, t in result["tasks"].items() if t["unresolved"]]
    print("unmapped remote references", len(issues), "tasks requiring review", blocked)


if __name__ == "__main__":
    main()
