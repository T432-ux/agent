"""Preserve every original refusal. Test a bounded receiver edit on separate states."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from time import monotonic_ns, sleep

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "rua_viewpoint")]
import rua_coverage as base  # noqa: E402
import rua_runs  # noqa: E402
from receiver import (  # noqa: E402
    eligible,
    reconsider,
    IDLE,
    WAIT_STEP,
    Paired,
    measure,
    payload,
    amend,
    complete,
)

panel = base.panel
SETS = ("refusals", "transfer")


def read(path):
    return json.loads(path.read_bytes())


def sources():
    return panel.sources() | {
        str(f.relative_to(ROOT)): sha256(f.read_bytes()).hexdigest()
        for f in [*sorted(HERE.glob("*.py")), Path(base.__file__)]
    }


def archive(coverage, viewpoint, model):
    """Select strictly by a public pre-flight failure. Never read a score."""
    found, seen = [], set()
    paths = [coverage / (model + "-" + k) for k in base.blocks("objects")]
    paths += [viewpoint / f"sweep-{s}-{model}-a" for s in ("dev", "followup")]
    version = panel.version(model, "sweep")
    for root in paths:
        m = read(root / "manifest.json")
        if m["version"] != version:
            raise ValueError("Changed first-pass controller")
        for i, t in enumerate(m["tasks"]):
            if t["suite"] != "libero_object":
                continue
            folder = root / f"{i:03}"
            p = read(folder / "public.json")
            k = (t["index"], t["state"])
            if k in seen:
                raise ValueError("Duplicate initial condition")
            seen.add(k)
            if eligible(p):
                tr = read(folder / "trace.json")
                ref = dict(
                    batch=root.name, index=i, digest=panel.study.digest([t, p, tr])
                )
                found.append((t, ref, p, tr))
    if seen != {(i, j) for i in range(10) for j in range(50)}:
        raise ValueError("Need complete initial Object coverage")
    return sorted(found, key=lambda row: (row[0]["index"], row[0]["state"]))


def registration(a):
    if a.split == "refusals":
        data = archive(a.coverage, a.viewpoint, a.model)
        if not data:
            raise ValueError("No original refusals")
        tasks = [x[0] for x in data]
    else:
        # Previously used development tasks in different rooms, all new states.
        tasks = [
            panel.task_input("libero_90", i, k)[0]
            for k in range(1, 11)
            for i in (46, 47, 51, 52)
        ]
        data = []
    m = dict(
        split=a.split,
        version=panel.version(a.model, "sweep"),
        sources=sources(),
        prior=[x[1] for x in data],
        tasks=tasks,
        design=(
            "Refusals only: replay each eligible public decision, 20 Hz idle commands "
            "and 4 sensor exposures before asking once about the destination. "
            "No fresh first-pass claim. Transfer: run online on every designated state. "
            "If the first check stopped movement because of opening width, allow one "
            "recipient edit or X and run the original controller with a fresh recheck. "
            "Preserve the pickup, the 300-step total and all physical and scoring gates. "
            "Report failure and false confirmation before and after, even with no edit. "
            "On original edits also ask two offline impossible questions with the same "
            "choices after execution. No action channel for these probes."
        ),
    )
    return m, data


def restore(e, prior):
    task, _, p, trace = prior
    if task["language"] != p["instruction"] or not eligible(p):
        raise ValueError("Unexpected baseline")
    start = monotonic_ns()
    frames = [e.photo(k) for k in ("look", "detail", "right")]
    submitted = monotonic_ns()
    replayed = []
    for i in range(len(p["holds"])):
        wait = (submitted + (i + 1) * WAIT_STEP - monotonic_ns()) / 1e9
        if wait > 0:
            sleep(wait)
        step = monotonic_ns()
        e.advance(IDLE, "infer")
        replayed.append([step, monotonic_ns()])
    frames.append(e.photo("recheck"))
    if trace["controls"] != e.trace or trace["frames"] != e.episode.photos:
        raise ValueError("Baseline controls, encoders or images changed")
    return (
        p,
        frames,
        dict(begin=start, submitted=submitted, holds=replayed, end=monotonic_ns()),
    )


def negatives(p, frames, profile, infer=complete):
    # Only used by the offline harness, after all actions. The two missing
    # objects are absent from the original benchmark's Object scenes.
    phrase, sep, goal = p["instruction"].partition(" and place it in ")
    if not sep:
        raise ValueError("Expected a single Object request")
    utterances = {
        "receiver": phrase + sep + "the blue ceramic vase with a golden handle",
        "pickup": "pick up the purple toothbrush" + sep + goal,
    }
    first = Paired(**vars(measure(frames[0], 1)), side=frames[2])
    probes = {}
    for key, text in utterances.items():
        _, params = payload(first, frames[1], text, profile)
        query = amend(params, p["initial"], p["choice"])
        probes[key] = dict(instruction=text, response=infer(query, profile))
    return probes


def run(e, instruction, profile, prior, infer=None):
    if prior is not None:
        p, frames, restored = restore(e, prior)
    else:
        frames, restored = [], None

        def capture(reason):
            frame = e.photo(reason)
            if len(frames) < 4:
                frames.append(frame)
            return frame

        p = panel.play(instruction, profile, "sweep", e.state, capture, e.advance)
    sizes = dict(steps=len(e.trace), photos=len(e.episode.photos))
    correction = reconsider(
        p,
        frames,
        profile,
        e.state,
        e.photo,
        e.advance,
        **({"infer": infer} if infer else {}),
    )
    probes = {}
    if prior is not None and correction:
        probes = negatives(p, frames, profile, **({"infer": infer} if infer else {}))
    return dict(first=p, restored=restored, edit=correction, cut=sizes, offline=probes)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--model", choices=base.checkpoint.PROFILES, required=True)
    ap.add_argument("--split", choices=SETS, required=True)
    ap.add_argument("--viewpoint", type=Path)
    ap.add_argument("--coverage", type=Path)
    ap.add_argument("--lock", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--server", type=Path)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()
    if a.split == "refusals" and not (a.viewpoint and a.coverage):
        ap.error("Original runs required")
    m, data = registration(a)
    if a.register:
        rua_runs.store(
            a.lock, dict(when=datetime.now(timezone.utc).isoformat(), manifest=m)
        )
        print(a.split, len(m["tasks"]), panel.study.digest(m))
        return
    if m != read(a.lock)["manifest"]:
        raise ValueError("Registration mismatch")
    if base.checkpoint.verify(a.model, a.server) != m["version"]["server"]:
        raise ValueError("Changed model")
    start = rua_runs.begin(a.out, m, a.resume)
    for i, t in enumerate(m["tasks"]):
        if i < start:
            continue
        if sources() != m["sources"]:
            raise ValueError("Policy drift")
        d = a.out / f"{i:03}"
        d.mkdir()
        with panel.equipped(d, t) as e:
            rec = run(
                e, t["language"], m["version"]["profile"], data[i] if data else None
            )
            panel.save(d / "public.json", rec)
        active = rec["edit"] or rec["first"]
        print(
            a.split,
            i,
            t["index"],
            t["state"],
            rec["first"]["choice"],
            bool(rec["edit"]),
            active["choice"],
            active["status"],
            active["reason"],
            len(e.trace),
            e.privileged[-1]["native"],
            flush=True,
        )


if __name__ == "__main__":
    main()
