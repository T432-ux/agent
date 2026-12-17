"""Verify offset-axis interventions without giving any ground truth to the servo."""

import argparse
from datetime import datetime
import json
import lzma
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import verify_rua_settle as previous
from rua_pairs import matched
from rua_runs import store
from verify_rua_transfer import digest, fingerprint, read, ROOT

REPORT = previous.REPORT / "axis"
PAIRS = {"center": "direct", "orbit": "ramp"}
ALL = ("direct", "center", "ramp", "orbit")
ARCHIVE = "rotations.jsonl.xz"
if not __debug__:
    raise RuntimeError("Enable assertions")


def measurement(d, feature):
    """Independently check the physical envelope and axis transform."""
    along, across = d["along"], d["across"]
    a = feature["yaw"]
    x, y = feature["xy"]
    desired = [
        x + math.cos(a) * along - math.sin(a) * across,
        y + math.sin(a) * along + math.cos(a) * across,
    ]
    assert math.dist(desired, d["center"]) < 1e-10
    assert 17 <= d["arc"] <= 36 and 0 <= d["error"] < 0.0012
    assert (
        feature["level"] + 0.006
        < d["level"]
        <= feature["top"] - 0.15 * feature["length"]
    )
    assert 0.4 * feature["length"] < d["radius"] < 0.82 * feature["length"]
    assert (
        abs(along) < 0.28 * feature["length"] and abs(across) < 0.2 * feature["width"]
    )
    assert math.hypot(along, across) <= 0.018


def check_axis(x, pre, post, parent):
    p = x["public"]
    a, b = p["axis"]["before"], p["axis"]["after"]
    if a is not None:
        measurement(a, pre)
    if b is not None:
        measurement(b, post)
    consistent = bool(
        a
        and b
        and math.dist(a["center"], b["center"]) <= 0.003
        and abs(a["level"] - b["level"]) <= 0.003
        and abs(a["radius"] - b["radius"]) <= 0.003
    )
    center = p["axis"]["center"]
    assert center == (b["center"] if consistent else None)
    if not consistent:
        for k in ("native", "controls"):
            assert x[k] == parent[k]
        assert p["marks"] == parent["public"]["marks"]
        return None
    origin = post["xy"]
    sign = {"T": 1, "F": -1}[x["command"][0]]
    sweep = 0
    for m in p["marks"]:
        u = m["phase"]
        assert u in ("above", "down", "close", "sweep", "open", "exit", "turn", "clear")
        if u == "clear":
            assert math.dist(m["target_m"], x["controls"][25]["proprio"][:3]) < 1e-10
            continue
        goal = center
        if x["mode"] == "orbit":
            if u == "sweep":
                sweep += 1
            j = sweep if u == "sweep" else 15 if u in ("open", "exit", "turn") else 0
            theta = math.radians(68) * sign * j / 15
            z = complex(*center) + (complex(*origin) - complex(*center)) * complex(
                math.cos(theta), math.sin(theta)
            )
            goal = (z.real, z.imag)
        assert math.dist(goal, m["target_m"][:2]) < 1e-9
        height = (
            post["level"] + 0.252
            if u in ("above", "exit")
            else max(post["level"] + 0.017, post["top"] - 0.014)
        )
        assert abs(height - m["target_m"][2]) < 1e-9
    if x["mode"] == "orbit":
        prefix = next(
            (
                i
                for i, r in enumerate(parent["controls"])
                if r["phase"] in ("sweep", "turn")
            ),
            len(parent["controls"]),
        )
        assert x["controls"][:prefix] == parent["controls"][:prefix]
        assert x["native"][: prefix + 1] == parent["native"][: prefix + 1]
    return round(math.dist(origin, center) * 1000, 5)


def grade(t, row, orig, batch, allowed):
    ref = orig["answers"]["27b"]
    assert (
        t == row["task"]
        and digest(ref) == row["answer"]
        and ref["command"] == row["command"]
    )
    command = ref["command"]
    assert set(batch) == set(PAIRS)
    before, after = orig["geometry"]["scenes"]
    pre = before["items"][command[1]]
    values = {}
    assert batch["center"]["public"]["axis"] == batch["orbit"]["public"]["axis"]
    for mode, base in PAIRS.items():
        parent = next(
            u for u in orig["trials"] if u["mode"] == base and u["command"] == command
        )
        values[base] = previous.score(parent, orig["trace"], orig["initial"], allowed)
        x = batch[mode]
        assert x["frames"] == orig["trace"]["frames"]
        assert x["mode"] == mode and x["command"] == command
        post = after["items"][x["public"]["ref"]]
        offset = check_axis(x, pre, post, parent)
        # Same phase schedule as its parent, only Cartesian targets can change.
        values[mode] = previous.score(
            x | dict(mode=base), orig["trace"], orig["initial"], allowed
        ) | dict(radius_mm=offset)
    return dict(
        task=t["index"], state=t["state"], model="27b", command=command, modes=values
    )


def replay(t, command, batch):
    from rua_axis.experiment import run, panel

    panel.suite.cv2.setNumThreads(1)
    for mode in PAIRS:
        with TemporaryDirectory() as path:
            data = run(Path(path), t, command, mode)
            assert json.loads(json.dumps(data, allow_nan=False)) == batch[mode]


def summary(rows):
    action = previous.summary(rows, modes=ALL)
    for task in sorted({r["task"] for r in rows}):
        group = {r["state"]: r["modes"] for r in rows if r["task"] == task}
        stats = action[f"27b-{task}"]
        stats["measured"] = sum(
            q["center"]["radius_mm"] is not None for q in group.values()
        )
        for mode, parent in PAIRS.items():
            note = matched(
                *(
                    {i: item[k]["clean"] for i, item in group.items()}
                    for k in (parent, mode)
                )
            )
            note["ids"] = {k: list(v) for k, v in note["ids"].items()}
            stats["modes"][mode]["vs_" + parent] = note
    return action


def pack(report, raw, origin):
    p = read(raw / "plan.json")
    report.mkdir(parents=True)
    store(report / "plan.json", p)
    out = report / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=3) as f:
        for split in ("pilot", "test"):
            for i in range(len(p["batches"][split])):
                batch = {
                    k: read(raw / split / f"{i:03}" / k / "outcome.json") for k in PAIRS
                }
                f.write(
                    json.dumps(
                        [split, i, batch], allow_nan=False, separators=(",", ":")
                    )
                    + "\n"
                )
    store(
        report / "study.json",
        dict(plan=digest(p), baseline=digest(origin), sha256=fingerprint(out)),
    )


def verify(report, baseline, raw=None, simulate=(), shard=(0, 1)):
    assert 0 <= shard[0] < shard[1]
    previous.verify(baseline)
    origin = read(baseline / "study.json")
    if raw:
        pack(report, raw, origin)
    p = read(report / "plan.json")
    extra = report / ARCHIVE
    assert read(report / "study.json") == dict(
        plan=digest(p), baseline=digest(origin), sha256=fingerprint(extra)
    )
    assert (
        p["pairs"] == PAIRS
        and p["modes"] == list(PAIRS)
        and datetime.fromisoformat(p["when"]).tzinfo
    )
    assert p["sources"] == read(baseline / "pilot.json")["sources"] | {
        name: fingerprint(ROOT / name)
        for name in (
            "scripts/rua_load.py",
            "scripts/rua_axis/experiment.py",
            "scripts/rua_axis/geometry.py",
        )
    }
    result = {}
    with (
        lzma.open(baseline / "episodes.jsonl.xz", "rt") as old,
        lzma.open(extra, "rt") as stream,
    ):
        for split in ("pilot", "test"):
            m = read(baseline / f"{split}.json")
            rows = []
            for i, (t, row) in enumerate(
                zip(m["tasks"], p["batches"][split], strict=True)
            ):
                s, k, orig = json.loads(old.readline())
                q, r, batch = json.loads(stream.readline())
                assert (s, k) == (q, r) == (split, i)
                try:
                    rows.append(
                        grade(t, row, orig, batch, origin["subjects"][t["bddl_sha256"]])
                    )
                    if split in simulate and i % shard[1] == shard[0]:
                        replay(t, row["command"], batch)
                except Exception as exc:
                    raise RuntimeError(f"Failed {split}/{i:03}") from exc
            result[split] = dict(rows=rows, results=summary(rows))
            for k, z in result[split]["results"].items():
                print(
                    split,
                    k,
                    z["measured"],
                    {m: z["modes"][m]["clean"] for m in ALL},
                    flush=True,
                )
        assert not old.read(1) and not stream.read(1)
    if raw:
        store(report / "summary.json", result)
    assert read(report / "summary.json") == result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--baseline", type=Path, default=previous.REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", choices=["pilot", "test"])
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    args = ap.parse_args()
    verify(
        args.report,
        args.baseline,
        args.pack_root,
        ("pilot", "test") if args.simulate == [] else args.simulate or (),
        args.shard,
    )
