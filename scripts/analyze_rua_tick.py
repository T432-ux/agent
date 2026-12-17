"""Condition all three simulated holds on one recorded camera and speech clock."""

import argparse
from hashlib import sha256
from pathlib import Path
from math import dist
import json
import lzma

import mujoco as mj

import run_rua_tick as tick
from rua_tick.episode import SPEC, move, sample
from rua_tick.servo import Servo
from rua_compass.groups import measure
from rua_latch.episode import resume
from rua_relative.protocol import digest, read
from rua_relative.rig import Apparatus
from rua_runs import store


def project(world, base, mode, index, key):
    servo = Servo(mode, base["initial"])
    rows = base["motor"]
    frames = base["frames"]
    first = None
    d = h = 0.0
    retained = True
    old = 0
    for i, r in enumerate(rows[: index + 501]):
        q = world.read().tolist()
        p = world.truth()[key].tolist()
        pkg = frames[r["frame"]] if r["frame"] >= 0 else None
        prev = servo.action
        action = servo.apply(pkg, r["audio"], q)
        if i < index or mode == "frame":
            if (
                q != r["feedback"]
                or p != r["poses"][key]
                or action != r["action"]
                or servo.held != r["held"]
            ):
                raise ValueError(f"Different precondition or baseline at {i}")
        if i == index:
            q0 = q
            p0 = p
        if i >= index:
            if first is None and servo.held:
                first = i
            if not servo.held and prev != action:
                old += 1
            d = max(d, dist(p0[:3], p[:3]))
            h = max(h, dist(q0[:3], q[:3]))
            retained &= (
                0.014 < q[6] < 0.037 and p[2] > 0.08 and dist(p[:2], q[:2]) < 0.024
            )
        move(world, action)
    return dict(
        object_mm=round(d * 1000, 4),
        hand_mm=round(h * 1000, 4),
        retained=retained,
        hold_index=first,
        old=old,
        final=digest(sample(world).tolist()),
    )


def triple(desc, row):
    item, prior = tick.latch.parents(desc["part"])[desc["index"]]
    entry = row["results"]["frame"]
    base = entry["run"]
    score = entry["score"]
    onset = [x["at"] for x in base["audio"]["record"]["events"] if x["kind"] == "onset"]
    if not onset:
        if score["detected"]:
            raise ValueError("No actual onset")
        return dict(detected=False)
    idx = next(i for i, x in enumerate(base["motor"]) if x["at"] >= onset[0])
    if idx != score["first"]:
        raise ValueError("Different starting sample")
    # No visual input after the hold is used to select another movement.
    if any((f["sent"] >= onset[0]) != f["hold"] for f in base["frames"]):
        raise ValueError("The submitted hold should remain asserted")
    out = {}
    with Apparatus(item.case.layout) as world:
        actor, origin = resume(world, item, prior)
        state = sample(world)
        if (
            digest([actor.events, actor.command.tolist(), state.tolist(), origin])
            != base["prefix"]
        ):
            raise ValueError("Different pickup")
        for mode in tick.MODES:
            mj.mj_setState(world.model, world.data, state, SPEC)
            r = project(world, base, mode, idx, item.case.second[0])
            h = r["hold_index"]
            r["hold_ms"] = (
                round((base["motor"][h]["at"] - onset[0]) / 1e6, 4)
                if h is not None
                else None
            )
            if mode == "frame" and any(
                r[k] != score[k]
                for k in ("hold_ms", "old", "object_mm", "hand_mm", "retained")
            ):
                raise ValueError("Original measurement not reproduced")
            out[mode] = r
    return dict(detected=True, values=out)


def aggregate(rows):
    groups = {}
    for delay in [None, 0, 120, 300]:
        group = [r for r in rows if delay is None or r["condition"]["stall"] == delay]
        if not group:
            continue
        good = [r["values"] for r in group if r["detected"]]
        counts = {}
        for m in tick.MODES:
            values = [g[m] for g in good]
            wins = [g["frame"]["object_mm"] - g[m]["object_mm"] for g in good]
            counts[m] = dict(
                n=len(group),
                detected=len(good),
                retained=sum(x["retained"] for x in values),
                old=sum(x["old"] for x in values),
                less=sum(v > 0 for v in wins),
                more=sum(v < 0 for v in wins),
                saved=measure(wins),
                **{
                    k: measure(x[k] for x in values)
                    for k in ("hold_ms", "object_mm", "hand_mm")
                },
            )
        groups[str(delay) if delay is not None else "all"] = counts
    return groups


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=tick.latch.SPLITS, required=True)
    parser.add_argument("--report", type=Path, default=tick.HERE)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    tick.cv2.setNumThreads(1)
    file = args.report / (args.split + ".jsonl.xz")
    fields = read(args.report / (args.split + ".json"))
    frozen = read(args.report / "protocol.json")
    spec = tick.design()
    plan = spec["groups"][args.split]
    if (
        digest(frozen["design"]) != digest(spec)
        or fields["sha256"] != sha256(file.read_bytes()).hexdigest()
        or digest(dict(protocol=digest(frozen), split=args.split, cases=plan))
        != fields["manifest"]
    ):
        raise ValueError("Unverified input")
    render = tick.latch.source.renderer(tick.S.parent / ".runtime/speech")
    rows = []
    with lzma.open(file) as f:
        for i, (desc, data) in enumerate(zip(plan, f, strict=True)):
            row = json.loads(data)
            tick.validate(row, desc, render, None)
            if not desc["quiet"]:
                rows.append(dict(index=i, condition=desc, **triple(desc, row)))
            if i % 10 == 9:
                print("conditioned", i + 1, flush=True)
    result = dict(
        source=fields["sha256"],
        code=sha256(Path(__file__).read_bytes()).hexdigest(),
        rows=rows,
        summary=aggregate(rows),
    )
    path = args.report / ("paired-" + args.split + ".json")
    if args.write:
        store(path, result)
    if read(path) != result:
        raise ValueError("Changed conditional replay")
    for k, v in result["summary"].items():
        print(
            k,
            [
                (
                    m,
                    s["less"],
                    s["more"],
                    s["retained"],
                    s["object_mm"]["median"],
                    s["hold_ms"]["median"],
                )
                for m, s in v.items()
            ],
        )


if __name__ == "__main__":
    main()
