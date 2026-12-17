"""Patch only a remaining object's binding when the user explicitly preserves the motion.

The original three sequence conditions are immutable. This fourth condition
runs only the two edited families, sharing the first instruction and the full
closed-loop alignment policy with live.
"""

import argparse
from dataclasses import replace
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
        "scripts/rua_sequence",
        "scripts/rua_stream",
        "scripts/rua_transfer",
        "scripts/rua_console",
        "scripts/rua_dynamics",
    )
]

import cv2  # noqa: E402
from rua_edit import compatible, replacement  # noqa: E402
from rua_revision import checkpoint  # noqa: E402
from rua_dynamics.appearance import describe_pair  # noqa: E402
import experiment as job  # noqa: E402
import rua_runs  # noqa: E402
from decide import encode, complete  # noqa: E402
from executor import Executor, MAX_NS  # noqa: E402
from program import current_ref  # noqa: E402
from serve_models import endpoint  # noqa: E402

SYSTEM = (
    "The operator changed only the object to move. The geometry and the finished moves are locked. "
    "Identify the NEW source in the CURRENT photo. Ignore old labels. "
    "Respond with one current letter tag or X if the requested object is absent, already placed or uncertain."
)


def packet(view, prior, words, profile, ref, held):
    if prior is not None or ref not in view.regions or len(words) < 2:
        raise ValueError("Incomplete update")
    image, key = encode(view)
    labels = [
        k for k, item in view.regions.items() if item.kind == "piece" and k != ref
    ]
    if not labels:
        raise ValueError("No movable source")
    notes = ["Completed object (locked): " + ref + ".", "New message: " + words[-1]]
    body = dict(
        model=endpoint(profile)[0],
        messages=[
            dict(role="system", content=SYSTEM),
            dict(
                role="user", content=[image, dict(type="text", text="\n".join(notes))]
            ),
        ],
        temperature=0,
        seed=42,
        max_tokens=6,
        grammar='root ::= "X" | ' + " | ".join(json.dumps(k) for k in labels) + "\n",
        stream=True,
        stream_options={"include_usage": True},
    )
    return body, dict(
        tick=view.tick,
        history=None,
        words=list(words),
        reference=ref,
        image_sha256=key,
        notes=notes,
        keys=labels,
        held=held,
    )


def infer(view, prior, words, profile, ref, held):
    params, meta = packet(view, prior, words, profile, ref, held)
    return dict(**meta, **complete(params, profile))


class Preserve(Executor):
    def __init__(self, profile, mode, **kwargs):
        if mode != "patch":
            raise ValueError(mode)
        super().__init__(profile, "live", **kwargs)
        self.required = None

    def send(self, view):
        if not self.index:
            return super().send(view)
        self.required = replacement(self.words[-1])
        if not self.required or self.pending or len(self.calls) != 1:
            raise ValueError("Not an unambiguous source-only edit")
        ref = current_ref(view, self.first)
        term = self.remaining[1]
        held = f"{term.direction}{term.amount:03d}"
        self.log("submit", reference=ref, held=held)
        self.pending = (
            self.epoch,
            view,
            self.pool.submit(
                infer, view, None, tuple(self.words), self.profile, ref, held
            ),
        )

    def ready(self, view, actual):
        if not self.index:
            return super().ready(view, actual)
        epoch, original, reply = self.pending
        r = reply.result()
        self.pending = None
        self.calls.append(r)
        self.log("ready", source_tick=original.tick)
        if self.epoch != epoch or self.events[-1]["at"] - original.captured > MAX_NS:
            return self.stop("stale", actual)
        key = r["text"]
        if key == "X":
            return self.stop("abstained", actual)
        if key not in r["keys"]:
            return self.stop("refused", actual, "Expected one current source tag")
        requested = original.regions[key]
        proposed = current_ref(view, requested)
        seen = describe_pair(view, [proposed])[0]
        self.log("replacement", required=self.required, observed=seen, held=r["held"])
        if not compatible(self.required, seen):
            return self.stop("refused", actual, "Appearance conflict after edit")
        self.dispatch(view, requested, replace(self.remaining[1], source=proposed))
        return None


def sources():
    return job.sources() | {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in (
            Path(__file__).resolve(),
            ROOT / "scripts/rua_dynamics/appearance.py",
            ROOT / "scripts/rua_edit.py",
        )
    }


def manifest(model, split):
    meta = job.manifest(model, "live", split)
    meta["version"].update(mode="patch", sources=sources())
    meta["cases"] = [c for c in meta["cases"] if c["family"] in ("revise", "joint")]
    return meta


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--register", choices=checkpoint.PROFILES, nargs="+")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", choices=checkpoint.PROFILES)
    ap.add_argument("--split", choices=("dev", "new"))
    ap.add_argument("--prior", type=Path)
    ap.add_argument("--lock", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    args = ap.parse_args()
    cv2.setNumThreads(1)
    if args.register:
        rua_runs.store(
            args.out,
            dict(
                when=datetime.now(timezone.utc).isoformat(),
                groups={
                    p + "-patch": job.digest(manifest(p, "new")) for p in args.register
                },
                protocol="Paired with the live sequence policy on precisely the two source-change families in each new layout. Same first request and physical score. Keep the existing movement on an explicit source-only change, regenerate only the source, verify its color. No field guessed after failure. Count all missing edits as failures.",
            ),
        )
        return
    if not (args.model and args.split and args.server):
        ap.error("Need model, split and server")
    m = manifest(args.model, args.split)
    if args.split == "new":
        if not (args.prior and args.lock):
            ap.error("Need prior and lock")
        old = manifest(args.model, "dev")
        if json.loads((args.prior / "manifest.json").read_bytes()) != old or not all(
            (args.prior / f"{i:03}" / "record.json").exists()
            for i in range(len(old["cases"]))
        ):
            raise ValueError("Changed development conditions")
        if json.loads(args.lock.read_bytes())["groups"][
            args.model + "-patch"
        ] != job.digest(m):
            raise ValueError("Registration mismatch")
    if checkpoint.verify(args.model, args.server) != m["version"]["server"]:
        raise ValueError("Changed endpoint")
    start = rua_runs.begin(args.out, m, args.resume)
    for i, c in enumerate(m["cases"]):
        if i < start:
            continue
        if sources() != m["version"]["sources"]:
            raise ValueError("Source drift")
        d = args.out / f"{i:03}"
        d.mkdir()
        r = job.play(c, m["version"]["profile"], "patch", factory=Preserve)
        rua_runs.store(d / "record.json", r)
        print(
            i,
            c["name"],
            r["status"],
            [q["text"] for q in r["requests"]],
            r["events"][-1].get("reason"),
            len(r["impulses"]),
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise ValueError("Source drift")


if __name__ == "__main__":
    main()
