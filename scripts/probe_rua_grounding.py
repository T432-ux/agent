"""Test visual proposals on frozen camera evidence. No commands, no simulator."""

import argparse
from collections import Counter
from hashlib import sha256
from itertools import permutations
import json
import lzma
from math import dist
import os
from pathlib import Path

from probe_rua_terms import (
    HERE,
    REPORT,
    check,
    checkpoint,
    digest,
    fingerprint,
    picture,
    read,
    setting,
)
from rua_dojo.arm import Blocked
from rua_grounding import boxes
from rua_steady.protocol import sources
from rua_uncover.protocol import source_tree

# Human readings of approximate centres in the archived original 640x480 views.
# Used after the model has replied. These are not metric pose annotations.
CENTRES = {
    "wood": [
        [(119, 230), (213, 217), (464, 214)],
        [(163, 222), (175, 284), (279, 202)],
        [(122, 238), (374, 213), (432, 270)],
        [(121, 223), (346, 202), (386, 229)],
        [(140, 242), (171, 241), (514, 210)],
        [(191, 273), (358, 225), (383, 222)],
    ],
    "objects": [
        [(294, 217), (477, 227), (527, 233)],
        [(388, 258), (461, 226), (517, 278)],
        [(193, 280), (249, 206), (284, 223)],
    ],
    "patterns": [
        [(259, 220), (321, 222), (359, 220)],
        [(268, 202), (434, 204), (532, 256)],
        [(125, 208), (287, 203), (407, 205)],
    ],
    "pickup": [[(443, 234)]],
}


def source():
    for prefix, tag in (
        ("wood", "peers-stack-27b"),
        ("objects", "forms-stack-new-27b"),
        ("patterns", "peers-random-27b"),
        ("pickup", "forms-pickup-new-27b"),
    ):
        data = json.loads(
            lzma.decompress((REPORT / tag / "episodes.jsonl.xz").read_bytes())
        )
        for j, targets in enumerate(CENTRES[prefix]):
            lift = prefix == "pickup"
            i = 2 if lift else j
            name = f"{prefix}-{i:02d}"
            row = data["policy"][i][0 if lift else 28]
            sha = sha256(picture(name).tobytes()).hexdigest()
            assert row["images"]["cam_head"] == sha
            yield dict(
                view=name,
                sha=sha,
                skill="H" if lift else "S",
                text=row["instruction"],
                centres=targets,
            )


def assess(text, case):
    try:
        items = boxes.read(text, case["skill"])
    except Blocked as exc:
        return dict(reason=str(exc), matched=False)
    if len(items) != len(case["centres"]):
        return dict(reason="count", matched=False)
    deviation = min(
        max(dist(p[:2], q) for p, q in zip(items, order, strict=True))
        for order in permutations(case["centres"])
    )
    return dict(
        max_pixels=round(deviation, 3),
        matched=deviation <= (16 if case["skill"] == "H" else 10),
    )


def run(a):
    files = sources() | source_tree(HERE / "rua_grounding")
    for f in (Path(__file__), HERE / "probe_rua_terms.py"):
        files["scripts/" + f.name] = sha256(f.read_bytes()).hexdigest()
    spec = dict(
        schema="rua-point-1",
        deployment=checkpoint.spec("27b"),
        placement=setting(),
        sources=files,
        inputs=list(source()),
    )
    stamp = digest(spec)
    print("Registration", stamp, flush=True)
    if a.register:
        return
    out = REPORT / "grounding-probe"
    if a.generate or a.resume:
        assert stamp in (REPORT / "PLAN.md").read_text()
        server = Path(os.environ["RUA_SERVER"])
        checkpoint.verify("27b", server)
        status = check(server)
        assert status["setting"] == spec["placement"]
        if a.generate:
            out.mkdir()
            (out / "protocol.json").write_text(
                json.dumps(spec, ensure_ascii=False) + "\n"
            )
            (out / "study.json").write_text(json.dumps(status) + "\n")
            (out / "answers.jsonl").touch(exist_ok=False)
    assert digest(read(out / "protocol.json")) == stamp
    assert read(out / "study.json")["setting"] == setting()
    log = out / "answers.jsonl"
    prefix = log.read_bytes()
    assert not prefix or prefix.endswith(b"\n")
    entries = list(map(json.loads, prefix.splitlines()))
    assert len(entries) <= len(spec["inputs"])
    counts = Counter()
    for i, case in enumerate(spec["inputs"]):
        args = (picture(case["view"]), case["text"], "27b", case["skill"])
        if i < len(entries):
            result = entries[i]["answer"]
        else:
            assert a.generate or a.resume
            result = boxes.propose(*args)
        body, image = boxes.packet(*args)
        assert (
            result["request_sha256"] == fingerprint(body)
            and result["image_sha256"] == image
        )
        assert (
            result["sent"] <= result["first"] <= result["end"]
            and result["output_tokens"] > 0
        )
        row = dict(
            view=case["view"], answer=result, result=assess(result["text"], case)
        )
        if i < len(entries):
            assert row == entries[i]
        else:
            with log.open("a") as f:
                print(json.dumps(row, allow_nan=False), file=f)
        print(row["view"], row["result"], flush=True)
        counts[(case["view"].split("-")[0], row["result"]["matched"])] += 1
    assert log.read_bytes().startswith(prefix)
    print(dict(counts))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    for option in ("--register", "--generate", "--resume"):
        group.add_argument(option, action="store_true")
    run(parser.parse_args())
