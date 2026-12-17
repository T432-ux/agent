"""Measure interpretation on old, already-scored views. No physics, no new success claims."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [
    str(ROOT / p)
    for p in ("src", "scripts", "scripts/rua_transfer", "scripts/rua_stream")
]

import numpy as np  # noqa: E402

from choose import choose  # noqa: E402
from sensing import Frame, measure  # noqa: E402
from serve_models import PROFILES, verify  # noqa: E402
from verify_rua_transfer import read, predicates  # noqa: E402


def load(file):
    with np.load(file, allow_pickle=False) as data:
        props = {k: data[k] for k in data.files}
    props["step"] = int(props["step"])
    return Frame(**props)


def expected(view, trial, serial):
    # Nearest matches are diagnostic only, computed AFTER the inference. Do not
    # use them in the live simulator, which is assessed by native predicates.
    initial = read(trial / "judge.json")["native_trace"][10]["poses"]
    answer = []
    for entity in serial:
        xy = initial[entity + "_pos"][:2]
        dists = sorted(
            (float(np.linalg.norm(p.xy - xy)), k) for k, p in view.patches.items()
        )
        if (
            not dists
            or dists[0][0] > 0.04
            or (len(dists) > 1 and dists[1][0] - dists[0][0] < 0.012)
        ):
            return None
        answer.append(dists[0][1])
    return tuple(answer)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--archive",
        type=Path,
        required=True,
        help="Original raw transfer directory with retained sensor frames",
    )
    ap.add_argument("--libero-source", type=Path, required=True)
    ap.add_argument("--model", choices=PROFILES, required=True)
    ap.add_argument("--server", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    server = verify(args.model, args.server)
    ok = [0, 0]
    valid = 0
    n = 0
    with args.out.open("x", encoding="utf8") as out:
        print(
            json.dumps(
                dict(
                    server=server,
                    policy=sha256(
                        Path(__file__).with_name("choose.py").read_bytes()
                    ).hexdigest(),
                )
            ),
            file=out,
        )
        for batch in ("objects-retest-i", "layouts-first"):
            root = args.archive / batch
            tasks = read(root / "manifest.json")["tasks"]
            goals = predicates(args.libero_source, tasks)
            for i, t in enumerate(tasks):
                trial = root / f"{i:03}"
                initial = load(trial / "frame-00.npz")
                detail = load(trial / "frame-01.npz")
                public = read(trial / "public.json")
                first = public["calls"][0]
                view = measure(initial, 1)
                assert first["frame_sha256"] == initial.fingerprint
                assert first["inventory_frame"] == detail.fingerprint
                result, reads = choose(
                    view, detail, public["instruction"], args.model, "review"
                )
                assert reads[0]["image_sha256"] == first["inventory"]["image_sha256"]
                truth = expected(view, trial, goals[t["bddl_sha256"]])
                n += 1
                valid += int(bool(truth))
                if truth:
                    for j, y in enumerate((reads[0]["choice"], result)):
                        ok[j] += int(y == truth)
                record = dict(
                    batch=batch,
                    ordinal=i,
                    request=public["instruction"],
                    expected=truth,
                    readings=reads,
                    selected=result,
                )
                print(json.dumps(record, ensure_ascii=False), file=out, flush=True)
                if result != truth or reads[0]["choice"] != truth:
                    print(
                        batch,
                        i,
                        t["language"],
                        truth,
                        [r["choice"] for r in reads],
                        result,
                        flush=True,
                    )
    print(n, "views", valid, "unambiguous", "direct, reviewed", ok)


if __name__ == "__main__":
    main()
