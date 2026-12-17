"""Register or evaluate offline feedback recognition on public real wrist recordings."""

import argparse
from datetime import datetime, timezone
import importlib.metadata as packages
import json
from pathlib import Path
import sys
from time import monotonic_ns

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(ROOT / f)
    for f in ("src", "scripts", "scripts/rua_stream", "scripts/rua_transfer")
]

import cv2  # noqa: E402
from windows import content_hash, files, schedule, select, signature  # noqa: E402
from views import wrist  # noqa: E402
from questions import packet, MODES  # noqa: E402
from serve_models import PROFILES, spec, verify  # noqa: E402
from decide import complete  # noqa: E402


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    with path.open("x", encoding="utf8") as f:
        json.dump(value, f, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        f.write("\n")


def sources():
    modules = list(HERE.glob("*.py")) + [
        ROOT / f
        for f in (
            "scripts/rua_transfer/serve_models.py",
            "scripts/rua_stage3/serve.py",
            "scripts/rua_stream/decide.py",
        )
    ]
    return {str(p.relative_to(ROOT)): signature(p) for p in sorted(modules)}


def version():
    return dict(
        sources=sources(),
        profiles={k: spec(k) for k in PROFILES},
        modes=list(MODES),
        packages={
            n: packages.version(n) for n in ("h5py", "opencv-python", "numpy", "Pillow")
        },
    )


def protocol(index):
    return dict(
        registered=datetime.now(timezone.utc).isoformat(),
        index=index,
        version=version(),
        design="Paired windows, same final wrist pixels. Five equally spaced samples spanning 48 frames of change vs 8 stationary, classification invariant to camera lag 0..12. Both wrists. At most 3 examples per direction per wrist, no overlapping long windows on a wrist. No filtering by camera quality or prediction. Reuse exactly one final-frame prediction per pair.",
        score="Both C/O and S correct on each pair; window accuracy, opening, closing, steady and platform breakdown. X always fails. Report camera-only algorithm separately. Timing excludes fetching, decode and service start. No control or physical success rate.",
    )


def prepare(root, registration, out):
    if registration["version"] != version():
        raise ValueError("The protocol is frozen")
    records = select(root, registration["index"])
    tasks = schedule(records)
    out.mkdir(parents=True)
    write(
        out / "selection.json",
        dict(protocol=registration, records=records, windows=tasks),
    )
    print(len(tasks), "windows", len(tasks) // 2, "pairs, clustered by task")
    for i, row in enumerate(records):
        print(row["task"], row["robot"], sum(t["file"] == i for t in tasks))


def evaluate(root, study, profile, mode, server, out, prior):
    selection = read(study / "selection.json")
    registration = selection["protocol"]
    if registration["version"] != version():
        raise ValueError("Live code differs from registration")
    if registration["index"]["split"] != "dev":
        if not prior:
            raise ValueError("Use the development batch as --prior")
        meta = read(prior / "manifest.json")
        if not (
            meta["split"] == "dev"
            and meta["profile"] == profile
            and meta["mode"] == mode
            and meta["version"] == registration["version"]
            and (prior / "completed.json").exists()
        ):
            raise ValueError("No corresponding frozen development run")
    if verify(profile, server) != registration["version"]["profiles"][profile]:
        raise ValueError("Server mismatch")
    schedule_now = schedule(selection["records"])
    if schedule_now != selection["windows"]:
        raise ValueError("Unexpected sampling change")
    meta = dict(
        version=registration["version"],
        split=registration["index"]["split"],
        profile=profile,
        mode=mode,
        selection_sha256=content_hash(selection),
    )
    out.mkdir(parents=True, exist_ok=True)
    if (out / "manifest.json").exists():
        if read(out / "manifest.json") != meta or (out / "completed.json").exists():
            raise ValueError("Cannot replace an existing run")
        saved = sorted(out.glob("[0-9]*.json"))
        if saved != [out / f"{i:04}.json" for i in range(len(saved))]:
            raise ValueError("Can only resume a prefix")
        write(
            out / f"resume-{len(saved)}.json",
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                prior=[signature(p) for p in saved],
            ),
        )
    else:
        write(out / "manifest.json", meta)
    seen = {}
    num = 0
    correct = 0
    with wrist(root, selection["records"]) as fetch:
        for i, item in enumerate(schedule_now):
            key = (item["file"], item["side"], item["end"])
            path = out / f"{i:04}.json"
            if key in seen and mode == "last":
                prev = seen[key]
                row = dict(reused=prev, text=read(out / f"{prev:04}.json")["text"])
                if not path.exists():
                    write(path, row)
                if read(path) != row:
                    raise ValueError("Changed last-frame response")
            else:
                seen[key] = i
                images = fetch(item)
                start = monotonic_ns()
                body, hashes, features = packet(images, profile, mode)
                if path.exists():
                    row = read(path)
                    if (
                        hashes != row["images"]
                        or features != row["features"]
                        or row["request_sha256"] != request_hash(body)
                    ):
                        raise ValueError("Changed observations during resume")
                else:
                    result = complete(body, profile)
                    row = dict(
                        **result, images=hashes, features=features, started=start
                    )
                    write(path, row)
                num += 1
            correct += int(row["text"] == item["target"])
            if (i + 1) % 20 == 0 or i + 1 == len(schedule_now):
                print(
                    profile,
                    mode,
                    i + 1,
                    "/",
                    len(schedule_now),
                    "correct",
                    correct,
                    "requests",
                    num,
                    flush=True,
                )
    if sources() != meta["version"]["sources"]:
        raise ValueError("Source drift")
    write(
        out / "completed.json", dict(requests=num, n=len(schedule_now), correct=correct)
    )


def request_hash(body):
    from hashlib import sha256

    return sha256(
        json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", choices=("dev", "unseen", "repeat"))
    ap.add_argument("--metadata", type=Path)
    ap.add_argument("--prepare", type=Path)
    ap.add_argument("--data", type=Path)
    ap.add_argument("--study", type=Path)
    ap.add_argument("--profile", choices=PROFILES)
    ap.add_argument("--mode", choices=MODES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    if a.register:
        write(a.out, protocol(files(read(a.metadata), a.register)))
    elif a.prepare:
        prepare(a.data, read(a.prepare), a.out)
    elif a.profile and a.mode and a.server and a.study and a.data:
        evaluate(a.data, a.study, a.profile, a.mode, a.server, a.out, a.prior)
    else:
        ap.error(
            "Register, prepare or specify the mode, profile, data, study and local server"
        )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Use standard interpreter settings")
    main()
