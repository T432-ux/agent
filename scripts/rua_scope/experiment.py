"""Freeze a text-only specification check before the distant-layout run."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [
    str(HERE.parent),
    str(HERE.parent / "rua_stream"),
    str(HERE.parent / "rua_transfer"),
]
from rua_scope import contract  # noqa:E402
from rua_scope.contrasts import PAIRS  # noqa:E402
from rua_scope.reader import reader  # noqa:E402
from rua_runs import store, begin  # noqa:E402
from verify_rua_transfer import ROOT, read, digest, fingerprint  # noqa:E402

SEED = 73655
ORIGIN = ROOT / "docs/agent-rua/unified"
EARLY = ("27b-dev", "27b-mixed-00", "27b-transfer")


def sources():
    return {
        str(p.relative_to(ROOT)): fingerprint(p)
        for p in [
            *sorted(HERE.glob("*.py")),
            HERE.parent / "rua_runs.py",
            HERE.parent / "rua_stream/decide.py",
            HERE.parent / "rua_transfer/serve_models.py",
            HERE.parent / "rua_focus/reader.py",
            HERE.parent / "rua_revision/checkpoint.py",
        ]
    }


def manifest(source, model):
    summaries = read(source / "summary.json")["batches"]
    words = sorted({r["language"] for k in EARLY for r in summaries[k]["rows"]})
    checks = [u for _, en, zh in PAIRS for u in (en, zh)]
    assert len(checks) == 60 and not set(words) & set(checks)
    cases = words + checks
    assert len(cases) == len(set(cases))
    random.Random(SEED).shuffle(cases)
    return dict(
        model=model,
        service=reader.version(model),
        sources=sources(),
        seed=SEED,
        cases=cases,
        approach="Use text alone, once per unique instruction. No examples or success feedback. Treat B and R as narrow picker claims. If a verified picker and the requested endpoint disagree, withdraw. Only use an already scheduled visual continuation on mismatch, never otherwise. No new physical trajectories. Also evaluate an independent withdrawal-only condition. Development and previous transfer layouts are exploratory. Check unchanged wording on layouts 45 through 49 separately. The 60 synthetic contrasts are hand-written diagnostic prompts, not benchmark trials.",
        target_groups=[*EARLY, "27b-mixed-45"],
        output_classes=contract.LETTERS,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=ORIGIN)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--protocol", type=Path, required=True)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--model", choices=reader.checkpoint.PROFILES, required=True)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    m = manifest(a.source, a.model)
    if a.register:
        store(a.protocol, dict(when=datetime.now(timezone.utc).isoformat(), plan=m))
        print(len(m["cases"]), digest(m))
    else:
        if not a.out or not a.server or m != read(a.protocol)["plan"]:
            raise ValueError("Need a matching contract and reader")
        reader.verify(a.model, a.server)
        start = begin(a.out, m, a.resume)
        for i, words in enumerate(m["cases"][start:], start):
            if sources() != m["sources"]:
                raise RuntimeError("Changed reader")
            p = a.out / f"{i:03}"
            p.mkdir()
            body = contract.packet(words, reader.ALIAS)
            answer = reader.ask(body)
            if answer["text"] not in tuple(contract.LETTERS):
                raise ValueError("Not an endpoint class")
            store(p / "record.json", answer)
            print(
                i,
                answer["text"],
                round((answer["end"] - answer["sent"]) / 1e6),
                flush=True,
            )
