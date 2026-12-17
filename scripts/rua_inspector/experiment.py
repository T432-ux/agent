"""Blind end-state classification from a frozen, independent visual packet."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_inspector.inspect_goal import STYLES, packet  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_transfer.serve_models import PROFILES  # noqa: E402
from verify_rua_transfer import ROOT, read, fingerprint, digest  # noqa: E402
from rua_runs import begin, store  # noqa: E402

SHUFFLE = 319877


def design(reviewer, actor_group):
    profile = checkpoint.profile(reviewer)
    return dict(
        reviewer=reviewer,
        profile=profile,
        server=checkpoint.spec(reviewer),
        alias=PROFILES[profile][0],
        sources={
            str(p.relative_to(ROOT)): fingerprint(p) for p in sorted(HERE.glob("*.py"))
        },
        policy=actor_group,
        styles=list(STYLES),
        seed=SHUFFLE,
        eligibility="All episodes containing actual motion, regardless of the local claim, trajectory or outcome. No controller decision shown to reviewer.",
        success="Review answers Y, N or X. For revisions to the existing claim, require Y and a local completion. Report how many false confirmations are caught, how many valid completions are lost, and the initial-state false positive control separately.",
    )


def ticks(trace):
    steps = trace["controls"]
    first = next(
        (
            i + 1
            for i, x in enumerate(steps)
            if x["phase"] not in ("settle", "select", "infer")
        ),
        None,
    )
    if first is None:
        return {}
    n = len(steps)
    return dict(
        first=10,
        start_side=10,
        early=first + (n - first) // 3,
        late=first + 2 * (n - first) // 3,
        last=n,
        end_side=n,
    )


def check_source(v, info, version):
    assert info["sources"] == v["sources"] | {
        "scripts/rua_inspector/capture.py": version["sources"][
            "scripts/rua_inspector/capture.py"
        ]
    }
    for name, h in info["sources"].items():
        assert (
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and fingerprint(ROOT / name) == h
        )


def schedule(available):
    cases = [dict(i=i, style=mode) for i in available for mode in STYLES]
    random.Random(SHUFFLE).shuffle(cases)
    return cases


def setup(actor, front, version):
    if not __debug__:
        raise RuntimeError("Use assertions")
    facts = read(actor / "manifest.json")
    assert (
        facts["version"]["release"] + "-" + facts["split"]
        == version["policy"]
        == actor.name
    )
    exposures = {}
    for i in range(len(facts["tasks"])):
        trace = read(actor / f"{i:03}" / "trace.json")
        timing = ticks(trace)
        if not timing:
            continue
        info = read(front / f"{i:03}" / "measure.json")
        assert info["trace"] == digest(trace)
        check_source(facts["version"], info, version)
        photos = info["photos"]
        assert set(photos) in (set(timing), set(timing) - {"start_side", "end_side"})
        assert all(o["step"] == timing[k] for k, o in photos.items())
        exposures[str(i)] = photos
    return dict(
        version=version,
        actor=digest(facts),
        shots=exposures,
        cases=schedule([int(k) for k in exposures]),
    )


def load(folder, photos):
    images = {}
    for k, meta in photos.items():
        raw = (folder / (k + ".png")).read_bytes()
        if sha256(raw).hexdigest() != meta["photo"]:
            raise ValueError("Different review exposure")
        images[k] = raw
    return images


def classify(body, profile):
    from rua_stream.decide import complete

    if body is None:
        return dict(picture=None, answer=None, decision="X")
    payload, photo = body
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    q = complete(payload, profile)
    if sha256(raw).hexdigest() != q["request_sha256"] or q["text"] not in (
        "Y",
        "N",
        "X",
    ):
        raise ValueError("Unexpected review response")
    return dict(picture=photo, answer=q, decision=q["text"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--sensors", type=Path)
    ap.add_argument("--batches", nargs="+", required=True)
    ap.add_argument("--reviewer", choices=checkpoint.PROFILES)
    ap.add_argument("--register", nargs="+", choices=checkpoint.PROFILES)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if a.register:
        groups = {f"{m}-{n}": design(m, n) for m in a.register for n in a.batches}
        store(a.out, dict(when=datetime.now(timezone.utc).isoformat(), groups=groups))
        print(len(groups), digest(groups))
        return
    if not all((a.reviewer, a.server, a.protocol, a.sensors, a.raw)):
        ap.error("Need a registered review with original motions and rendered cameras")
    if checkpoint.verify(a.reviewer, a.server) != checkpoint.spec(a.reviewer):
        raise ValueError("Wrong reviewer deployment")
    for group in a.batches:
        key = a.reviewer + "-" + group
        version = design(a.reviewer, group)
        if read(a.protocol)["groups"][key] != version:
            raise ValueError("Changed visual review")
        actor, frames = a.raw / group, a.sensors / group
        m = setup(actor, frames, version)
        folder = a.out / key
        start = begin(folder, m, a.resume and folder.is_dir())
        tasks = read(actor / "manifest.json")["tasks"]
        for n, c in enumerate(m["cases"][start:], start):
            i = c["i"]
            d = folder / f"{n:03}"
            d.mkdir()
            images = load(frames / f"{i:03}", m["shots"][str(i)])
            prepared = packet(
                tasks[i]["language"], images, c["style"], version["alias"]
            )
            result = classify(prepared, version["profile"])
            store(d / "record.json", result)
            print(key, n, i, c["style"], result["decision"], flush=True)
        if design(a.reviewer, group) != version:
            raise ValueError("Source drift")


if __name__ == "__main__":
    main()
