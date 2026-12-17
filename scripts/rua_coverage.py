"""Fill the unmeasured LIBERO-Object and two-grocery slots without retrying a prior result.

The worker uses the frozen 'sweep' controller and direct native benchmark states.
The first five Object and five LIBERO-10 development cases and 39 matched cases
already belong to the angle study. They must be joined by key, never regenerated.
"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_viewpoint",
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]
import panel  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
import rua_runs  # noqa: E402

SUITES = {
    "objects": ("libero_object", tuple(range(10)), 13),
    "pairs": ("libero_10", (0, 1, 7), 7),
}


def blocks(group):
    suite, ids, novel = SUITES[group]
    prior = set(panel.schedule("dev")) | set(panel.schedule("followup"))
    result = {}
    for section, a, b in (("fresh", novel, 50), ("earlier", 0, novel)):
        rows = [
            (suite, i, k)
            for k in range(a, b)
            for i in ids
            if (suite, i, k) not in prior
        ]
        for idx in range(0, len(rows), 40):
            result[f"{group}-{section}-{idx // 40:02d}"] = rows[idx : idx + 40]
    all_cases = [e for e in prior if e[0] == suite] + [
        e for chunk in result.values() for e in chunk
    ]
    if len(all_cases) != len(set(all_cases)) or len(set(all_cases)) != len(ids) * 50:
        raise ValueError("Coverage partition is incomplete")
    return result


def manifest(model, tag, batch, version):
    return dict(
        split=tag, version=version, tasks=[panel.task_input(*e)[0] for e in batch]
    )


def driver():
    return sha256(Path(__file__).read_bytes()).hexdigest()


def lock(model, group, version, out):
    plan = blocks(group)
    entry = model + "-sweep"
    records = {}
    for tag, batch in plan.items():
        m = manifest(model, tag, batch, version)
        records[tag] = dict(
            schedule=batch,
            groups={entry: dict(digest=panel.study.digest(m), n=len(batch))},
        )
    rua_runs.store(
        out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            driver=driver(),
            model=model,
            group=group,
            version=panel.study.digest(version),
            batches=records,
            prior={s: panel.schedule(s) for s in ("dev", "followup")},
            plan="One result for every (task, state) using the initial frozen two-angle sweep policy. Reuse all earlier viewpoint results including failures. Report the disjoint fresh panel first, the complete grid descriptively. Separate native final, stable last ten, guarded completion, unintended movements and false confirmations. No task resampling or policy updates. Two-grocery tasks do not represent all of LIBERO-10. Fast-RUA was trained with LIBERO.",
        ),
    )


def prior_complete(path, model, version, split):
    m = json.loads((path / "manifest.json").read_bytes())
    if m["version"] != version or m != panel.manifest(model, "sweep", split):
        raise ValueError("Earlier controller or panel does not match")
    for i in range(len(m["tasks"])):
        for field in ("public", "trace", "judge"):
            if not (path / f"{i:03}" / (field + ".json")).is_file():
                raise ValueError("Earlier panel is still incomplete")


def run(args, version):
    root, model = args.out, args.model
    plan = blocks(args.group)
    locked = json.loads(args.lock.read_bytes())
    if (driver(), model, args.group, panel.study.digest(version)) != (
        locked["driver"],
        locked["model"],
        locked["group"],
        locked["version"],
    ):
        raise ValueError("Registration mismatch")
    prior_complete(args.dev, model, version, "dev")
    prior_complete(args.followup, model, version, "followup")
    if checkpoint.verify(model, args.server) != version["server"]:
        raise ValueError("Server mismatch")
    if list(locked["batches"]) != list(plan):
        raise ValueError("Unregistered block")
    first_missing = False
    for tag, chunk in plan.items():
        m = manifest(model, tag, chunk, version)
        digest = locked["batches"][tag]["groups"][model + "-sweep"]["digest"]
        if digest != panel.study.digest(m):
            raise ValueError("Block changed")
        dest = root / (model + "-" + tag)
        prior = dest.exists()
        if prior and (not args.resume or first_missing):
            raise FileExistsError(str(dest))
        if prior and all(
            (dest / f"{i:03}" / f"{s}.json").is_file()
            for i in range(len(chunk))
            for s in ("trace", "judge", "public")
        ):
            if json.loads((dest / "manifest.json").read_bytes()) != m:
                raise ValueError("An earlier completed block has changed")
            continue
        first_missing = True
        start = rua_runs.begin(dest, m, prior)
        for i, task in enumerate(m["tasks"]):
            if i < start:
                continue
            if driver() != locked["driver"] or panel.sources() != version["sources"]:
                raise ValueError("Code drift")
            d = dest / f"{i:03}"
            d.mkdir()
            with panel.equipped(d, task) as e:
                data = panel.play(
                    task["language"],
                    version["profile"],
                    "sweep",
                    e.state,
                    e.photo,
                    e.advance,
                )
                panel.save(d / "public.json", data)
            print(
                tag,
                i,
                task["index"],
                task["state"],
                data["status"],
                data["reason"],
                len(e.trace),
                e.privileged[-1]["native"],
                flush=True,
            )
    if driver() != locked["driver"] or panel.sources() != version["sources"]:
        raise ValueError("Code drift")
    if not first_missing:
        raise ValueError("All episodes already complete")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", choices=checkpoint.PROFILES, required=True)
    ap.add_argument("--group", choices=SUITES, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--dev", type=Path)
    ap.add_argument("--followup", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    version = panel.version(args.model, "sweep")
    if args.register:
        return lock(args.model, args.group, version, args.out)
    if not (args.dev and args.followup and args.lock and args.server):
        ap.error("Need earlier results, server and registration")
    run(args, version)


if __name__ == "__main__":
    main()
