"""Does factoring out distance arithmetic help choose among similar objects?

This is a second experiment with a separate registration. All feature
calculations see the same calibrated image and visible outlines. They do not
receive the instruction, task, object identities, language output or scorer.
"""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sys

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "rua_rim"))
MODES = ("metric", "distances")
PANELS = ("more-05", "more-10")


def distances(items):
    """All visible tags, including ties. No preferred category or anchor."""

    def mm(p, q):
        if len(p) != 2 or len(q) != 2:
            raise ValueError("Expected two table coordinates")
        return round(1000 * math.dist(p, q))

    if len(items) < 2:
        raise ValueError("Need at least one pair")
    lines = ["Horizontal center distances from each label in mm, closest first."]
    for key, origin in items.items():
        row = sorted(
            (mm(origin.xy, other.xy), k) for k, other in items.items() if k != key
        )
        lines.append("From " + key + " to " + ", ".join(f"{k} {d}" for d, k in row))
    return "\n".join(lines)


def packet(frame, table, items, words, profile, mode):
    from resolve import packet as original

    if mode not in MODES:
        raise ValueError(mode)
    body, meta = original(frame, table, items, words, profile, "metric")
    if mode == "distances":
        meta["notes"].append(distances(items))
        body["messages"][1]["content"][-1]["text"] = "\n".join([*meta["notes"], words])
    return body, meta


def infer(frame, table, labels, language, profile, mode):
    from decide import complete

    body, meta = packet(frame, table, labels, language, profile, mode)
    return dict(**meta, **complete(body, profile))


def fingerprint():
    return {str(HERE.relative_to(ROOT)): sha256(HERE.read_bytes()).hexdigest()}


def manifest(profile, mode, split):
    import vessels

    if split not in (*PANELS, "dev") or mode not in MODES:
        raise ValueError("Bad panel")
    m = vessels.manifest(profile, "metric", split)
    m["version"]["mode"] = mode
    m["version"]["sources"].update(fingerprint())
    return m


def collect(a):
    import vessels
    import rua_runs
    from rua_revision import checkpoint
    from cycle import play
    from simulator import save
    from study import digest
    import cv2

    cv2.setNumThreads(1)
    model = a.model
    if a.register:
        rua_runs.store(
            a.out,
            dict(
                created=datetime.now(timezone.utc).isoformat(),
                model=model,
                contrast="One call, six tokens, same annotated image and metric features. Add all pairwise horizontal distances. Ordered matched trials, same pinching policy, remeasurement and independent referee. State zero and states one to four excluded. No filtering on detector, language or physical outcome.",
                groups={
                    name(model, mode, s): digest(manifest(model, mode, s))
                    for s in PANELS
                    for mode in MODES
                },
            ),
        )
        return

    if not a.server or not a.mode:
        raise ValueError("Specify deployment, service and mode")
    if checkpoint.verify(model, a.server) != checkpoint.spec(model):
        raise ValueError("Deployment changed")
    if not a.dev:
        if not a.lock:
            raise ValueError("Register first")
        lock = json.loads(a.lock.read_bytes())
        if lock["model"] != model:
            raise ValueError("Deployment mismatch")
    for s in ("dev",) if a.dev else PANELS:
        n = name(model, a.mode, s)
        m = manifest(model, a.mode, s)
        if not a.dev and digest(m) != lock["groups"][n]:
            raise ValueError("Registration mismatch")
        root = a.out / n
        if (
            root.exists()
            and a.resume
            and all(
                (root / f"{i:03d}" / (k + ".json")).is_file()
                for i in range(len(m["tasks"]))
                for k in ("public", "judge", "trace")
            )
        ):
            if json.loads((root / "manifest.json").read_bytes()) != m:
                raise ValueError("Completed panel changed")
            continue
        start = rua_runs.begin(root, m, a.resume and root.exists())
        for i, t in enumerate(m["tasks"]):
            if i < start:
                continue
            if (vessels.sources() | fingerprint()) != m["version"]["sources"]:
                raise ValueError("Code changed")
            folder = root / f"{i:03}"
            folder.mkdir()
            with vessels.trial(folder, t) as env:
                r = play(
                    t["language"],
                    m["version"]["profile"],
                    a.mode,
                    env.state,
                    env.photo,
                    env.advance,
                    decision=infer,
                )
                save(folder / "public.json", r)
            print(
                n,
                i,
                t["index"],
                t["state"],
                [u["text"] for u in r["requests"]],
                r["status"],
                r["reason"],
                env.privileged[-1]["native"],
                flush=True,
            )


def name(model, mode, split):
    return f"{model}-{mode}-{split}"


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--out", type=Path, required=True)
    args.add_argument("--model", choices=("4b", "27b", "fast"), required=True)
    args.add_argument("--mode", choices=MODES)
    args.add_argument("--register", action="store_true")
    args.add_argument("--server", type=Path)
    args.add_argument("--lock", type=Path)
    args.add_argument("--dev", action="store_true")
    args.add_argument("--resume", action="store_true")
    collect(args.parse_args())
