"""Offline check of illumination, edge positions and measured in-hand displacement."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

import numpy as np

from probe_rua_holdout import controls
from probe_rua_precontact import pixels
from report_rua_stage6 import ledger
from rua_appearance.exposure import compare, features
from rua_dojo.arm import sensors
from rua_dojo.protocol import digest, ROOT
from verify_rua_stage6 import REPORT, load

LABELS = ("transit-held-27b", "crossing-held-27b", "clarified-held-27b")


def registration():
    paths = [
        "scripts/probe_rua_exposure.py",
        "scripts/rua_appearance/exposure.py",
        "scripts/probe_rua_holdout.py",
        "scripts/probe_rua_precontact.py",
        "scripts/rua_dojo/arm.py",
    ]
    return digest({s: sha256((ROOT / s).read_bytes()).hexdigest() for s in paths})


def diagnose(root, data, i):
    name = data["label"]
    heldout = name == LABELS[-1] and i >= 20
    seq = data["policy"][i]
    events = [event for r in seq for event in r["events"]]
    brakes = [e for e in events if e["event"] == "brake"]
    entry = dict(group=name, layout=i, fresh=int(heldout))
    if not brakes:
        yield dict(**entry, case="no_brake")
        return
    (br,) = brakes
    side = br["side"]
    start = br["tick"]
    which = controls(seq, start, side)
    camera = "cam_" + side + "_wrist"

    def image(t):
        return pixels(root, name, i, seq[t], camera)

    closed = which["frozen"]
    ref = features(image(closed))
    checks = [e for e in events if e["event"] == "appearance"]
    entry.update(side=side, closed=closed, samples=len(checks))
    checks_at = [e["tick"] for e in checks]
    if not checks_at:
        yield dict(**entry, case="no_appearance")
        return
    assert checks_at == list(range(start, 1 + checks_at[-1]))
    wait = []
    for expected in checks:
        tick = expected["tick"]
        score = compare(ref, features(image(tick)))
        assert (
            score["raw"] == expected["stable"]
            and score["patches"] == expected["patches"]
        )
        wait.append(score)
    actual = dict(**entry, case="waiting", first=start, last=checks_at[-1])
    for key in ("raw", "adjusted", "silhouette"):
        actual[key] = int(all(x[key] for x in wait))
    actual["combined"] = actual["adjusted"] * actual["silhouette"]
    actual["worst_raw"] = min(x["patches"] for x in wait)
    actual["worst_adjusted"] = min(x["corrected"] for x in wait)
    for edge in ("top", "left", "right"):
        actual["worst_" + edge] = min(r[edge] for r in wait)
    actual["failed_tiles"] = min(wait, key=lambda r: r["patches"])["failed_tiles"]
    # Only the external reviewer can see the positions below.
    log = data["client"][i]

    def world(t):
        return np.asarray(log[t]["scene"]["objects"], dtype=float)

    def wrist(t, j):
        _, p, r = sensors(seq[t]["state"], side)
        return r.T @ (world(t)[j] - p)

    raised = np.flatnonzero(world(start)[:, 2] - world(0)[:, 2] > 0.030)
    if len(raised) == 1:
        j = int(raised[0])

        def mm(x):
            return round(float(1000 * x), 4)

        actual.update(
            world_wait_mm=mm(
                max(
                    np.linalg.norm(world(t)[j] - world(start - 1)[j]) for t in checks_at
                )
            ),
            wrist_wait_mm=mm(
                max(
                    np.linalg.norm(wrist(t, j) - wrist(start - 1, j)) for t in checks_at
                )
            ),
            wrist_since_closure_mm=mm(
                max(np.linalg.norm(wrist(t, j) - wrist(closed, j)) for t in checks_at)
            ),
            lift_min_mm=mm(min(world(t)[j, 2] - world(0)[j, 2] for t in checks_at)),
        )
    yield actual

    for case in ("initial", "approach", "released"):
        t = which[case]
        if t is None:
            yield dict(**entry, case=case)
            continue
        assert seq[t]["state"][side + "_ee_joint_state"][0] > 0.97
        result = compare(ref, features(image(t)))
        yield dict(
            **entry,
            case=case,
            first=t,
            last=t,
            combined=int(result["adjusted"] and result["silhouette"]),
            **{k: int(result[k]) for k in ("raw", "adjusted", "silhouette")},
        )
    fixed = image(closed)
    for dx, dy in ((-12, 0), (12, 0), (0, -12), (0, 12)):
        result = compare(ref, features(fixed, (dx, dy)))
        yield dict(
            **entry,
            case=f"offset_{dx}_{dy}",
            first=closed,
            last=closed,
            combined=int(result["adjusted"] and result["silhouette"]),
            **{k: int(result[k]) for k in ("raw", "adjusted", "silhouette")},
        )


def study(root, labels):
    for label in labels:
        data, scores = load(label)
        for i, score in enumerate(scores):
            assert i == score["layout"]
            yield from diagnose(root, data, i)


def main(args):
    stamp = registration()
    print("Exposure registration", stamp)
    if args.register:
        return
    if not args.cameras or stamp not in (REPORT / "PLAN.md").read_text():
        raise ValueError("Archived public views and registered probe required")
    rows = list(study(args.cameras, LABELS[:2] if args.development else LABELS))
    for fresh in (0, 1):
        group = [r for r in rows if r["fresh"] == fresh]
        summaries = Counter()
        for r in group:
            key = r["case"]
            if "raw" not in r:
                summaries["missing_" + key] += 1
                continue
            category = "offset" if key.startswith("offset") else key
            summaries[category] += 1
            for k in ("raw", "adjusted", "combined"):
                summaries[category + "_" + k] += r[k]
        print("fresh", fresh, dict(summaries))
    if not args.development:
        ledger("exposure.csv", rows, args.write)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=Path)
    parser.add_argument("--register", action="store_true")
    parser.add_argument("--development", action="store_true")
    parser.add_argument("--write", action="store_true")
    main(parser.parse_args())
