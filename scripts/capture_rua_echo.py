"""Recreate the same spoken correction under two measured directions of travel.

The renderer sees a fully archived response stream. It never generates actions.
"""

from hashlib import sha256
from pathlib import Path
import argparse
import json
import lzma

import cv2
import numpy as np

import run_rua_echo as source
from rua_echo.episode import run
from rua_echo.judge import score
from rua_echo.sound import clips, BLOCK
from rua_relative.pairs import replay_ask
from rua_relative.protocol import digest, read
from rua_runs import store

KEY = "new-cpu4-paced"
NAMES = ("out", "mirror")
FIRST = 135


def read_group(raw=None):
    if raw:
        return read(raw / "000/record.json")
    archive = source.REPORT / (KEY + ".jsonl.xz")
    result = read(source.REPORT / (KEY + ".json"))
    if sha256(archive.read_bytes()).hexdigest() != result["sha256"]:
        raise ValueError("Episode archive mismatch")
    with lzma.open(archive) as data:
        return json.loads(next(data))


def select(group):
    rows = {
        s.variant: (s, row["track"])
        for s, row in zip(source.unit("new")[0], group, strict=True)
    }
    two = [rows[k] for k in NAMES]
    p, q = [r["public"] for _, r in two]
    if (
        two[0][0].case.edit != two[1][0].case.edit
        or p["proposal"] != q["proposal"]
        or p["audio"]["clips"] != q["audio"]["clips"]
        or p["audio"]["schedule"] != q["audio"]["schedule"]
        or p["commands"][:220] != q["commands"][:220]
        or [r["score"]["path"] for _, r in two] != [["D", "U"], ["U", "D"]]
        or not all(
            r["score"]["passed"]
            and r["score"]["observed"] == r["score"]["path"]
            and r["public"]["request"]["reply"]["text"] == "first 16"
            for _, r in two
        )
    ):
        raise ValueError("Invalid illustration")
    return two


def track(audio, data):
    r = audio["record"]
    emitted = {}
    for turn in r["injections"]:
        emitted[turn["kind"]] = next(
            i for i, b in enumerate(r["blocks"]) if b["read"] >= turn["at"]
        )
    pcm = {k: np.zeros(len(r["blocks"]) * BLOCK, dtype="<i2") for k in emitted}
    for k, seq in pcm.items():
        start = emitted[k]
        value = data[k].reshape(-1, BLOCK)
        for j, seg in enumerate(value):
            if k == "reply" and r["blocks"][start + j]["output"] is None:
                break
            seq[(start + j) * BLOCK : (start + j + 1) * BLOCK] = seg
    return pcm, emitted


def collect(root, raw, models):
    protocol = read(source.REPORT / "protocol.json")
    if digest(source.design()) != digest(protocol["design"]):
        raise ValueError("Unknown implementation")
    render = source.renderer(models)
    decoder = source.recognizer(models, protocol["design"]["speech"]["preset"])
    group = read_group(raw)
    rows = select(group)
    root.mkdir(parents=True)
    metadata = []
    for name, (scene, row) in zip(NAMES, rows, strict=True):
        folder = root / name
        folder.mkdir()
        public = row["public"]
        audio = clips(scene, render)
        if score(scene, public, row["private"], audio, decoder) != row["score"]:
            raise ValueError("Reconstruction changed speech or success")
        pcm, when = track(public["audio"], audio)
        for key, arr in pcm.items():
            if name == NAMES[0]:
                (root / (key + ".s16")).write_bytes(arr.tobytes())
            else:
                main = np.fromfile(root / (key + ".s16"), dtype="<i2")
                ns = min(main.size, arr.size)
                if (
                    not np.array_equal(main[:ns], arr[:ns])
                    or main[ns:].any()
                    or arr[ns:].any()
                ):
                    raise ValueError("The paired audio is different")
        replies = [public["proposal"], public["request"]["reply"]]
        ask = replay_ask({x["request_sha256"]: x for x in replies})
        _, _, wanted, cm = scene.case.changed
        positions = []

        def frame(world, arm, t, at, update):
            if t < FIRST:
                return
            rgb, _, k, pose = world.view()

            def project(xy):
                a = pose[:3, :3].T @ (np.r_[xy, 0.021] - pose[:3, 3])
                return ((k @ a)[:2] / a[2]).tolist()

            obs = (
                update.history.observations[-1]
                if update is not None and update.history.observations
                else None
            )
            prev = None if not obs or not obs["xy"] else project(obs["xy"])
            goal = next(
                (e["target"] for e in reversed(arm.events) if e["event"] == "redirect"),
                None,
            )
            positions.append(
                dict(
                    tick=t,
                    latest=prev,
                    goal=None if goal is None else project(goal[:2]),
                )
            )
            eye = world.view("front", depth=False)
            if not cv2.imwrite(
                str(folder / f"{t:04d}.png"), np.hstack((rgb, eye))[:, :, ::-1]
            ):
                raise ValueError("Frame write failed")

        p, v = run(
            scene,
            public["mode"],
            public["alias"],
            ask,
            audio,
            None,
            paced=True,
            history=public,
            record=frame,
        )
        if digest([p, v]) != digest([public, row["private"]]):
            raise ValueError("Different control replay")
        metadata.append(
            dict(
                name=name,
                example=scene.case.index,
                record=digest(row),
                direction=wanted,
                distance=cm,
                frames=positions,
                injections=when,
                score=row["score"],
            )
        )
        print(name, len(positions), when, flush=True)
    store(
        root / "measurements.json",
        dict(first=FIRST, group=digest(group), rows=metadata),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--models", type=Path, default=Path(".runtime/speech"))
    a = ap.parse_args()
    cv2.setNumThreads(1)
    collect(a.out, a.raw, a.models)


if __name__ == "__main__":
    main()
