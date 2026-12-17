"""Audit the public evaluation material separately from all policy executions.

By default this is offline. With --fetch-layouts it can stage only pinned JSON
fixtures. Render assets, benchmark checkouts and evaluation results are untouched.
"""

import argparse
from bisect import bisect_left
from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from time import monotonic, sleep

from rua_dojo import fetch_assets as data
from rua_runs import store
from verify_rua_dojo_coverage import schedule, base


# This second robot is selected by the task configuration, not by layout JSON.
PEER_TASKS = frozenset({"imitate_sorting_sequence", "make_kong", "play_tic_tac_toe"})
PEER_CONFIG = "655a87cd59fa6272bf352d32deb8ade162737b49a9824e16d428fecf0803380b"


def companions(key):
    name = key.removesuffix("_random")
    if name in PEER_TASKS:
        # Keep the complete published motion library for that participant.
        # Layout files alone do not encode all choices of the second arm.
        return ("Assets/Robots/franka/", f"Assets/Traj/RoboDojo/{name}/")
    return ()


def peer_audit(bench):
    text = (bench / "task/RoboDojo/config/_task.yml").read_bytes()
    if sha256(text).hexdigest() != PEER_CONFIG:
        raise ValueError("Changed task robot configuration")
    keys = re.findall(
        r'^  (\w+):\n    robot_config: "dual_x5_and_franka_competition"',
        text.decode(),
        re.M,
    )
    if len(keys) != len(PEER_TASKS) or set(keys) != PEER_TASKS:
        raise ValueError("Unexpected second robot configuration")
    return sorted(keys)


def positions(limits, seeds, prefix_count=None):
    """Breadth first, with separate slots for random variants and seeds."""
    if prefix_count is not None and not 1 <= prefix_count <= 50:
        raise ValueError("Invalid prefix size")
    for i in range(prefix_count or 50):
        for seed in seeds:
            for task, parts in limits.items():
                if not re.fullmatch(r"\w+", task) or seed not in (0, 1, 2):
                    raise ValueError("Invalid roster")
                for part, target in parts.items():
                    if i >= target:
                        continue
                    key = task + ("_random" if part == "random" else "")
                    yield f"{data.PREFIX}{seed}/{key}_{i}.json", key, seed, i


def stage(root, pool, targets, files, *, interval):
    """Avoid writing any files under the live simulator's asset directory."""
    if root.resolve() == pool.resolve() or root.resolve() in pool.resolve().parents:
        raise ValueError("Staging must be independent of the live asset tree")
    copies = {}
    stats = Counter()
    next_request = 0.0
    pool.mkdir(parents=True, exist_ok=True)
    for i, (rel, *_) in enumerate(targets, 1):
        info = files[rel]
        original, dst = root / rel, pool / rel
        if original.exists() or dst.exists():
            p = original if original.exists() else dst
            if not data.valid(p, info):
                raise ValueError(f"Invalid cached layout {p}")
            stats["present"] += 1
        elif info in copies:
            dst.parent.mkdir(parents=True, exist_ok=True)
            with copies[info].open("rb") as src, dst.open("xb") as f:
                shutil.copyfileobj(src, f)
            p = dst
            stats["duplicate"] += 1
        else:
            delay = next_request - monotonic()
            if delay > 0:
                sleep(delay)
            next_request = monotonic() + interval
            stats["downloaded_bytes"] += data.obtain(pool, rel, info)
            stats["fetched"] += 1
            p = dst
        if not data.valid(p, info):
            raise ValueError("Hash mismatch")
        copies[info] = p
        if i == 1 or i % 25 == 0 or i == len(targets):
            print(i, "/", len(targets), dict(stats), flush=True)


def inspect(root, pool, targets, files, *, references=None):
    paths = sorted(files)

    @lru_cache(maxsize=None)
    def assets(prefix):
        i = bisect_left(paths, prefix)
        names = []
        while i < len(paths) and paths[i].startswith(prefix):
            names.append(paths[i])
            i += 1
        if not names:
            raise ValueError(f"Unresolved reference {prefix}")
        return tuple(names)

    @lru_cache(maxsize=None)
    def present(rel):
        p = root / rel
        if not p.exists():
            return False
        if not data.valid(p, files[rel]):
            raise ValueError(f"Invalid asset {rel}")
        return True

    shared = (
        "Assets/ASSET_VERSION.json",
        "Assets/Robots/x5/",
        "Assets/Sensor/",
        "Assets/Material/Base/",
    )
    must = set()
    seen = set()
    staged = ready = local = 0
    entries = {}
    for rel, key, seed, i in targets:
        stats = entries.setdefault(
            f"{seed}/{key}",
            dict(expected=0, local=0, staged=0, resolved=0, with_assets=0),
        )
        stats["expected"] += 1
        p = root / rel
        if p.exists():
            local += 1
            stats["local"] += 1
        else:
            p = pool / rel
            if not p.exists():
                continue
            staged += 1
            stats["staged"] += 1
        if not data.valid(p, files[rel]):
            raise ValueError(f"Invalid layout {rel}")
        seen.add(rel)
        refs = set()
        for prefix in (
            *shared,
            *companions(key),
            *data.prefixes(json.loads(p.read_bytes())),
        ):
            refs.update(assets(prefix))
        must.update(refs)
        if references is not None:
            references[rel] = frozenset(refs)
        stats["resolved"] += 1
        if all(present(x) for x in sorted(refs)):
            stats["with_assets"] += 1
            ready += 1
    need = sorted(x for x in must if not present(x))

    def size(keys):
        return sum(files[x][0] for x in keys)

    def fingerprint(keys):
        b = json.dumps(
            {k: files[k] for k in keys}, sort_keys=True, separators=(",", ":")
        ).encode()
        return sha256(b).hexdigest()

    return dict(
        release=data.REV,
        positions=len(targets),
        layout_bytes=size(x[0] for x in targets),
        in_use_tree=local,
        in_staging=staged,
        verified_layouts=len(seen),
        verified_hash=fingerprint(seen),
        layout_inventory_hash=fingerprint(x[0] for x in targets),
        required_assets=len(must),
        asset_bytes=size(must),
        asset_hash=fingerprint(must),
        missing_assets=len(need),
        missing_bytes=size(need),
        missing_hash=fingerprint(need),
        layouts_with_assets=ready,
        groups=entries,
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--staging", type=Path, required=True)
    ap.add_argument("--inventory", type=Path, required=True)
    ap.add_argument(
        "--catalog",
        type=Path,
        default=base.ROOT / "docs/agent-rua/dojo/range/catalog.json",
    )
    ap.add_argument("--per-group", type=int)
    ap.add_argument("--fetch-layouts", action="store_true")
    ap.add_argument("--output", type=Path)
    a = ap.parse_args()
    if not a.inventory.is_file():
        ap.error("Supply the pinned release inventory")
    catalog = base.read(a.catalog)
    limits = schedule(catalog)
    files = data.inventory(a.inventory)
    targets = list(positions(limits, catalog["rules"]["EXPECTED_SEEDS"], a.per_group))
    unique = {r[0] for r in targets}
    if len(unique) != len(targets) or not unique <= files.keys():
        raise ValueError("Duplicate or missing positions")
    if a.fetch_layouts:
        stage(a.root, a.staging, targets, files, interval=1.25)
    out = inspect(a.root, a.staging, targets, files)
    print({k: v for k, v in out.items() if isinstance(v, int)})
    if a.output:
        store(a.output, out)


if __name__ == "__main__":
    main()
