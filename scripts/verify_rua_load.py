"""Pair the contact trials with their original frozen RGB-D decisions and baselines."""

import argparse
from datetime import datetime
import json
import lzma
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import verify_rua_settle as previous
from rua_runs import store
from verify_rua_transfer import digest, fingerprint, read, ROOT

REPORT = previous.REPORT / "load"
MODES = ("direct", "fixed", "feedback")
if not __debug__:
    raise RuntimeError("Use Python assertions")


def adjustment(data, feature):
    p = data["public"]
    mode = data["mode"]
    cs = data["controls"]
    marks = p["marks"]
    stages = [m["phase"] for m in marks]
    corrections = stages.count("adjust")
    assert corrections <= 1
    assert all(q["phase"] != "adjust" for q in cs) or corrections
    a = p["margin"]
    assert 0 <= a <= math.radians(14)
    check = p["check"]
    if mode != "feedback":
        assert check is None and not corrections
        assert a == (math.radians(10) if mode == "fixed" and "turn" in stages else 0.0)
    elif check is None:
        assert p["status"] != "returned" and a == 0 and not corrections
    else:
        idx = stages.index("turn")
        point = marks[idx]
        last = next(q for q in reversed(cs) if q["phase"] == "turn")
        f = last["proprio"]
        assert point["measured_m"] == f[:3] and check["jaw_m"] == f[7]
        assert check["span_m"] == feature["length"]
        assert point["target_m"][:2] == feature["xy"]
        d = math.dist(feature["xy"], f[:2])
        assert math.isclose(check["lateral_m"], d, rel_tol=1e-10, abs_tol=1e-12)
        if 0.008 <= f[7] <= 0.060 and d <= 0.013:
            expected = min(math.radians(14), math.atan2(2 * d, feature["length"]))
            assert math.isclose(a, expected, rel_tol=1e-10, abs_tol=1e-12)
            assert corrections == int(a > math.radians(1))
            if corrections:
                assert stages[idx + 1] == "adjust"
                assert marks[idx + 1]["target_m"] == point["target_m"]
        else:
            assert a == 0 and not corrections and p["status"] == "MotionStop"
    return dict(
        drift_mm=1000 * check["lateral_m"] if check else None,
        degrees=math.degrees(a),
        adjusted=bool(corrections),
    )


def confirm(data, old):
    visual = data["visual"]
    if data["public"]["status"] != "returned":
        assert visual is None and len(data["frames"]) == 2
        return {}
    frame = data["frames"][-1]
    assert len(data["frames"]) == 3 and frame["reason"] == "released"
    assert frame["step"] == len(data["controls"])
    assert len(bytes.fromhex(frame["fingerprint"])) == 32
    if "reason" in visual:
        assert visual["reason"]
        return dict(missing=visual["reason"])
    assert visual["before"] == old
    new = visual["after"]
    assert old["form"] == new["form"] == "tab"
    assert visual["distance"] == math.dist(old["xy"], new["xy"]) <= 0.025
    assert (
        visual["motion"]
        == (new["yaw"] - old["yaw"] + math.pi / 2) % math.pi - math.pi / 2
    )
    assert len(visual["signal"]) == 2 and all(
        0 <= v <= 1344**2 and type(v) is int for v in visual["signal"]
    )
    return dict(angle=visual["motion"], signal=visual["signal"])


def grade(t, plan, orig, batch, current, allowed):
    ref = orig["answers"]["27b"]
    assert t == plan["task"] and digest(ref) == plan["answer"]
    command = ref["command"]
    assert plan["command"] == command
    initial = orig["geometry"]["scenes"][1]["items"]
    direct = next(
        u for u in orig["trials"] if u["mode"] == "direct" and u["command"] == command
    )
    assert batch["direct"]["controls"] == direct["controls"]
    assert batch["direct"]["native"] == direct["native"]
    first = next(
        (i for i, x in enumerate(direct["controls"]) if x["phase"] == "turn"),
        len(direct["controls"]),
    )
    assert set(batch) == set(MODES)
    for mode in MODES:
        x = batch[mode]
        assert x["mode"] == mode and x["command"] == command
        assert x["frames"][:2] == orig["trace"]["frames"]
        assert x["controls"][:first] == direct["controls"][:first]
        assert x["native"][: first + 1] == direct["native"][: first + 1]
        old = initial.get(x["public"].get("ref"))
        data = previous.score(x, orig["trace"], orig["initial"], allowed, modes=MODES)
        current[mode] = data | adjustment(x, old) | confirm(x, old)
    if first < len(direct["controls"]):
        end = max(
            i + 1 for i, x in enumerate(direct["controls"]) if x["phase"] == "turn"
        )
        assert batch["feedback"]["controls"][:end] == direct["controls"][:end]
        assert batch["feedback"]["native"][: end + 1] == direct["native"][: end + 1]


def replay(t, command, batch):
    from rua_load import run, panel

    panel.suite.cv2.setNumThreads(1)
    for mode in MODES:
        with TemporaryDirectory() as path:
            data = run(Path(path), t, command, mode)
            assert json.loads(json.dumps(data, allow_nan=False)) == batch[mode]


def run(report, baseline, raw=None, simulate=(), shard=(0, 1)):
    assert 0 <= shard[0] < shard[1]
    previous.verify(baseline)
    origin = read(baseline / "study.json")
    output = report / "extra.jsonl.xz"
    if raw:
        p = read(raw / "plan.json")
        report.mkdir(parents=True)
        store(report / "plan.json", p)
        with lzma.open(output, "xt", encoding="utf-8", preset=3) as out:
            for split in ("pilot", "test"):
                for i, row in enumerate(p["batches"][split]):
                    batch = {
                        k: read(raw / split / f"{i:03d}" / k / "outcome.json")
                        for k in MODES
                    }
                    out.write(
                        json.dumps(
                            [split, i, batch], allow_nan=False, separators=(",", ":")
                        )
                        + "\n"
                    )
        store(
            report / "study.json",
            dict(plan=digest(p), baseline=digest(origin), sha256=fingerprint(output)),
        )
    p = read(report / "plan.json")
    study = read(report / "study.json")
    assert study == dict(
        plan=digest(p), baseline=digest(origin), sha256=fingerprint(output)
    )
    assert list(MODES) == p["modes"] and datetime.fromisoformat(p["when"]).tzinfo
    assert p["sources"] == read(baseline / "pilot.json")["sources"] | {
        "scripts/rua_load.py": fingerprint(ROOT / "scripts/rua_load.py")
    }
    result = {}
    with (
        lzma.open(baseline / "episodes.jsonl.xz", "rt") as old,
        lzma.open(output, "rt") as extra,
    ):
        for split in ("pilot", "test"):
            m = read(baseline / f"{split}.json")
            rows = []
            for i, (t, row) in enumerate(
                zip(m["tasks"], p["batches"][split], strict=True)
            ):
                s, k, x = json.loads(old.readline())
                group, j, batch = json.loads(extra.readline())
                assert (s, k) == (group, j) == (split, i)
                current = {}
                try:
                    grade(
                        t, row, x, batch, current, origin["subjects"][t["bddl_sha256"]]
                    )
                    if split in simulate and i % shard[1] == shard[0]:
                        replay(t, row["command"], batch)
                except Exception as e:
                    raise RuntimeError(f"{split} case {i}") from e
                rows.append(
                    dict(
                        task=t["index"],
                        state=t["state"],
                        model="27b",
                        command=row["command"],
                        modes=current,
                    )
                )
            result[split] = dict(rows=rows, results=previous.summary(rows, modes=MODES))
            for key, r in result[split]["results"].items():
                print(
                    "Checks",
                    split,
                    key,
                    [r["modes"][k]["clean"] for k in MODES],
                    flush=True,
                )
        assert not old.read(1) and not extra.read(1)
    if raw:
        store(report / "summary.json", result)
    assert result == read(report / "summary.json")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--baseline", type=Path, default=previous.REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", choices=["pilot", "test"])
    ap.add_argument("--shard", nargs=2, type=int, default=(0, 1))
    a = ap.parse_args()
    run(
        a.report,
        a.baseline,
        a.pack_root,
        ["pilot", "test"] if a.simulate == [] else a.simulate or (),
        a.shard,
    )
