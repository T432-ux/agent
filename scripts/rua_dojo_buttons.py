"""Compare four command interfaces on identical public development frames.

Only the model is queried. No simulator step and no robot action in this test.
"""

import argparse
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime, timezone
import statistics
from collections import Counter

from rua_dojo.protocol import ROOT, digest, read
from rua_revision.checkpoint import profile, spec, verify
from verify_rua_dojo import colour_order

HERE = Path(__file__).resolve()
REPORT = ROOT / "docs/agent-rua/dojo/buttons"
STYLES = ("tags", "legend", "menu", "members")


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False, indent=2)
        f.write("\n")


def plan(folder):
    src = [
        "rua_dojo/" + p + ".py"
        for p in ("vision", "arm", "intent", "menu", "readout", "membership")
    ]
    src.extend(["rua_stream/decide.py", "rua_revision/checkpoint.py", HERE.name])
    return dict(
        sources={k: fingerprint(HERE.parent / k) for k in src},
        rows=read(folder / "input.json"),
        sensors=fingerprint(folder / "head.npz"),
        order=[[(i + j) % 4, i] for i in range(5) for j in range(4)],
        styles=list(STYLES),
        criterion="Exact selected colour order on all five previously inspected layouts. All model errors or abstentions count as misses. No model-dependent frame or prompt selection. No physical credit.",
    )


def set_paths():
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_transfer", "scripts/rua_stream")
    ]
    import cv2

    cv2.setNumThreads(1)


def register(folder, base):
    set_paths()
    import numpy as np
    import rua_dojo.vision as vision

    p = read(base / "protocol.json")["protocol"]
    assert len(p["layouts"]) == 5 and p["development_ids"] == list(range(5))
    records = []
    frames = {}
    for i in range(5):
        place = base / f"{i:03d}"
        with (place / "policy.jsonl").open("rb") as f:
            row = json.loads(f.readline())
        with np.load(place / "rgb-0000.npz", allow_pickle=False) as data:
            img = data["cam_head"]
        assert img.shape == (480, 640, 3) and img.dtype == np.uint8
        assert (
            row["tick"] == 0
            and hashlib.sha256(img.tobytes()).hexdigest() == row["images"]["cam_head"]
        )
        objects = row["events"][0]["surfaces"]
        observed = vision.detect(img)
        assert digest({k: p.dump() for k, p in observed.items()}) == digest(objects)
        records.append(
            dict(
                image=row["images"]["cam_head"],
                instruction=row["instruction"],
                source=base.name,
                row=i,
                layout=p["layouts"][i],
                objects=objects,
            )
        )
        frames[f"view{i}"] = img
    folder.mkdir(parents=True, exist_ok=False)
    save(folder / "input.json", records)
    with (folder / "head.npz").open("xb") as f:
        np.savez_compressed(f, **frames)
    save(
        folder / "plan.json",
        dict(registered=datetime.now(timezone.utc).isoformat(), protocol=plan(folder)),
    )


def message(style, img, items, instruction, release):
    from rua_dojo.intent import packet
    from rua_dojo.membership import constrain

    body, photo = packet(
        img,
        items,
        instruction,
        profile(release),
        style="menu" if style == "members" else style,
    )
    if style == "members":
        constrain(body, items, instruction)
    return body, photo


def solve(folder, model, server=None, replay=False):
    locked = read(folder / "plan.json")
    current = plan(folder)
    assert locked["protocol"] == current
    endpoint = spec(model)
    if server:
        assert verify(model, server) == endpoint
    output = folder / (model + ".json")
    earlier = None if server else read(output)
    if server and output.exists():
        raise FileExistsError(output)
    if server or replay:
        set_paths()
        import numpy as np
        from rua_dojo.vision import detect
        from rua_stream.decide import complete

        with np.load(folder / "head.npz", allow_pickle=False) as pack:
            images = [pack[f"view{i}"] for i in range(5)]
    cases = []
    for j, (style_id, i) in enumerate(current["order"]):
        style = STYLES[style_id]
        obs = current["rows"][i]
        if server or replay:
            img = images[i]
            assert hashlib.sha256(img.tobytes()).hexdigest() == obs["image"]
            items = detect(img)
            assert digest({k: v.dump() for k, v in items.items()}) == digest(
                obs["objects"]
            )
            params, photo = message(style, img, items, obs["instruction"], model)
            raw = json.dumps(params, ensure_ascii=False, separators=(",", ":")).encode()
            sig = hashlib.sha256(raw).hexdigest()
        if server:
            q = dict(image=photo, **complete(params, profile(model)))
        else:
            q = earlier["cases"][j]["response"]
        if server or replay:
            assert (photo, sig) == (q["image"], q["request_sha256"])
        assert q["sent"] <= q["first"] <= q["end"] and 0 < q["output_tokens"] <= 14
        assert all(len(bytes.fromhex(q[k])) == 32 for k in ("image", "request_sha256"))
        from rua_dojo.intent import parse
        from rua_dojo.arm import Blocked
        from types import SimpleNamespace

        events = [dict(event="initial", surfaces=obs["objects"])]
        try:
            program = parse(
                q["text"], {k: SimpleNamespace(**v) for k, v in obs["objects"].items()}
            )
            events.append(
                dict(
                    event="program",
                    operation=program.operator,
                    order=list(program.refs),
                )
            )
        except Blocked:
            pass
        c = colour_order(obs["instruction"], events)
        cases.append(dict(style=style, index=i, response=q, diagnosis=c))
        if server:
            print(model, style, i, q["text"], c["matched"], flush=True)
    assert Counter((c["index"], c["style"]) for c in cases) == Counter(
        (i, n) for i in range(5) for n in STYLES
    )
    assert all(
        len({r["response"]["image"] for r in cases if r["index"] == i}) == 1
        for i in range(5)
    )
    summary = {}
    for k in STYLES:
        rows = [r for r in cases if r["style"] == k]
        cost = [(r["response"]["end"] - r["response"]["sent"]) / 1e6 for r in rows]
        summary[k] = dict(
            n=len(rows),
            matched=sum(r["diagnosis"]["matched"] for r in rows),
            p50_ms=round(statistics.median(cost), 3),
        )
    final = dict(
        plan=digest(locked),
        release=model,
        server=endpoint,
        cases=cases,
        summary=summary,
    )
    if server:
        save(output, final)
    assert final == read(output)
    print(model, summary)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Audit requires assertions")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--folder", type=Path, default=REPORT)
    ap.add_argument(
        "--register", type=Path, help="Source directory for the initial five layouts"
    )
    ap.add_argument("--model", choices=("4b", "27b", "fast"), nargs="+")
    ap.add_argument("--server", type=Path)
    ap.add_argument("--replay", action="store_true")
    a = ap.parse_args()
    if a.register:
        if a.server or a.model:
            ap.error("Registration is separate from collection")
        register(a.folder, a.register)
    else:
        if not a.model or (a.server and len(a.model) != 1):
            ap.error("One server for each collection")
        for model in a.model:
            solve(a.folder, model, a.server, a.replay)
