"""Independent pre-motion review, blind to prior execution and outcomes."""

import argparse
from datetime import datetime, timezone
from pathlib import Path
import random
import sys
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_focus import reader  # noqa:E402
from rua_palette.controls import OPS, candidates  # noqa:E402
from rua_runs import store, begin  # noqa:E402
from verify_rua_transfer import read, fingerprint, digest, ROOT  # noqa:E402

SEED = 103755
STYLE = ("whole", "detail", "foil")


def design(model, group):
    return dict(
        model=model,
        service=reader.version(model),
        actor=group,
        styles=list(STYLE),
        seed=SEED,
        sources={
            str(p.relative_to(ROOT)): fingerprint(p)
            for p in [
                *sorted(HERE.glob("*.py")),
                HERE.parent / "rua_stream/decide.py",
                HERE.parent / "rua_palette/controls.py",
            ]
        },
        rule="All proposals with one movement of an item, even if later refused. Use only the first view and public command. Review the source using the full view alone and with two crops. Also shift the brackets onto a nearby alternative if available. Never execute controls from this diagnostic. Count vetoed collateral movements, withdrawn confirmations and lost completions versus unchanged local results, including unreviewed cases. CPU latency is not the runtime of the GPU policy.",
    )


def subjects(record):
    from rua_focus.zoom import candidate, alternate

    action = candidate(record.get("program"))
    if not action:
        return None
    scene = record["initial"]
    items = {k: SimpleNamespace(**v) for k, v in scene["items"].items()}
    op = next(k for k, v in OPS.items() if v == action[0])
    allowed = candidates(items, scene["table"])[op][0]
    if action[1] not in allowed:
        raise ValueError("Invalid original proposal")
    return dict(
        source=action[1], other=alternate(action, items, allowed), action=action
    )


def schedule(proposals):
    cases = []
    for i, x in enumerate(proposals):
        if x:
            for style in STYLE:
                key = x["other" if style == "foil" else "source"]
                if key:
                    cases.append(dict(i=i, key=key, style=style))
    random.Random(SEED).shuffle(cases)
    return cases


def epoch(contracts, group):
    path = group / "manifest.json"
    actor = read(path)
    if contracts["actor"] != group.name:
        raise ValueError("Wrong actor group")
    public = [
        read(group / f"{i:03}" / "public.json") for i in range(len(actor["tasks"]))
    ]
    proposals = [subjects(p) for p in public]
    return dict(
        version=contracts,
        actor=digest(actor),
        proposals=proposals,
        cases=schedule(proposals),
    ), public


def packet(frame, public, case):
    from rua_focus.zoom import packet as build
    from catalog import pixel

    tag = case["key"]
    if frame.step != public["initial"]["step"] or frame.step != 10:
        raise ValueError("Different initial exposure")
    point = pixel(frame, SimpleNamespace(**public["initial"]["items"][tag]))
    b, h = build(
        public["instruction"], frame.rgb, point, case["style"] != "whole", reader.ALIAS
    )
    return b, dict(frame=frame.fingerprint, point=list(point), panel=h)


def camera(folder):
    import numpy as np
    from sensing import Frame

    with np.load(folder / "frame-00.npz", allow_pickle=False) as q:
        f = Frame(**{k: q[k] for k in q.files})
    return f


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", choices=reader.checkpoint.PROFILES)
    ap.add_argument("--register", nargs="+", choices=reader.checkpoint.PROFILES)
    ap.add_argument("--groups", nargs="+", required=True)
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--actors", type=Path)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    if a.register:
        study = {m + "-" + k: design(m, k) for m in a.register for k in a.groups}
        store(a.out, dict(when=datetime.now(timezone.utc).isoformat(), groups=study))
        print(len(study), digest(study))
        return
    if not all((a.server, a.protocol, a.model, a.actors)):
        ap.error("Missing review inputs")
    sys.path.insert(0, str(HERE.parent / "rua_affordance"))
    import suite

    suite.cv2.setNumThreads(1)
    reader.verify(a.model, a.server)
    reg = read(a.protocol)["groups"]
    for group in a.groups:
        key = a.model + "-" + group
        contract = reg[key]
        if design(a.model, group) != contract:
            raise ValueError("Protocol changed")
        source = a.actors / group
        m, public = epoch(contract, source)
        d = a.out / key
        pos = begin(d, m, d.exists() and a.resume)
        print(key, "reviews", len(m["cases"]), "starting", pos, flush=True)
        for j, c in enumerate(m["cases"][pos:], pos):
            if design(a.model, group) != contract:
                raise ValueError("Changed conditions")
            frame = camera(source / f"{c['i']:03}")
            query, signals = packet(frame, public[c["i"]], c)
            reply = reader.ask(query)
            if reply["text"] not in ("Y", "N", "X"):
                raise ValueError("Unexpected reply")
            folder = d / f"{j:03}"
            folder.mkdir()
            store(folder / "record.json", dict(signals=signals, answer=reply))
            print(
                key,
                j,
                c["i"],
                c["style"],
                reply["text"],
                round((reply["end"] - reply["sent"]) / 1e6),
                flush=True,
            )
        reader.verify(a.model, a.server)


if __name__ == "__main__":
    main()
