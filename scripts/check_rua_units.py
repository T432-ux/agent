"""Compare streaming unit recognition on identical held-out digital signals."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

import run_rua_echo as echo
from rua_units.listening import decoder, magnitude, VOCABULARY
from rua_units.phrases import batch
from rua_relative.protocol import digest, read
from rua_runs import store
from listener import Listener, BLOCK
from channel import digest as pcm_digest
import numpy as np

S = echo.FOLDER
HERE = echo.REPORT / "units"
ARMS = ("plain", "metric")


def design():
    evidence = read(echo.REPORT / "protocol.json")
    if digest(echo.design()) != digest(evidence["design"]):
        raise ValueError("Changed speech model or renderer")
    scripts = [
        Path(__file__).resolve(),
        S / "rua_units/listening.py",
        S / "rua_units/phrases.py",
    ]
    return dict(
        source=digest(evidence),
        cases=digest([asdict(x) for x in batch()]),
        design=sha256((HERE / "PLAN.md").read_bytes()).hexdigest(),
        vocabulary=VOCABULARY,
        sources={
            str(p.relative_to(S)): sha256(p.read_bytes()).hexdigest() for p in scripts
        },
    )


def listen(model, pcm):
    out = []
    listener = Listener(model)

    def emit(k, t):
        out.append(dict(index=i, event=k, text=t))

    for i, x in enumerate(np.pad(pcm, (0, 20 * BLOCK)).reshape((-1, BLOCK))):
        listener.feed(x.astype(np.float32) / 32768, emit)
    final = [x["text"] for x in out if x["event"] == "final"]
    return dict(
        events=out, words=final, cm=magnitude(final[0]) if len(final) == 1 else None
    )


def summary(rows):
    counts = {}
    for arm in ARMS:
        matrix = {}
        for r in rows:
            got = r[arm]["cm"]
            key = r["reference"]["cm"]
            if key is None:
                result = "refuse" if got is None else "false_accept"
            else:
                result = "miss" if got is None else "correct" if key == got else "wrong"
            for group in (
                r["reference"]["kind"],
                "negative" if key is None else "positive",
            ):
                matrix.setdefault(group, Counter())[result] += 1
        counts[arm] = {k: dict(v) for k, v in matrix.items()}
    shifts = {}
    for r in rows:
        cm = r["reference"]["cm"]
        name = "negative" if cm is None else "positive"
        ok = [r[k]["cm"] == cm for k in ARMS]
        shifts.setdefault(name, [0, 0])[0] += int(ok == [False, True])
        shifts[name][1] += int(ok == [True, False])
    return dict(counts=counts, changes=shifts)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", type=Path, default=S.parent / ".runtime/speech")
    ap.add_argument("--report", type=Path, default=HERE)
    ap.add_argument("--sign", action="store_true")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    plan = design()
    spec = args.report / "speech-protocol.json"
    if args.sign:
        if args.write:
            ap.error("Sign before recognition")
        args.report.mkdir(exist_ok=True, parents=True)
        store(spec, dict(when=datetime.now(timezone.utc).isoformat(), plan=plan))
        print(digest(read(spec)))
        return
    frozen = read(spec)
    if digest(plan) != digest(frozen["plan"]):
        raise ValueError("Protocol mismatch")
    models = {k: decoder(args.models, k) for k in ARMS}
    synth = echo.renderer(args.models)
    rows = []
    for i, utterance in enumerate(batch()):
        audio = synth(utterance.words, utterance.speaker, utterance.speed)
        payload = {k: listen(models[k], audio) for k in ARMS[:: (-1) ** i]}
        rows.append(
            dict(
                reference=asdict(utterance),
                pcm=pcm_digest(audio),
                packets=len(audio) // BLOCK,
                **payload,
            )
        )
        if i % 20 == 19:
            print("processed", i + 1, flush=True)
    if digest(plan) != digest(design()):
        raise ValueError("Sources changed during experiment")
    result = dict(protocol=digest(frozen), summary=summary(rows), rows=rows)
    file = args.report / "speech.json"
    if args.write:
        store(file, result)
    if read(file) != result:
        raise ValueError("Changed recognition")
    print(result["summary"])


if __name__ == "__main__":
    main()
