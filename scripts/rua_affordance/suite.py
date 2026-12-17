"""Evaluate one unchanged grammar and one set of visual tools across request families."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [
    str(ROOT / p)
    for p in (
        "src",
        "scripts",
        "scripts/rua_rim",
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]
import cv2  # noqa: E402
import rua_runs  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from simulator import task_input, save, SETTLE  # noqa: E402
from laboratory import trial, HORIZON, SIZE  # noqa: E402
from perform import play  # noqa: E402
import study  # noqa: E402

DEV = (6, 7, 8, 10, 11, 19, 20, 22, 23, 27, 29, 39, 43, 70)
SEEN = set(DEV) | {35, 38, 46, 47, 51, 52, 60, 65, 77}
LONG = (2, 3, 4, 5, 6, 8, 9)
FORMATS = ("image", "metric")
GROUPS = ("dev", "goals", "mixed", "transfer", "more-goals", "more-mixed")


def tasks(split):
    if split == "dev":
        return [("libero_90", i, 0) for i in DEV]
    if split == "transfer":
        return [("libero_90", i, 0) for i in range(90) if i not in SEEN]
    bucket, offset = split.split("-")
    start = int(offset)
    if not 0 <= start < 50 or start % 5 or bucket not in ("goals", "mixed"):
        raise ValueError("Unknown panel")
    suite, indices = (
        ("libero_goal", range(10)) if bucket == "goals" else ("libero_10", LONG)
    )
    return [(suite, i, k) for k in range(start, start + 5) for i in indices]


def panels(group):
    if group in ("dev", "transfer"):
        return [group]
    if group in ("goals", "mixed"):
        return [group + "-00"]
    if group not in GROUPS:
        raise ValueError("Unknown coverage group")
    return [f"{group[5:]}-{i:02d}" for i in range(5, 50, 5)]


def sources():
    extra = list(HERE.glob("*.py")) + [Path(checkpoint.__file__).resolve()]
    extra.extend(ROOT / "scripts" / "rua_rim" / n for n in ("contact.py", "rings.py"))
    return study.sources() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in sorted(extra)
    }


def settings(model, mode):
    prior = study.version(checkpoint.profile(model), mode)
    return dict(
        release=model,
        profile=checkpoint.profile(model),
        mode=mode,
        sources=sources(),
        server=checkpoint.spec(model),
        versions=prior["versions"],
        libero=prior["libero"],
        size=SIZE,
        horizon=HORIZON,
        settle=SETTLE,
        rate=20,
        max_tokens=18,
    )


def manifest(model, mode, split):
    return dict(
        version=settings(model, mode),
        split=split,
        tasks=[task_input(*x)[0] for x in tasks(split)],
    )


def register(a):
    groups = {}
    for group in a.group:
        if group == "dev":
            raise ValueError("Development episodes are never held out")
        for part in panels(group):
            for model in a.register:
                for mode in a.mode:
                    name = f"{model}-{mode}-{part}"
                    if name in groups:
                        raise ValueError("Duplicate registration")
                    groups[name] = study.digest(manifest(model, mode, part))
    rua_runs.store(
        a.out,
        dict(
            when=datetime.now(timezone.utc).isoformat(),
            groups=groups,
            question="One or more object, fixture and support operations in one command, using the same policy. No per-task selection of tools.",
            protocol="One original evaluation per (suite,task,state,model,mode). Count refusals, early stops, and unhandled actions as failures. Report native last step, stable final ten, and independently verified controller completion with no unrequested object root displacement over 15 mm. Also report within 280 steps for Goal, and time to first actual action. Give the first five states separately. Keep the seven new LIBERO-10 tasks distinct from the three grocery tasks. Transfer excludes prior 90-task development exposures. A training-exposed agent is not zero-shot.",
        ),
    )


def run(a):
    if not (a.server and a.model and len(a.mode) == 1 and len(a.group) == 1):
        raise ValueError("Run one model, input mode and group per service")
    mode = a.mode[0]
    parts = panels(a.group[0])

    def read(p):
        return json.loads(p.read_bytes())

    if a.group != ["dev"]:
        if not a.lock or not a.prior:
            raise ValueError("Need frozen development records and registration")
        earlier = manifest(a.model, mode, "dev")
        if read(a.prior / "manifest.json") != earlier or not all(
            (a.prior / f"{i:03}" / f"{part}.json").is_file()
            for i in range(len(earlier["tasks"]))
            for part in ("public", "trace", "judge")
        ):
            raise ValueError("Development run differs or is incomplete")
        locked = read(a.lock)["groups"]
    if checkpoint.verify(a.model, a.server) != checkpoint.spec(a.model):
        raise ValueError("Incorrect active model")
    cv2.setNumThreads(1)
    started = False
    for part in parts:
        m = manifest(a.model, mode, part)
        if part != "dev" and locked[f"{a.model}-{mode}-{part}"] != study.digest(m):
            raise ValueError("Unregistered conditions")
        path = a.out if len(parts) == 1 else a.out / f"{mode}-{part}-{a.model}"
        exists = path.exists()
        if exists and (not a.resume or started):
            raise FileExistsError(str(path))
        if exists and all(
            (path / f"{i:03}" / f"{name}.json").is_file()
            for i in range(len(m["tasks"]))
            for name in ("public", "trace", "judge")
        ):
            if m != read(path / "manifest.json"):
                raise ValueError("Earlier block changed")
            continue
        started = True
        start = rua_runs.begin(path, m, exists)
        for i, t in enumerate(m["tasks"]):
            if i < start:
                continue
            if sources() != m["version"]["sources"]:
                raise RuntimeError("Changed program")
            d = path / f"{i:03}"
            d.mkdir()
            with trial(d, t) as env:
                rec = play(
                    t["language"],
                    m["version"]["profile"],
                    mode,
                    env.state,
                    env.photo,
                    env.advance,
                )
                save(d / "public.json", rec)
            print(
                part,
                i,
                t["index"],
                t["state"],
                [q["text"] for q in rec["requests"]],
                rec["status"],
                rec["reason"],
                len(env.trace),
                env.privileged[-1]["native"],
                flush=True,
            )
        if sources() != m["version"]["sources"]:
            raise RuntimeError("Changed program")
    if not started:
        raise ValueError("All groups already exist")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--mode", nargs="+", required=True, choices=FORMATS)
    ap.add_argument("--group", nargs="+", required=True, choices=GROUPS)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if a.register:
        register(a)
    else:
        run(a)


if __name__ == "__main__":
    main()
