"""Paired camera-in-motion development study. No benchmark scores are read."""

from collections import Counter
from hashlib import sha256
from itertools import product
from pathlib import Path
from statistics import median
import argparse
import json
import lzma
import math

from rua_sight.protocol import sources
from rua_runs import line, store

HERE = Path(__file__).resolve().parent
DEFAULT = HERE.parent / "docs/agent-rua/dojo/glide/steer"
DEV = (0.62, 0.92, 1.15, 1.43, 0.715, 0.86, 1.04, 1.285)
EXTRA = (0.685, 0.81, 1.2, 1.36)
SHIFTS = {"p": (0.24, 0.012, -0.016), "m": (-0.24, -0.012, 0.016)}
METHODS = ("record", "withdraw", "adjust", "outer", "bend")


def key(row):
    return row["layout"], row["mu"], row["rotate"], tuple(row["shift"])


def prepare(path):
    for prefix, methods in [
        ("d2", METHODS),
        ("d3m", ("record", "bend")),
        ("d3p", ("record", "bend")),
    ]:
        for mode in methods:
            rows = (path / f"{prefix}-{mode}.log").read_bytes().splitlines()
            for s in rows:
                row = json.loads(s)
                assert row["mode"] == mode
                yield row


def score(row):
    # The recorded indicators use unrounded scores. No case in this cohort
    # sits on a bin intersecting a boundary, so the rounded record suffices.
    gap, turn, rise = row["gap"], abs(row["turn"]), row["rise"]
    assert all(math.isfinite(v) and v >= 0 for v in (gap, turn, rise))
    assert gap != 7 and turn != 7 and rise != 10 and turn <= 180
    assert row["status"] in ("finished", "stopped")
    assert 0 < row["steps"] <= 601
    assert bool(row["reason"]) == (row["status"] != "finished")
    assert row["lifted"] is (rise > 10)
    good = row["status"] == "finished" and gap <= 7 and turn <= 7 and rise <= 10
    assert row["passed"] is good
    last = 0
    for w in row["watch"]:
        assert w["event"] == "watch" and last < w["tick"] < row["steps"]
        assert 6 <= w["index"] <= 100 and (w["index"] - 6) % 4 == 0
        assert abs(w["aim_mm"]) <= 13 and abs(w["offset_mm"]) <= 13
        assert w["contact"]["status"] in {"unknown", "edge", "seen", "lost"}
        if row["mode"] in {"record", "withdraw"}:
            assert not w["offset_mm"] and not w["aim_mm"]
        if row["mode"] == "record":
            assert not w["leave"]
        last = w["tick"]
    return good


def summary(rows, baseline):
    assert rows.keys() == baseline.keys()
    items = list(rows.values())

    def changes(value):
        return [
            [*k[:3], list(k[3])]
            for k in sorted(rows)
            if rows[k]["passed"] == value and baseline[k]["passed"] != value
        ]

    return dict(
        n=len(rows),
        passed=sum(r["passed"] for r in items),
        lifts=sum(r["lifted"] for r in items),
        maximum_rise_mm=max(r["rise"] for r in items),
        false_confirmation=sum(
            r["status"] == "finished" and not r["passed"] for r in items
        ),
        steps=median(r["steps"] for r in items),
        samples=sum(len(r["watch"]) for r in items),
        changed=sum(
            any(w["aim_mm"] != w["offset_mm"] for w in r["watch"]) for r in items
        ),
        withdrawn=sum(any(w["leave"] for w in r["watch"]) for r in items),
        gained=changes(True),
        lost=changes(False),
        passed_by_shape=dict(
            sorted(Counter(r["layout"] for r in items if r["passed"]).items())
        ),
        failures=dict(
            sorted(
                Counter(
                    r["reason"] or "false_confirmation"
                    for r in items
                    if not r["passed"]
                ).items()
            )
        ),
    )


def audit(folder, plan, rows):
    assert plan["cases"] == list(range(6)) and plan["frictions"] == list(EXTRA)
    assert plan["perturbations"] == [[k, *v] for k, v in SHIFTS.items()]
    assert plan["selections"] == ["record", "bend"] and plan["development"] == list(
        METHODS
    )
    assert plan["sources"] == sources()
    assert (
        plan["probe"] == sha256((HERE / "rua_steer_probe.py").read_bytes()).hexdigest()
    )
    known = {}
    for source in ["design", "additional"]:
        for r in json.loads((folder / (source + ".json")).read_bytes()):
            k = (r["layout"], r["mu"])
            assert k not in known
            known[k] = r
    ids = [f"{i:03d}" for i in range(6)]
    assert set(known) == set(product(ids, DEV))
    unseen = {
        (i, v, a, (x, y)) for i, v, (a, x, y) in product(ids, EXTRA, SHIFTS.values())
    }
    expected = {
        "development": {(*k, 0.0, (0.0, 0.0)) for k in known},
        "perturbations": unseen,
    }
    bins = {
        "development": {m: {} for m in METHODS},
        "perturbations": {m: {} for m in plan["selections"]},
    }
    for r in rows:
        score(r)
        k = key(r)
        label = "perturbations" if k in unseen else "development"
        assert k in expected[label] and r["mode"] in bins[label]
        bucket = bins[label][r["mode"]]
        assert k not in bucket
        if label == "development" and r["mode"] == "record":
            assert all(r[name] == v for name, v in known[k[:2]].items())
        bucket[k] = r
    results = {}
    for label, group in bins.items():
        assert set(group["record"]) == expected[label]
        results[label] = {m: summary(obs, group["record"]) for m, obs in group.items()}
    return results


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--folder", type=Path, default=DEFAULT)
    p.add_argument(
        "--pack", type=Path, help="Import the original camera probe logs once"
    )
    p.add_argument(
        "--replay",
        type=Path,
        help="Local source episodes for full physics reconstruction",
    )
    a = p.parse_args()
    if not __debug__:
        raise RuntimeError("Do not disable assertions")
    d = a.folder
    log = d / "contact.jsonl.xz"
    if a.pack:
        plan = json.loads((a.pack / "hold.json").read_bytes())
        rows = list(prepare(a.pack))
        result = audit(d, plan, rows)
        with lzma.open(log, "xb") as stream:
            for r in rows:
                stream.write(line(r))
        result["sha256"] = sha256(log.read_bytes()).hexdigest()
        store(d / "hold.json", plan)
        store(d / "contact.json", result)
    plan = json.loads((d / "hold.json").read_bytes())
    with lzma.open(log, "rb") as f:
        rows = [json.loads(s) for s in f]
    result = audit(d, plan, rows)
    result["sha256"] = sha256(log.read_bytes()).hexdigest()
    assert result == json.loads((d / "contact.json").read_bytes())
    if a.replay:
        from rua_steer_probe import trial, cv2, mj, np

        for k, v in (("opencv", cv2), ("mujoco", mj), ("numpy", np)):
            assert plan[k] == v.__version__
        cv2.setNumThreads(1)
        for i, r in enumerate(rows):
            obs = trial(
                a.replay / r["layout"],
                r["mu"],
                mode=r["mode"],
                rotate=r["rotate"],
                shift=r["shift"],
            )
            assert obs == r, (r["mode"], key(r))
            if (i + 1) % 24 == 0:
                print("Reconstructed", i + 1, flush=True)
    for name in ["development", "perturbations"]:
        for mode, s in result[name].items():
            print(
                name,
                mode,
                s["passed"],
                "/",
                s["n"],
                "lifts",
                s["lifts"],
                "gained",
                len(s["gained"]),
                "lost",
                len(s["lost"]),
            )


if __name__ == "__main__":
    main()
