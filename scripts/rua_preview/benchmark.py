"""Stress the preview worker with compressed, measured LIBERO exposure sequences."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import random
import sys
from time import monotonic_ns, sleep

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_observe import latency as fixed  # noqa:E402
from rua_preview.session import Preview, Replaced  # noqa:E402
from rua_runs import store  # noqa:E402
from sensing import Frame  # noqa:E402
from verify_rua_transfer import digest, fingerprint, read  # noqa:E402

ROOT = HERE.parents[1]
SEED = 184139
GAP = 50_000_000
SPEAK = 210_000_000
LEAD = 300_000_000
CANCEL = 240_000_000


def schedule():
    rng = random.Random(SEED)
    order = []
    for actor, n in zip(fixed.ACTORS, (14, 67), strict=True):
        for i in range(n):
            styles = ["finish", "interrupt"]
            rng.shuffle(styles)
            order.append(dict(actor=actor, i=i, methods=styles))
    rng.shuffle(order)
    return order


def sources():
    return fixed.sources() | {
        str(k.relative_to(ROOT)): fingerprint(k) for k in sorted(HERE.glob("*.py"))
    }


def plan(parent):
    return dict(
        parent=digest(read(parent / "protocol.json")),
        sources=sources(),
        schedule=schedule(),
        seed=SEED,
        gap_ns=GAP,
        speak_ns=SPEAK,
        cancel_ns=CANCEL,
        command_ns=LEAD,
        max_age_ns=fixed.MAX_AGE,
        method="No model, no simulator. Replay the recorded exposures of one episode in order 50 ms apart, compressing motion. Change the utterance and test cancelled and superseded callbacks. Only issue a packet for the newest view with the final wording. Compare finishing obsolete geometry with dropping it at pass boundaries. Never substitute a stale menu or discard expiry from the denominator.",
    )


def inputs(folder):
    frames = []
    trace = read(folder / "trace.json")
    for shot in trace["frames"]:
        with np.load(folder / shot["name"], allow_pickle=False) as raw:
            frame = Frame(
                **{k: raw[k] if k != "step" else int(raw[k]) for k in raw.files}
            )
        if frame.fingerprint != shot["fingerprint"]:
            raise ValueError("Changed exposure")
        q = np.array(trace["controls"][frame.step - 1]["proprio"])
        frames.append((frame, q))
    if not 1 <= len(frames) <= 4:
        raise ValueError("Unexpected exposure count")
    return frames, read(folder / "public.json")["instruction"]


def wait_until(due):
    delay = (due - monotonic_ns()) / 1e9
    if delay > 0:
        sleep(delay)
    return monotonic_ns()


def trial(frames, words, style):
    exposures = []
    with Preview(
        "27b", interrupt=(style == "interrupt"), max_age_ns=fixed.MAX_AGE
    ) as ui:
        start = monotonic_ns()
        for i, (frame, q) in enumerate(frames):
            stamp = wait_until(start + i * GAP)
            serial = ui.show(frame, q, i, captured=stamp)
            exposures.append([stamp, monotonic_ns(), serial])
        first = wait_until(start + SPEAK)
        old = ui.say("wait")
        stopped = wait_until(start + CANCEL)
        ui.cancel()
        rejected = monotonic_ns()
        try:
            ui.take(old, timeout=0)
        except Replaced:
            pass
        else:
            raise AssertionError("Cancelled words survived")
        released = wait_until(start + LEAD)
        number = ui.say(words)
        try:
            request = ui.take(number, timeout=4)
        except ValueError as exc:
            if str(exc) != "Expired view":
                raise
            request = None
        end = monotonic_ns()
        status = "expired"
        emitted = None
        if request is not None:
            emitted = fixed.describe(
                (request.scene, request.failure, (request.body, request.meta))
            )
            if request.reading.frame.fingerprint != frames[-1][0].fingerprint:
                raise AssertionError("Obsolete frame")
            # No model call. Exercise a late return with a real packet ticket.
            ui.say("hold")
            if ui.finish(request):
                raise AssertionError("Superseded return accepted")
            late = ui.take(number + 1)
            ui.cancel()
            if ui.finish(late):
                raise AssertionError("Cancelled return accepted")
            status = "current"
        history = list(ui.history)
    return dict(
        start=start,
        exposures=exposures,
        first=first,
        stopped=stopped,
        rejected=rejected,
        released=released,
        end=end,
        history=history,
        status=status,
        emitted=emitted,
    )


def run_case(d, ordering):
    frames, words = inputs(d)
    outputs = {s: trial(frames, words, s) for s in ordering}
    final, q = frames[-1]
    target = fixed.describe(fixed.expose(final, q, words, "27b", None))
    if any(o["emitted"] not in (None, target) for o in outputs.values()):
        raise ValueError("Published request changed")
    return dict(
        frames=[f.fingerprint for f, _ in frames],
        hands=[digest(h.tolist()) for _, h in frames],
        words=digest(words),
        direct=target,
        outputs=outputs,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--parent", type=Path, required=True)
    ap.add_argument("--actors", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    a = ap.parse_args()
    fixed.suite.cv2.setNumThreads(1)
    reg = plan(a.parent)
    if a.register:
        if fixed.plan(a.actors) != read(a.parent / "protocol.json")["plan"]:
            raise ValueError("Wrong parent")
        a.out.mkdir()
        store(
            a.out / "protocol.json",
            dict(when=datetime.now(timezone.utc).isoformat(), plan=reg),
        )
    else:
        if read(a.out / "protocol.json")["plan"] != reg:
            raise ValueError("Changed release")
        for i, case in enumerate(reg["schedule"]):
            dest = a.out / f"{i:03}.json"
            if dest.exists():
                continue
            if sources() != reg["sources"]:
                raise ValueError("Source changed")
            d = a.actors / case["actor"] / f"{case['i']:03}"
            result = run_case(d, case["methods"])
            store(dest, result)
            print(
                i,
                case["actor"],
                case["i"],
                len(result["frames"]),
                {
                    k: round((v["end"] - v["released"]) / 1e6)
                    for k, v in result["outputs"].items()
                },
                flush=True,
            )
