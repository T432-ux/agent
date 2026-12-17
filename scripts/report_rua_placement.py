"""Diagnose release error from separately recorded simulator positions, never used for planning."""

import argparse
from hashlib import sha256
import json
import lzma
from math import dist, hypot, isfinite
import sys
from types import SimpleNamespace

from report_rua_stage5 import STAGE, checked_groups, encode
from rua_dojo.protocol import ROOT, read
from verify_rua_stream import stats


def centre(state, side):
    """X5 link6 +X at the jaw centre, matching the 145 mm public geometry."""
    a, b, c, w, x, y, z = state[side + "_ee_pose"]
    n = hypot(w, x, y, z)
    assert 0.995 <= n <= 1.005 and all(map(isfinite, (a, b, c)))
    scale = 0.290 / n**2
    return (
        a + 0.145 - scale * (y * y + z * z),
        b + scale * (x * y + z * w),
        c + scale * (x * z - y * w),
    )


def mm(a, b):
    return round(1000 * dist(a[:2], b[:2]), 3)


def moves(label, index, rows, log):
    assert len(rows) == len(log) - 1
    origin = log[0]["scene"]
    ids = sorted(range(len(origin["objects"])), key=lambda i: origin["objects"][i][0])
    pads = sorted(origin["pads"])
    active = None
    for tick, (r, m) in enumerate(zip(rows, log[:-1], strict=True)):
        assert tick == r["tick"] == m["tick"]
        assert m["head"] == r["images"]["cam_head"]
        for e in r["events"]:
            if e["event"] == "transfer":
                assert active is None
                active = dict(
                    batch=label,
                    layout=index,
                    turn=e["turn"],
                    item=e["item"],
                    destination=e["destination"],
                )
                piece, pad = ids[e["item"]], pads[e["destination"]]
            if active is None:
                continue
            if e["event"] == "bind":
                active.update(
                    side=e["side"],
                    pick_tilt_rad=e["pick"]["tilt"],
                    place_tilt_rad=e["place"]["tilt"],
                    commanded=round(e["clamp"], 5),
                )
            if e["event"] == "placement":
                point = m["scene"]["objects"][piece]
                active.update(
                    placed_tick=tick,
                    placed_mm=mm(point, pad),
                    visual_mm=round(1000 * e["error"], 3),
                )
                assert (
                    active["lift_tick"] < active["carry_tick"] < active["deposit_tick"]
                )
                assert (
                    active["deposit_tick"]
                    < active["release_tick"]
                    < active["withdraw_tick"]
                    < tick
                )
                yield active
                active = None
        phase = r["phase"]
        if (
            active is not None
            and phase in ("lift", "carry", "deposit", "release", "withdraw")
            and phase + "_tick" not in active
        ):
            point = m["scene"]["objects"][piece]
            tcp = centre(r["state"], active["side"])
            active[phase + "_tick"] = tick
            if phase == "lift":
                active["opening_at_lift"] = round(
                    r["state"][active["side"] + "_ee_joint_state"][0], 5
                )
            if phase in ("carry", "deposit", "release"):
                active[phase + "_jaw_to_piece_mm"] = mm(tcp, point)
                active[phase + "_jaw_minus_piece_z_mm"] = round(
                    1000 * (tcp[2] - point[2]), 3
                )
            if phase in ("deposit", "release", "withdraw"):
                active[phase + "_mm"] = mm(point, pad)
                active[phase + "_jaw_to_pad_mm"] = mm(tcp, pad)


def group(folder):
    registry = read(folder / "study.json")
    archive = folder / "episodes.jsonl.xz"
    assert sha256(archive.read_bytes()).hexdigest() == registry["sha256"]
    with lzma.open(archive, "rt", encoding="utf8") as f:
        data = json.loads(f.readline())
        assert not f.read(1)
    label, rows, observations = data[0], data[3], data[6]
    assert registry["groups"] == [label]
    assert data[1]["protocol"]["task"] == "swap_blocks"
    result = [
        m
        for i, (raw, log) in enumerate(zip(rows, observations, strict=True))
        for m in moves(label, i, raw, log)
    ]
    print(label, len(result), "recorded placements")
    for key in ("deposit_mm", "release_mm", "withdraw_mm", "placed_mm"):
        print(" ", key, stats(r[key] for r in result))
    return result


def preflight():
    """Reconstruct both arm choices from the four earlier batches, without images."""
    sys.path[:0] = [
        str(ROOT / p) for p in ("src", "scripts/rua_stream", "scripts/rua_transfer")
    ]
    from rua_dojo.arm import Arm, SIDES
    from rua_dojo.vision import Patch
    from rua_layout.controller import transfer
    from rua_upright.controller import choose

    plan = (STAGE / "PLAN.md").read_text()
    total = 0
    changes = []
    for name, folder in (
        ("turns", "turns"),
        ("turns_intervention", "turns-requests"),
        ("button_veto", "button-veto"),
    ):
        for label, cfg, _, traces, _ in checked_groups(name, STAGE / folder, plan, None):
            if cfg["task"] != "swap_blocks":
                continue
            for index, rows in enumerate(traces):
                arms = [Arm.observe(s, rows[0]["state"]) for s in SIDES]
                for row in rows:
                    for e in row["events"]:
                        if e["event"] != "bind":
                            continue
                        old = transfer(
                            arms, Patch(**e["source"]), SimpleNamespace(**e["place"])
                        )
                        assert old.arm.side == e["side"]
                        assert e["pick"]["tilt"] == old.pick.tilt
                        assert e["place"]["tilt"] == old.place.tilt
                        assert (
                            dist(
                                old.arm.measured(row["state"])[1],
                                centre(row["state"], e["side"]),
                            )
                            < 1e-8
                        )
                        new = choose(arms, old)
                        assert old.source == new.source
                        assert (
                            old.place.xy == new.place.xy
                            and old.place.floor == new.place.floor
                        )
                        total += 1
                        if new.arm.side != old.arm.side:
                            changes.append(
                                (label, index, row["tick"], old.arm.side, new.arm.side)
                            )
    print("Earlier plans", total, "changed selections", changes)
    return total, changes


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument(
        "--check-routes", action="store_true", help="Requires the X5 client environment"
    )
    args = parser.parse_args()
    rows = [
        r
        for name in ("requests", "turns-requests", "button-veto", "upright")
        for r in group(STAGE / name)
    ]
    path = STAGE / "placement.csv"
    output = encode(rows).encode("utf-8")
    if args.write:
        with path.open("xb") as f:
            f.write(output)
    assert path.read_bytes() == output
    if args.check_routes:
        preflight()
