"""Report the physical path even when interpretation was interrupted and no score earned."""

import argparse
from hashlib import sha256
from math import dist
from pathlib import Path

import cv2
from probe_rua_precontact import pixels, picture
from report_rua_stage6 import ledger
from verify_rua_stage6 import load, REPORT

LABEL = "transit-held-27b"
FRAMES = (
    (0, 67, "cam_head", "lifted"),
    (0, 69, "cam_head", "switch"),
    (0, 81, "cam_head", "reverse"),
    (0, 118, "cam_head", "after"),
    (6, 135, "cam_left_wrist", "closed"),
    (6, 149, "cam_left_wrist", "waiting"),
    (6, 150, "cam_left_wrist", "stop"),
)


def verify(data, root, write):
    for i, t, cam, alias in FRAMES:
        name = "flight-" + alias
        row = data["policy"][i][t]
        path = REPORT / "views" / (name + ".png")
        if root:
            rgb = pixels(root, LABEL, i, row, cam)
            if write and not path.exists():
                ok, buf = cv2.imencode(".png", rgb[:, :, ::-1])
                assert ok
                with path.open("xb") as f:
                    f.write(buf.tobytes())
        assert sha256(picture(name).tobytes()).hexdigest() == row["images"][cam]


def audit(data, scores):
    cases, trace = [], []
    for i, (rows, log, outcome) in enumerate(
        zip(data["policy"], data["client"], scores, strict=True)
    ):
        (t,) = [k for k, msg in enumerate(log[:-1]) if not msg["valid"]]
        when = log[-1]["change"]["accepted"]
        scene = [m["scene"] for m in log[:-1]] + [log[-1]["end"]]
        origin = scene[0]["objects"]
        actual = scene[t]["objects"]
        (moving,) = [k for k in range(2) if actual[k][2] - origin[k][2] > 0.03]
        other = 1 - moving
        (spare,) = [
            p
            for p in scene[0]["pads"]
            if all(dist(p[:2], obj[:2]) > 0.030 for obj in origin)
        ]
        current = actual[moving]
        spot = origin[moving]
        stale = [
            m
            for m in log[:-1]
            if m["generation"] == 0
            and m["committed"] is not None
            and m["committed"] >= when
        ]
        evidence = [
            e for row in rows for e in row["events"] if e["event"] == "appearance"
        ]
        assert evidence and t + 1 == evidence[0]["tick"]
        end = evidence[-1]["tick"]
        assert [e["tick"] for e in evidence] == list(range(t + 1, end + 1))
        wait = scene[t + 1 : end + 1]
        drift = max(dist(current, s["objects"][moving]) for s in wait)
        protected = max(dist(origin[other], s["objects"][other]) for s in wait)
        travel = dist(current[:2], spot[:2])
        last = dist(current[:2], scene[t - 1]["objects"][moving][:2])
        timing = outcome.get("midcourse")
        commands = [m for m in log[t + 1 : -1] if m["committed"] is not None]
        first = (commands[0]["committed"] - when) / 1e6 if commands else None
        if timing:
            assert outcome["hover_mm"] == round(1000 * drift, 4)
            assert outcome["travel_mm"] == round(1000 * travel, 4)
            assert timing["first_hold_ms"] == round(first, 3)
        cases.append(
            dict(
                layout=i,
                requested="/".join(outcome["key"]),
                strict=int(outcome["passed"]),
                at_tick=t,
                lift_mm=round(1000 * (current[2] - spot[2]), 4),
                previous_step_mm=round(1000 * last, 4),
                travelled_mm=round(1000 * travel, 4),
                remaining_mm=round(1000 * dist(current[:2], spare[:2]), 4),
                drift_mm=round(1000 * drift, 4),
                other_drift_mm=round(1000 * protected, 4),
                old_commands_after_change=len(stale),
                first_hold_ms=round(first, 3) if first is not None else None,
                held_views=len(wait),
                least_matching_patches=min(e["patches"] for e in evidence),
                full_reply=int(timing is not None),
                commands_after_change=len(commands),
                first_motion_ms=(timing or {}).get("first_motion_ms"),
                reason=outcome["reason"],
            )
        )
        if i == 0:
            for j, (row, frame, m) in enumerate(
                zip(rows, scene[:-1], log[:-1], strict=True)
            ):
                pos = frame["objects"][moving]
                trace.append(
                    dict(
                        tick=j,
                        phase=row["phase"],
                        current_generation=m["generation"],
                        accepted=int(m["valid"]),
                        committed=int(m["committed"] is not None),
                        relative_ms=round((m["acquired"] - when) / 1e6, 3),
                        height_above_start_mm=round((pos[2] - spot[2]) * 1000, 4),
                        horizontal_from_start_mm=round(
                            dist(pos[:2], spot[:2]) * 1000, 4
                        ),
                        other_motion_mm=round(
                            dist(frame["objects"][other], origin[other]) * 1000, 4
                        ),
                        events="|".join(e["event"] for e in row["events"]),
                    )
                )
    return cases, trace


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cameras", type=Path)
    parser.add_argument("--write", action="store_true")
    a = parser.parse_args()
    if a.write and not a.cameras:
        parser.error("Original camera folder required")
    data, scores = load(LABEL)
    verify(data, a.cameras, a.write)
    trials, path = audit(data, scores)
    ledger("travel.csv", trials, a.write)
    ledger("return-path.csv", path, a.write)
