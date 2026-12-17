"""Pre-register then run matched LIBERO episodes with a second, calibrated optical axis."""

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
        "scripts/rua_compact",
        "scripts/rua_stream",
        "scripts/rua_transfer",
    )
]

import rua_runs  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
import study  # noqa: E402
from lab import trial  # noqa: E402
from paired_control import play, MODES  # noqa: E402
from rig import equipped, LENSES, SIZE  # noqa: E402
from simulator import save, task_input  # noqa: E402
from sweep import geometry_id  # noqa: E402


def schedule(split):
    if split == "dev":
        # Development explicitly includes known errors and successful controls.
        previous = study.schedule("novel")
        return [previous[i] for i in (0, 5, 20, 23, 25, 30, 31, 32, 34, 36)]
    if split == "followup":
        return study.schedule(split)
    raise ValueError(split)


def sources():
    files = sorted(HERE.glob("*.py")) + [Path(checkpoint.__file__).resolve()]
    return study.sources() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest() for p in files
    }


def version(model, mode):
    return study.version(checkpoint.profile(model), mode) | dict(
        sources=sources(),
        server=checkpoint.spec(model),
        release=model,
        viewpoint=1,
        side_degrees=LENSES["right"],
        side_size=SIZE,
        palm_sha256=geometry_id(),
    )


def manifest(model, mode, split):
    return dict(
        version=version(model, mode),
        split=split,
        tasks=[task_input(*t)[0] for t in schedule(split)],
    )


def register(path, models):
    when = datetime.now(timezone.utc).isoformat()
    groups = {}
    for model in models:
        for mode in MODES:
            m = manifest(model, mode, "followup")
            groups[model + "-" + mode] = dict(digest=study.digest(m), n=len(m["tasks"]))
    with path.open("x", encoding="utf8") as f:
        json.dump(
            dict(
                when=when,
                split="followup",
                groups=groups,
                schedule=schedule("followup"),
                protocol="Same conditions and scoring as compact. One call, same budget. Single is the original controller. Twin repeats a crop, angles replaces its copy with one simultaneous oblique RGB-D crop. Sweep changes only vertical approach selection after a clearance refusal. Primary contrasts angles vs twin and sweep vs angles. Report single and double separately, including wrong motions, false confirmations, and latency. No selection of successful repeats. The Fast-RUA policy has LIBERO training exposure.",
            ),
            f,
            indent=2,
        )
        f.write("\n")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--split", choices=("dev", "followup"))
    ap.add_argument("--server", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if a.register:
        register(a.out, a.register)
        return
    if not all((a.model, a.mode, a.split, a.server)):
        ap.error("Need --model --mode --split --server")
    m = manifest(a.model, a.mode, a.split)
    if a.split == "followup":
        if not a.prior or not a.lock:
            ap.error("A prior development run and locked protocol are required")
        prior = json.loads((a.prior / "manifest.json").read_bytes())
        keys = ("trace", "judge", "public")
        if prior != manifest(a.model, a.mode, "dev") or not all(
            (a.prior / f"{i:03}" / (k + ".json")).exists()
            for i in range(len(prior["tasks"]))
            for k in keys
        ):
            raise ValueError("The development version or task set changed")
        lock = json.loads(a.lock.read_bytes())
        if lock["groups"][a.model + "-" + a.mode]["digest"] != study.digest(m):
            raise ValueError("Protocol changed after registration")
    if checkpoint.verify(a.model, a.server) != m["version"]["server"]:
        raise ValueError("Unexpected weights")
    start = rua_runs.begin(a.out, m, a.resume)
    factory = equipped if a.mode in ("angles", "sweep") else trial
    for i, t in enumerate(m["tasks"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise RuntimeError("Source drift")
        d = a.out / f"{i:03}"
        d.mkdir()
        with factory(d, t) as e:
            data = play(
                t["language"],
                m["version"]["profile"],
                a.mode,
                e.state,
                e.photo,
                e.advance,
            )
            save(d / "public.json", data)
        print(
            i,
            t["suite"],
            t["index"],
            t["state"],
            data["choice"],
            data["status"],
            data["reason"],
            len(e.trace),
            sum(1 for r in data["actions"] if r.get("alternate")),
            e.privileged[-1]["native"],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise RuntimeError("Source drift")


if __name__ == "__main__":
    main()
