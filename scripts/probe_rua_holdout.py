"""Measure wrist appearance on revised runs without changing any action or score."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path

import cv2

from probe_rua_precontact import pixels, picture, REPORT, load, ledger
from rua_revised.sameness import consistency

LABEL = "revised-held-27b"


def controls(sequence, start, side):
    seen = [e for row in sequence[:start] for e in row["events"]]
    closed = [
        e["tick"] for e in seen if e["event"] == "grip" and e["stage"] == "closed"
    ][-1]
    approach = [
        e["tick"] for e in seen if e["event"] == "arrive" and e["phase"] == "approach"
    ][-1]
    assert 0 < approach < closed < start
    released = False
    after = None
    key = side + "_ee_joint_state"
    for row in sequence[start + 1 :]:
        events = row["events"]
        if any(e["event"] == "bind" for e in events):
            break
        arrivals = {e["phase"] for e in events if e["event"] == "arrive"}
        if "release" in arrivals:
            released = True
        elif (
            released
            and arrivals & {"withdraw", "clear"}
            and row["state"][key][0] > 0.97
        ):
            after = row["tick"]
            break
    return {
        "frozen": closed,
        "initial": 0,
        "approach": approach,
        "received": start,
        "released": after,
    }


def read_view(local, i, row, side, case, write):
    camera = f"cam_{side}_wrist"
    expected = row["images"][camera]
    if local:
        rgb = pixels(local, LABEL, i, row, camera)
    # Include the four new layouts' original test frames for compact review.
    if i >= 10:
        key = f"follow-{i}-{case}"
        path = REPORT / "views" / (key + ".png")
        if write and not path.exists():
            ok, buffer = cv2.imencode(".png", rgb[:, :, ::-1])
            assert ok
            with path.open("xb") as f:
                f.write(buffer.tobytes())
        rgb = picture(key)
        assert sha256(rgb.tobytes()).hexdigest() == expected
    return rgb


def study(local, write):
    data, results = load(LABEL)
    for rows, result in zip(data["policy"], results, strict=True):
        i = result["layout"]
        events = [e for row in rows for e in row["events"]]
        brakes = [e for e in events if e["event"] == "brake"]
        if not brakes:
            yield dict(layout=i, seen=int(i < 10), case="no_brake")
            continue
        (brake,) = brakes
        side, start = brake["side"], brake["tick"]
        held = result.get("lift_mm", 0) > 30 and result.get("hover_mm", 10) <= 5
        tests = controls(rows, start, side)
        checks = [e for e in events if e["event"] == "appearance"]
        camera = f"cam_{side}_wrist"
        anchor = rows[tests["frozen"]]
        by_case = {}
        for key, t in tests.items():
            if t is None:
                continue
            assert rows[t]["saved"]
            if local or i >= 10:
                by_case[key] = read_view(local, i, rows[t], side, key, write)
        if local:
            for check in checks:
                actual = pixels(local, LABEL, i, rows[check["tick"]], camera)
                recomputed = consistency(by_case["frozen"], actual)
                assert all(check[k] == v for k, v in recomputed.items())
        for key, t in tests.items():
            entry = dict(
                layout=i,
                seen=int(i < 10),
                case=key,
                tick=t,
                side=side,
                reference_sha256=anchor["images"][camera],
                observed_sha256=rows[t]["images"][camera] if t is not None else None,
            )
            if t is not None and (local or i >= 10):
                signal = consistency(by_case["frozen"], by_case[key])
                if key == "received" and checks:
                    assert all(checks[0][k] == v for k, v in signal.items())
                entry.update(
                    expected="unchanged_input"
                    if key == "frozen"
                    else ("held" if held else "unverified")
                    if key == "received"
                    else "open",
                    similar=int(signal["stable"]),
                    patches=signal["patches"],
                    p50=signal["median"],
                    p80=signal["upper"],
                )
            if key == "received":
                entry.update(
                    hover_checks=len(checks),
                    smallest_match=min((e["patches"] for e in checks), default=None),
                    largest_p50=max((e["median"] for e in checks), default=None),
                    largest_p80=max((e["upper"] for e in checks), default=None),
                )
            yield entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if args.write and not args.local:
        parser.error("Regeneration requires the complete camera bundle")
    cv2.setNumThreads(1)
    rows = list(study(args.local, args.write))
    if args.local:
        ledger("wrist-all.csv", rows, args.write)
    fresh = [r for r in rows if not r["seen"]]
    ledger("wrist-fresh.csv", fresh, args.write)
    print(
        Counter(
            (r["seen"], r["case"], r.get("similar"))
            for r in (rows if args.local else fresh)
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions are required")
    main()
