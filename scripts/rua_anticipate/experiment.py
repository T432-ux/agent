"""A paired online Mandarin simulation of early inference with late actuation."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_listen import experiment as factors  # noqa:E402
from rua_anticipate.worker import play  # noqa:E402

live = factors.live
SPLITS = ("dev", "rephrase", "pause")
GAP_BLOCKS = 9


def voices(root):
    import numpy as np

    single = live.renderer(root)

    def synth(text, voice=4, speed=1.0):
        # This delimiter exists only in the fixture. The agent never sees boundaries.
        a, sep, b = text.partition("|")
        first = single(a, voice, speed)
        if not sep:
            return first
        assert b and "|" not in b
        pad = np.zeros(GAP_BLOCKS * 320, dtype="<i2")
        return np.concatenate([first, pad, single(b, voice, speed)])

    return synth


def pauses(cases):
    """A plausible standalone first clause is overturned late, while still speaking."""
    colors = {"yellow": "黄色", "purple": "紫色", "orange": "橙色"}
    for c in cases:
        if c["family"] not in ("hold", "tray"):
            continue
        alt = c["family"] == "tray"
        trays = c["layout"]["trays"]
        first, last = (colors[trays[i]["color"]] for i in (1 - c["tray"], c["tray"]))
        text = f"改用{first}托盘。|" + (
            f"不对，改用{last}托盘。" if alt else "请马上停止。"
        )
        yield c | dict(name="pause-" + c["name"], follow=text)


def sources():
    return factors.sources() | {
        str(p.relative_to(live.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(HERE.glob("*.py"))
    }


def manifest(profile, split, synth):
    if split not in SPLITS:
        raise ValueError(split)
    m = factors.manifest(
        "dev" if split == "dev" else "rephrase", profile, "both", synth
    )
    original = m["cases"]
    if split != "rephrase":
        extended = list(pauses(original))
        for case in extended:
            case["clips"] = [
                live.digest(synth(case[k], case["voice"], case["speed"]))
                for k in ("first", "follow")
            ]
        original = (original if split == "dev" else []) + extended
    # AB / BA within the same layout and utterance. No regime is always warmed second.
    m.update(
        split=split,
        cases=[c for c in original for _ in range(2)],
        draft=[bool((i + j) % 2) for i in range(len(original)) for j in range(2)],
    )
    m["version"].update(
        sources=sources(),
        gap_blocks=GAP_BLOCKS,
        max_calls=5,
        authorization="final text only with rechecked observation, prefix and controller context",
    )
    return m


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--models", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--profile", choices=("27b", "4b"), default="27b")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--protocol", type=Path)
    ap.add_argument("--server", type=Path)
    ap.add_argument("--split", choices=SPLITS)
    ap.add_argument("--resume", action="store_true")
    a = ap.parse_args()
    live.cv2.setNumThreads(1)
    synth = voices(a.models)
    if a.register:
        groups = {
            f"{a.profile}-{s}": live.hash_data(manifest(a.profile, s, synth))
            for s in SPLITS
        }
        reg = dict(when=datetime.now(timezone.utc).isoformat(), groups=groups)
        live.rua_runs.store(a.out, reg)
        print(groups)
        return
    if not a.server or not a.split or not a.protocol:
        ap.error("Missing simulation configuration")
    if live.verify(a.profile, a.server) != live.spec(a.profile):
        raise ValueError("Unexpected deployment")
    m = manifest(a.profile, a.split, synth)
    key = f"{a.profile}-{a.split}"
    if live.hash_data(m) != json.loads(a.protocol.read_bytes())["groups"].get(key):
        raise ValueError("Missing or changed protocol")
    decoder = factors.domain.recognizer(a.models, "both")
    start = live.rua_runs.begin(a.out, m, a.resume)
    for i, c in enumerate(m["cases"][start:], start):
        if sources() != m["version"]["sources"]:
            raise ValueError("Source changed")
        folder = a.out / f"{i:03}"
        folder.mkdir()
        r = play(c, a.profile, m["draft"][i], decoder, synth)
        live.rua_runs.store(folder / "record.json", r)
        print(
            i,
            c["name"],
            m["draft"][i],
            r["status"],
            len(r["calls"]),
            [q["id"] for q in r["calls"] if q["draft"] and q["accepted"]],
            flush=True,
        )
    if sources() != m["version"]["sources"]:
        raise ValueError("Source changed")


if __name__ == "__main__":
    main()
