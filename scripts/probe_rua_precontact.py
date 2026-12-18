"""Replay two development checks from public cameras and existing language receipts."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
from probe_rua_timeline import cases, images, picture
from report_rua_stage6 import ledger
from rua_precontact.check import measure
from rua_revised.readback import decide, observe
from verify_rua_stage6 import load, REPORT

STUDIES = (
    "sense-stack-27b",
    "sense-clutter-27b",
    "sense-patterns-27b",
    "margins-first-27b",
)


def tracking():
    def history(name):
        path = REPORT / (name + "-probe") / "answers.jsonl"
        return [json.loads(line) for line in path.read_bytes().splitlines()]

    views = list(images())
    pairs = {(r["source"], r["condition"]): r for r in history("paired")}
    assert len(pairs) == 21
    rows = zip(cases(), history("sighting"), history("timeline"), strict=True)
    for n, ((i, kind, words, role, press), original, timeline) in enumerate(rows):
        for prior in (original, timeline):
            assert (prior["index"], prior["source"], prior["kind"]) == (n, i, kind)
        condition = kind if kind in ("open", "empty") else "raised"
        closed, now = [picture(views[i][key][0]) for key in ("closed", condition)]
        signal = observe(closed, now)
        pair = pairs[i, condition]
        assert all(signal[k] == v for k, v in pair["appearance"].items())
        audit = original["receipts"]
        # Reuse the two original texts. There is no new call or latency claim.
        logged = dict(visual=signal, operation=audit["operation"], final=audit["final"])
        proposal, _ = decide(closed, now, words, "27b", log=logged)
        target = None if role == "reject" else dict(scope=role, press=press == "end")
        status = (
            "correct"
            if proposal == target
            else "stopped"
            if proposal is None
            else "wrong"
        )
        yield dict(
            index=n,
            source=i,
            kind=kind,
            words=words,
            requested=role,
            tap=press,
            view=condition,
            original_four_views=timeline["receipts"]["visual"]["text"],
            dedicated_four_views=audit["visual"]["text"],
            paired=pair["receipt"]["text"],
            local=signal["text"],
            matching_patches=signal["patches"],
            median_delta=signal["median"],
            upper_delta=signal["upper"],
            operation=audit["operation"]["text"],
            final=audit["final"]["text"],
            decision=(proposal or {}).get("scope", "stop"),
            status=status,
            closed_sha256=signal["closed_sha256"],
            current_sha256=signal["current_sha256"],
        )


def pixels(root, name, i, row, cam):
    if (root / ("resumed-" + name) / name).is_dir():
        root = root / ("resumed-" + name)
    frame = root / name / f"{i:03d}" / f"rgb-{row['tick']:04d}.npz"
    with np.load(frame, allow_pickle=False) as f:
        rgb = f[cam]
    assert row["saved"] and sha256(rgb.tobytes()).hexdigest() == row["images"][cam]
    return rgb


def show_case(root, write):
    name = STUDIES[-1]
    data, _ = load(name)
    for label, tick, camera in (
        ("table", 28, "cam_head"),
        ("approach", 151, "cam_right_wrist"),
        ("closed", 166, "cam_right_wrist"),
    ):
        row = data["policy"][2][tick]
        assert row["tick"] == tick
        key = "brush-" + label
        path = REPORT / "views" / (key + ".png")
        if write and not path.exists():
            rgb = pixels(root, name, 2, row, camera)
            ok, buffer = cv2.imencode(".png", rgb[:, :, ::-1])
            assert ok
            with path.open("xb") as f:
                f.write(buffer.tobytes())
        assert sha256(picture(key).tobytes()).hexdigest() == row["images"][camera]


def approaches(root):
    for name in STUDIES:
        data, _ = load(name)
        for i, rows in enumerate(data["policy"]):
            bind = None
            for row in rows:
                for event in row["events"]:
                    if event["event"] == "bind":
                        bind = event
                    if event["event"] != "arrive" or event["phase"] != "approach":
                        continue
                    assert bind
                    side = bind["side"]
                    cam = "cam_" + side + "_wrist"
                    rgb = pixels(root, name, i, row, cam)
                    obs = {"state": row["state"], "vision": {cam: {"color": rgb}}}
                    leg = SimpleNamespace(
                        arm=SimpleNamespace(side=side),
                        source=SimpleNamespace(**bind["source"]),
                        pick=SimpleNamespace(**bind["pick"]),
                    )
                    evidence = measure(obs, leg)
                    yield dict(
                        group=name,
                        layout=i,
                        tick=row["tick"],
                        camera=cam,
                        confirmed=int(evidence["confirmed"]),
                        visible_percent="|".join(map(str, evidence["visible_percent"])),
                        offsets="|".join(map(str, evidence["offsets"])),
                        rgb_sha256=row["images"][cam],
                    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path, help="Raw or unpacked camera folder")
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write and not args.local:
        parser.error("Rebuilding the approach table requires the camera folder")
    cv2.setNumThreads(1)
    show_case(args.local, args.write)
    rows = list(tracking())
    assert len(rows) == 38
    ledger("tracking.csv", rows, args.write)
    print(Counter((r["kind"], r["status"]) for r in rows))
    if args.local:
        trials = list(approaches(args.local))
        assert len(trials) == 46
        ledger("precontact.csv", trials, args.write)
        print(Counter(r["confirmed"] for r in trials))


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    main()
