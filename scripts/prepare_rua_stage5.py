"""Materialize small verified X5 layout prefixes from the existing offline release."""

import argparse
import json
import lzma
from pathlib import Path
import re
import shutil

from rua_dojo.fetch_assets import PREFIX, REV, required, valid

LOCK = (
    Path(__file__).resolve().parents[1] / "docs/agent-rua/dojo/range/required.json.xz"
)


def prepare(source, dest, task, seed, count, manifest):
    if (
        not re.fullmatch(r"\w+", task)
        or seed not in (0, 1, 2)
        or not 1 <= count <= 50
        or source.resolve() == dest.resolve()
        or manifest.exists()
    ):
        raise ValueError("Choose a distinct local tree, valid prefix and new manifest")
    with lzma.open(LOCK) as f:
        files = json.load(f)
    layouts = [f"{PREFIX}{seed}/{task}_{i}.json" for i in range(count)]
    for rel in layouts:
        if not valid(source / rel, files[rel]):
            raise ValueError(rel)
    refs = required(files, [json.loads((source / rel).read_bytes()) for rel in layouts])
    entries = {p: files[p] for p in sorted(refs | set(layouts))}
    todo = []
    for rel, info in entries.items():
        path = dest / rel
        if path.exists():
            if not valid(path, info):
                raise ValueError(f"Existing file differs: {rel}")
        elif not valid(source / rel, info):
            raise ValueError(f"Source file differs: {rel}")
        else:
            todo.append(rel)
    # Install dependencies before making any new layout visible. Never overwrite.
    for rel in sorted(todo, key=lambda r: r in layouts):
        path = dest / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        with (source / rel).open("rb") as src, path.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        if not valid(path, entries[rel]):
            raise ValueError(rel)
    with manifest.open("x") as f:
        json.dump(dict(release=REV, files=entries), f, separators=(",", ":"))
        f.write("\n")
    print(task, seed, count, "verified", len(entries), "added", len(todo))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "dest", "manifest"):
        p.add_argument("--" + name, type=Path, required=True)
    p.add_argument("--task", required=True)
    p.add_argument("--seed", type=int, required=True)
    p.add_argument("--count", type=int, required=True)
    prepare(**vars(p.parse_args()))
