"""Retrieve an unmodified displayed frame and check it against the policy receipt."""

import argparse
from hashlib import sha256
from io import BytesIO
import json
import lzma
from pathlib import Path
import sys

S = Path(__file__).resolve().parent
sys.path[:0] = [
    str(S / k)
    for k in (
        "rua_affordance",
        "rua_rim",
        "rua_transfer",
        "rua_compact",
        "rua_stream",
        "../src",
    )
]
from rua_runs import store  # noqa:E402

HERE = S.parent / "docs/agent-rua/unified/desk"
CASES = (4, 17, 84)


def examples(folder):
    source = folder / "episodes.jsonl.xz"
    expected = (folder / "episodes.jsonl.xz.sha256").read_text().split()[0]
    if sha256(source.read_bytes()).hexdigest() != expected:
        raise ValueError("Archive altered")
    with lzma.open(source) as stream:
        for line in stream:
            tag, manifest, _, records = json.loads(line)
            if tag != "27b-transfer":
                continue
            for task, (p, t, j) in zip(manifest["tasks"], records, strict=True):
                if task["index"] in CASES:
                    yield task, p["turns"][0], t["frames"][0], j["identity"]


def rebuild(photos, task, t, exposure, identity):
    from rua_focus.experiment import camera
    from catalog import Feature, Scene
    from commands import picture

    matched = [
        d
        for d in photos.glob("*/judge.json")
        if json.loads(d.read_bytes())["identity"] == identity
    ]
    if len(matched) != 1:
        raise ValueError("No unique reset")
    frame = camera(matched[0].parent)
    if (
        frame.fingerprint != exposure["fingerprint"]
        or task["state_sha256"] != identity["state_sha256"]
    ):
        raise ValueError("Different camera or placement")
    m = t["measured"]
    scene = Scene(
        m["table"], m["step"], {k: Feature(**v) for k, v in m["items"].items()}
    )
    buf = BytesIO()
    picture(frame, scene).save(buf, format="PNG")
    return buf.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=HERE)
    parser.add_argument("--photos", type=Path)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    if a.write and not a.photos:
        parser.error("Stored initial RGB-D exposures required")
    root = a.report / "examples"
    if a.write:
        root.mkdir(exist_ok=True)
    outputs = {}
    for task, turn, f, identity in examples(a.report):
        tag = f"{task['index']:03d}"
        target = root / (tag + ".png")
        img = (
            rebuild(a.photos, task, turn, f, identity)
            if a.photos
            else target.read_bytes()
        )
        if sha256(img).hexdigest() != turn["picture"]:
            raise ValueError("Different policy image")
        if a.write:
            with target.open("xb") as g:
                g.write(img)
        if img != target.read_bytes():
            raise ValueError("Changed stored display")
        outputs[tag] = dict(
            case=identity,
            exposure=f["fingerprint"],
            png=turn["picture"],
            buttons=turn["notes"],
            selection=turn["request"]["text"],
        )
    if sorted(map(int, outputs)) != list(CASES):
        raise ValueError("Missing episode")
    dest = root / "manifest.json"
    if a.write:
        store(dest, outputs)
    if json.loads(dest.read_bytes()) != outputs:
        raise ValueError("Altered template")
    print("Verified policy pictures", sorted(outputs))


if __name__ == "__main__":
    main()
