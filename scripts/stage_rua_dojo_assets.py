"""Build a separate, verified simulation tree without changing live experiments.

Only the official release and schedule are accepted. With no operation flag
the program reports how much material can be reused. --local copies verified
content and --fetch additionally requests missing public assets. Interrupted
preparations can be resumed. Hard links are confined to the new tree.
"""

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import json
import os
import shutil
import time

from rua_dojo_inventory import data, inspect, positions, schedule, base
from rua_runs import store


def grouping(root, staged, output, ordered, files):
    """Build one group per length and SHA-256, preserving the first reference."""
    bins = defaultdict(list)
    for rel in dict.fromkeys(ordered):
        p = Path(rel)
        if p.is_absolute() or ".." in p.parts or not rel.startswith("Assets/"):
            raise ValueError("Invalid material path")
        bins[files[rel]].append(rel)
    cache = {}
    done = {}
    for info, names in bins.items():
        for rel in names:
            for directory, target in ((output, done), (root, cache), (staged, cache)):
                p = directory / rel
                if p.exists():
                    if not data.valid(p, info):
                        raise ValueError(f"Modified existing material {p.name}")
                    target.setdefault(info, p)
    return bins, cache, done


def separate(root, staged, output):
    out = output.resolve()
    for source in [root.resolve(), staged.resolve()]:
        if out == source or out in source.parents or source in out.parents:
            raise ValueError("Require a separate destination")


def publish(src, dst, info, *, link=False):
    if dst.exists():
        if not data.valid(dst, info):
            raise ValueError(f"Unexpected existing file {dst.name}")
        return
    dst.parent.mkdir(exist_ok=True, parents=True)
    if link:
        os.link(src, dst)
    else:
        tmp = dst.with_name(dst.name + ".copying")
        with src.open("rb") as a, tmp.open("wb") as b:
            shutil.copyfileobj(a, b, length=1 << 20)
        if not data.valid(tmp, info):
            raise ValueError(f"Invalid copy {dst.name}")
        tmp.rename(dst)


def build(output, bins, cache, done, *, fetch=False, pause=1.25):
    stats = Counter()
    remote = []
    for info, names in bins.items():
        src = done.get(info)
        if src is None:
            if info in cache:
                src = output / names[0]
                publish(cache[info], src, info)
                stats["local_unique"] += 1
            else:
                remote.append((info, names))
                continue
        for name in names:
            dest = output / name
            if not dest.exists():
                publish(src, dest, info, link=True)
                stats["aliases"] += 1
    print("Locally ready", dict(stats), "remote objects", len(remote), flush=True)
    if not fetch or not remote:
        return dict(stats)

    def load(item):
        info, names = item
        try:
            size = data.obtain(output, names[0], info)
        except (ValueError, OSError) as exc:
            # Skip a temporarily unavailable object, preserving the partial file.
            # No unverified alias is ever published.
            return dict(failed=names[0], cause=type(exc).__name__)
        for rel in names[1:]:
            publish(output / names[0], output / rel, info, link=True)
        return dict(downloaded=size, aliases=len(names) - 1)

    def merge(v):
        if "failed" in v:
            print("unavailable", v["failed"], v["cause"], flush=True)
            stats["failed"] += 1
        else:
            stats.update(v)
        stats["processed"] += 1
        if stats["processed"] % 20 == 0 or stats["processed"] == len(remote):
            print("Remote", len(remote), dict(stats), flush=True)

    waiting = []
    next_request = 0.0
    with ThreadPoolExecutor(max_workers=2) as pool:
        for item in remote:
            if len(waiting) >= 2:
                from concurrent.futures import wait, FIRST_COMPLETED

                finished, _ = wait(waiting, return_when=FIRST_COMPLETED)
                for job in finished:
                    merge(job.result())
                    waiting.remove(job)
            time.sleep(max(0.0, next_request - time.monotonic()))
            waiting.append(pool.submit(load, item))
            next_request = time.monotonic() + pause
        for job in waiting:
            merge(job.result())
    return dict(stats)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    for key in ("root", "staged", "inventory", "output"):
        ap.add_argument("--" + key, type=Path, required=True)
    ap.add_argument("--report", type=Path)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--fetch", action="store_true")
    mode.add_argument("--local", action="store_true")
    mode.add_argument("--verify", action="store_true")
    a = ap.parse_args()
    separate(a.root, a.staged, a.output)
    if not a.inventory.is_file():
        ap.error("Need the pinned release manifest")
    files = data.inventory(a.inventory)
    catalog = base.read(base.REPORT / "range/catalog.json")
    targets = list(positions(schedule(catalog), catalog["rules"]["EXPECTED_SEEDS"]))
    refs = {}
    current = inspect(a.root, a.staged, targets, files, references=refs)
    if current["verified_layouts"] != len(targets):
        raise ValueError(
            "Finish staging layouts before materializing the simulator tree"
        )
    # Prioritize first appearances and shared resources, then the smaller files.
    freq = Counter(x for row in refs.values() for x in row)
    layouts = list(refs)
    assets = sorted(freq, key=lambda p: (-freq[p], files[p][0], p))
    bins, cache, done = grouping(a.root, a.staged, a.output, layouts + assets, files)
    remote = set(bins).difference(done, cache)
    result = dict(
        release=data.REV,
        initial=current,
        distinct_payloads=len(bins),
        distinct_payload_bytes=sum(q[0] for q in bins),
        pending_payloads=len(remote),
        pending_bytes=sum(q[0] for q in remote),
    )
    print(json.dumps({k: v for k, v in result.items() if k != "initial"}), flush=True)
    if a.fetch or a.local:
        result["processed"] = build(a.output, bins, cache, done, fetch=a.fetch)
    if a.fetch or a.verify or a.local:
        # Don't fall back to either source when auditing a completed copy.
        final = inspect(a.output, a.output, targets, files)
        result["final"] = final
        print({k: v for k, v in final.items() if isinstance(v, int)}, flush=True)
        if (a.fetch or a.verify) and (
            final["layouts_with_assets"] != len(targets)
            or final["missing_assets"] != 0
            or final["asset_hash"] != current["asset_hash"]
            or final["verified_hash"] != current["verified_hash"]
        ):
            raise ValueError("Incomplete tree. Rerun to reuse verified files.")
    if a.report:
        store(a.report, result)


if __name__ == "__main__":
    main()
