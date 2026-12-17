"""Mix simulated tasks before selecting any tool. Never give the chooser an ID."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / path)
    for path in (
        "src",
        "scripts",
        "scripts/rua_unified",
        "scripts/rua_affordance",
        "scripts/rua_rim",
        "scripts/rua_viewpoint",
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]

import cv2  # noqa: E402
import rua_runs  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from platform_env import trial, HORIZON  # noqa: E402
from controller import play  # noqa: E402
from simulator import task_input, SETTLE  # noqa: E402
import study  # noqa: E402

DEV = (6, 7, 8, 10, 11, 19, 20, 22, 23, 27, 29, 39, 43, 70)
EARLIER = set(DEV) | {35, 38, 46, 47, 51, 52, 60, 65, 77}
GROUPS = ("dev", "sample", "distant", "transfer", "remaining")
SUITES = ("libero_spatial", "libero_10", "libero_goal", "libero_object")


def panels(group):
    if group in ("dev", "transfer"):
        return [group]
    return {
        "sample": ["mixed-00"],
        "distant": ["mixed-45"],
        "remaining": [f"mixed-{k:02d}" for k in range(5, 45, 5)],
    }[group]


def cases(split):
    rng = random.Random(70321)
    if split == "dev":
        # Previously inspected transfer and manipulation cases only.
        items = [("libero_90", i, 0) for i in DEV]
        for suite, indices in (
            ("libero_spatial", [0, 4, 8]),
            ("libero_object", [0, 7]),
            ("libero_10", [0, 1, 7]),
        ):
            items.extend((suite, i, 0) for i in indices)
    elif split == "transfer":
        items = [("libero_90", i, 0) for i in range(90) if i not in EARLIER]
    else:
        start = int(split.split("-")[-1])
        if start not in range(0, 50, 5) or split != f"mixed-{start:02d}":
            raise ValueError("Unknown panel")
        items = [
            (suite, i, j)
            for suite in SUITES
            for i in range(10)
            for j in range(start, start + 5)
        ]
    rng.shuffle(items)
    return items


def inputs():
    extra = [Path(checkpoint.__file__).resolve()]
    for name in ("rua_unified", "rua_viewpoint", "rua_affordance", "rua_rim"):
        extra.extend((HERE.parent / name).glob("*.py"))
    return study.sources() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(extra)
    }


def manifest(release, split):
    profile = checkpoint.profile(release)
    core = study.version(profile, "metric")
    version = dict(
        release=release,
        profile=profile,
        endpoint=checkpoint.spec(release),
        sources=inputs(),
        libero=core["libero"],
        versions=core["versions"],
        step_limit=HORIZON,
        settle=SETTLE,
        hz=20,
        tools=dict(B="sweep", R="metric", A="metric"),
        views=dict(survey=448, close=1344, side=1280, wrist=448),
        selection="Image and current words only. Reconsider once on measured refusal before any non-hold command. No retry on explicit abstention, interrupted action or motion failure.",
    )
    return dict(
        version=version, split=split, tasks=[task_input(*c)[0] for c in cases(split)]
    )


def key(model, part):
    return f"{model}-{part}"


def read(path):
    return json.loads(path.read_bytes())


def register(a):
    if "dev" in a.group:
        raise ValueError("Only register evaluation sets")
    manifests = {
        key(m, s): study.digest(manifest(m, s))
        for m in a.register
        for g in a.group
        for s in panels(g)
    }
    rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=manifests,
            targets="Per suite final native, last ten, stable plus local confirmation and no unintended motion over 15 mm, misconfirmation. Count all refusals. Count successful pre-action revisions and any collateral costs. Show the number of previously evaluated cases separately. Keep the task order hidden from tool selection.",
        ),
    )
    print(len(manifests), "locked", study.digest(read(a.out)))


def run(a):
    if not (a.server and a.model):
        raise ValueError("Need a registered deployment")
    if a.group != ["dev"] and (not a.protocol or "dev" in a.group):
        raise ValueError("Run development and registered cases separately")
    contract = read(a.protocol) if a.protocol else None
    if checkpoint.verify(a.model, a.server) != checkpoint.spec(a.model):
        raise ValueError("Incorrect server")
    progress = False
    for group in a.group:
        for part in panels(group):
            m = manifest(a.model, part)
            tag = key(a.model, part)
            if contract and study.digest(m) != contract["groups"][tag]:
                raise ValueError("Experimental plan changed")
            root = a.out / tag
            existed = root.exists()
            if existed and not a.resume:
                raise FileExistsError(root)
            if existed:
                if read(root / "manifest.json") != m:
                    raise ValueError("Cannot continue after a manifest change")
                if all(
                    (root / f"{i:03}" / f"{name}.json").is_file()
                    for i in range(len(m["tasks"]))
                    for name in ("public", "trace", "judge")
                ):
                    continue
            start = rua_runs.begin(root, m, existed)
            progress = True
            for i, t in enumerate(m["tasks"][start:], start):
                if inputs() != m["version"]["sources"]:
                    raise RuntimeError("Changed software during evaluation")
                d = root / f"{i:03d}"
                d.mkdir()
                with trial(d, t, keep=a.keep) as e:
                    result = play(
                        t["language"],
                        m["version"]["profile"],
                        e.state,
                        e.photo,
                        e.advance,
                    )
                    rua_runs.store(d / "public.json", result)
                steps = result["turns"]
                q = steps[-1]["outcome"]
                print(
                    tag,
                    i,
                    t["suite"],
                    t["index"],
                    t["state"],
                    "".join(r["tool"] for r in steps),
                    q["status"],
                    [x["text"] for x in q["requests"]],
                    q["reason"],
                    len(e.trace),
                    e.privileged[-1]["native"],
                    flush=True,
                )
            if inputs() != m["version"]["sources"]:
                raise RuntimeError("Sources changed")
    if not progress:
        raise ValueError("All requested batches already exist")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--group", nargs="+", choices=GROUPS, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument(
        "--keep", action="store_true", help="Also save local raw sensor arrays"
    )
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        register(a)
    else:
        run(a)


if __name__ == "__main__":
    main()
