"""Fetch only specified official RoboDojo layouts and their dependencies for local evaluation.

The installer has access to the task layouts. No policy imports this module.
"""

import argparse
import concurrent.futures
from hashlib import sha256
import json
from pathlib import Path
import re
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = "RoboDojo-Benchmark/RoboDojo"
REV = "7289160159f99f9a65d3dc56921b053e14676326"
BASE = f"https://huggingface.co/datasets/{REPO}/resolve/{REV}/"
PREFIX = "Assets/Eval_Layout/RoboDojo/arx_x5/"


def inventory(cache):
    if not cache.exists():
        url = f"https://huggingface.co/api/datasets/{REPO}/revision/{REV}?blobs=true"
        with urllib.request.urlopen(url, timeout=150) as f:
            meta = json.load(f)
        cache.parent.mkdir(exist_ok=True, parents=True)
        cache.write_text(json.dumps(meta))
    data = json.loads(cache.read_bytes())
    if data["id"] != REPO or data["sha"] != REV:
        raise ValueError("Unexpected asset release")
    result = {}
    for r in data["siblings"]:
        path = r["rfilename"]
        if not path.startswith("Assets/"):
            continue
        if (
            ".." in Path(path).parts
            or r["size"] != r["lfs"]["size"]
            or not re.fullmatch("[a-f0-9]{64}", r["lfs"]["sha256"])
        ):
            raise ValueError(path)
        result[path] = (r["size"], r["lfs"]["sha256"])
    return result


def valid(p, info):
    if not p.is_file() or p.stat().st_size != info[0]:
        return False
    h = sha256()
    with p.open("rb") as f:
        while chunk := f.read(2 << 20):
            h.update(chunk)
    return h.hexdigest() == info[1]


def obtain(root, path, info, *, offline=False):
    target = root / path
    if target.exists() or offline:
        if not valid(target, info):
            raise ValueError(f"Missing or mismatched asset {path}")
        return 0
    target.parent.mkdir(exist_ok=True, parents=True)
    part = target.with_name(target.name + ".pending")
    for attempt in range(10):
        if valid(part, info):
            part.rename(target)
            return info[0]
        pos = part.stat().st_size if part.exists() else 0
        if pos >= info[0]:
            part.rename(part.with_suffix(".mismatch-" + str(time.time_ns())))
            pos = 0
        headers = {"User-Agent": "agent-rua-local-research/1.0"}
        if pos:
            headers["Range"] = f"bytes={pos}-"
        req = urllib.request.Request(BASE + urllib.parse.quote(path), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=120) as f:
                if f.status == 200:
                    pos = 0
                elif (
                    f.status != 206
                    or f.headers.get("Content-Range")
                    != f"bytes {pos}-{info[0] - 1}/{info[0]}"
                ):
                    raise ValueError("Range mismatch")
                with part.open("ab" if pos else "wb") as out:
                    while chunk := f.read(1 << 20):
                        out.write(chunk)
            if not valid(part, info):
                raise ValueError("Incomplete asset")
            part.rename(target)
            return info[0] - pos
        except (ValueError, OSError) as exc:
            if attempt == 9:
                raise
            print("retry", path, attempt, type(exc).__name__, flush=True)
            delay = min(90, 2**attempt)
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                delay = max(delay, 90)
            time.sleep(delay)
    raise RuntimeError(path)


def prefixes(layout):
    yield "Assets/Material/" + layout["Ground"]["materials"]["default"] + "/"
    # The two moving-belt layouts define their own supports, without a Table.
    if "Table" in layout:
        yield "Assets/Material/" + layout["Table"]["default"] + "/"
    elif not layout.get("Dynamic", {}).get("conveyor"):
        raise ValueError("No table or conveyor in layout")
    yield "Assets/Room/" + layout["Room"]["default"] + "/"
    yield "Assets/Background/" + layout["Background"]["category_name"]
    for kind in ("Rigid", "Geometry", "Articulation", "Dynamic", "Garment", "Fluid"):
        for name, items in layout.get(kind, {}).items():
            for obj in items:
                category = "Clutter" if obj.get("type") == "cluttered" else kind
                yield f"Assets/Object/RoboDojo/{category}/{name}/{int(obj['category_idx']):05}/"


def required(paths, layouts):
    need = {
        "Assets/ASSET_VERSION.json",
        "Assets/Robots/x5/",
        "Assets/Sensor/",
        "Assets/Material/Base/",
    }
    for layout in layouts:
        need.update(prefixes(layout))
    output = set()
    for part in sorted(need):
        found = {p for p in paths if p.startswith(part)}
        if not found:
            raise ValueError(f"Unresolved dependency {part}")
        output.update(found)
    return output


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--inventory", type=Path, required=True)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--seed", type=int, choices=range(3), default=0)
    ap.add_argument("--jobs", type=int, default=4)
    ap.add_argument("--offline", action="store_true")
    ap.add_argument("--layouts-only", action="store_true")
    ap.add_argument(
        "--plan",
        action="store_true",
        help="Resolve dependencies, fetching only the layout JSON",
    )
    ap.add_argument("tasks", nargs="+", help="TASK:COUNT, consecutive from layout zero")
    a = ap.parse_args()
    if a.offline and not a.inventory.exists():
        ap.error("Need the pinned inventory for offline verification")
    paths = inventory(a.inventory)
    layouts = set()
    for s in a.tasks:
        k, n = s.rsplit(":", 1)
        if not re.fullmatch(r"\w+", k) or int(n) < 1:
            ap.error("Invalid task/count")
        for i in range(int(n)):
            layouts.add(PREFIX + f"{a.seed}/{k}_{i}.json")
    if not layouts <= paths.keys():
        raise ValueError(sorted(layouts - paths.keys()))

    def get(name):
        return obtain(a.root, name, paths[name], offline=a.offline)

    def fetch(names):
        total = 0
        with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
            order = sorted(names, key=lambda p: (paths[p][0], p))
            futures = [pool.submit(get, p) for p in order]
            for i, job in enumerate(concurrent.futures.as_completed(futures), 1):
                total += job.result()
                if i % 40 == 0 or i == len(order):
                    print(i, "/", len(order), total, "bytes fetched", flush=True)

    fetch(layouts)
    assets = set()
    if not a.layouts_only:
        assets = required(
            paths, (json.loads((a.root / p).read_bytes()) for p in sorted(layouts))
        )
        pending = [p for p in assets if not (a.root / p).is_file()]
        print(
            "Required",
            len(assets),
            "pending",
            len(pending),
            sum(paths[p][0] for p in pending),
            "bytes",
            flush=True,
        )
        if a.plan:
            return
        fetch(assets)
    if a.lock:
        with a.lock.open("x") as f:
            json.dump(
                dict(
                    release=REV, files={p: paths[p] for p in sorted(layouts | assets)}
                ),
                f,
                indent=2,
            )
            f.write("\n")


if __name__ == "__main__":
    main()
