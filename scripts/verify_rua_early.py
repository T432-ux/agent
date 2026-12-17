"""Compare a predicted second contact and an earlier re-observation with recorded parents."""

import argparse
from collections import Counter
from datetime import datetime
import json
import lzma
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from rua_pairs import matched
from rua_runs import store
from verify_rua_axis import measurement
import verify_rua_reseat as later
import verify_rua_settle as initial
from verify_rua_transfer import ROOT, read, fingerprint, digest

MODES = ("predicted", "early")
REPORT = initial.REPORT / "early"
ARCHIVE = "early.jsonl.xz"
if not __debug__:
    raise RuntimeError("Enable assertions")


def branch(key, x, base, allowed):
    assert (
        key == x["mode"]
        and x["command"] == base["command"]
        and x["prefix"] == digest(base)
    )
    cs = base["controls"]
    e = next(i for i, c in enumerate(cs) if c["phase"] == "clear")
    n = x["start"]
    assert n == (e if key == "early" else len(cs))
    assert len(x["native"]) == len(x["controls"]) and n + len(x["controls"]) <= 420
    p = x["public"]
    q = p["decision"]
    images = x["images"]
    commanded = base["command"][0]
    assert images[0] == base["frames"][1] | dict(name="frame-00.npz")
    assert len(images) == (2 if key == "early" else 1)
    if key == "early":
        frame = images[1]
        assert frame["step"] == n and frame["reason"] == "released"
        assert len(bytes.fromhex(frame["fingerprint"])) == 32
    old = base["visual"]["before"]
    now = p["feature"]
    if q is None:
        assert p["status"] == "Refusal" and p["reason"] and now is None
        assert not x["native"] and not p["marks"]
    elif key == "predicted":
        assert set(q) == {"axis", "repeat"} and q["repeat"] is True
        measurement(q["axis"], old)
        center = complex(*q["axis"]["center"])
        angle = math.radians(68) * (1 if commanded == "T" else -1)
        contact = center + (complex(*old["xy"]) - center) * complex(
            math.cos(angle), math.sin(angle)
        )
        assert abs(contact - complex(*now["xy"])) < 1e-10
        assert now["yaw"] == (old["yaw"] + angle + math.pi / 2) % math.pi - math.pi / 2
        assert now == old | dict(xy=now["xy"], yaw=now["yaw"])
    else:
        assert set(q) == {"label", "light", "repeat"}
        assert (
            now["form"] == old["form"] == "tab"
            and math.dist(old["xy"], now["xy"]) <= 0.025
        )
        assert (
            abs(now["level"] - old["level"]) <= 0.004
            and abs(now["top"] - old["top"]) <= 0.009
        )
        a, b = q["light"]
        assert a == base["visual"]["signal"][0] and 0 <= b <= 1344**2
        assert q["repeat"] is not (commanded == "T" and b - a > 0.001 * 1344**2)
        assert (p["status"] == "deferred") == (not q["repeat"])
    assert p["status"] in (
        "returned",
        "deferred",
        "Refusal",
        "BudgetStop",
        "MotionStop",
    )
    if p["status"] == "deferred":
        assert key == "early" and not p["marks"]
        assert x["controls"] == cs[n:] and x["native"] == base["native"][n + 1 :]
    if p["status"] == "BudgetStop":
        assert n + len(x["controls"]) == 420
    if p["status"] == "returned":
        assert len(x["controls"]) > 20 and q["repeat"] is True
        assert [m["phase"] for m in p["marks"]] == [
            "above",
            "down",
            "close",
            "turn",
            "open",
            "exit",
            "clear",
        ]
        assert all(
            c["phase"] == "settle_after" and c["action"] == initial.HOLD
            for c in x["controls"][-20:]
        )
    for m in p["marks"]:
        if m["phase"] != "clear":
            assert m["target_m"][:2] == now["xy"]
        else:
            assert m["target_m"] == cs[25 if key == "early" else -1]["proprio"][:3]
    view = dict(
        mode="direct",
        public=p
        | dict(status="returned" if p["status"] == "deferred" else p["status"]),
        command=x["command"],
        controls=cs[:n] + x["controls"],
        native=base["native"][: n + 1] + x["native"],
    )
    r = initial.score(
        view, dict(controls=cs[:26]), dict(native_trace=base["native"][:27]), allowed
    )
    return r | dict(
        deferred=p["status"] == "deferred",
        repeat=bool(q and q["repeat"]),
        handback=n,
        light=q.get("light") if q else None,
    )


def inspect(t, base, parent, samples, allowed):
    assert set(samples) == set(MODES)
    values = dict(
        direct=later.score("direct", None, base, allowed),
        medium=later.score("medium", parent, base, allowed),
    )
    for k in MODES:
        values[k] = branch(k, samples[k], base, allowed)
    return dict(
        task=t["index"],
        state=t["state"],
        model="27b",
        command=base["command"],
        modes=values,
    )


def aggregate(rows):
    result = initial.summary(rows, modes=("direct", "medium", *MODES))
    for key, s in result.items():
        group = {r["state"]: r["modes"] for r in rows if key == f"27b-{r['task']}"}
        for name in ("direct", "medium", *MODES):
            x = s["modes"][name]
            x["by_280"] = sum(
                v[name]["clean"] and v[name]["steps"] <= 280 for v in group.values()
            )
            x["stops"] = dict(
                Counter(v[name]["reason"] for v in group.values() if v[name]["reason"])
            )
            if name in MODES:
                for flag in ("deferred", "repeat"):
                    x[flag] = sum(v[name][flag] for v in group.values())
                x["saved"] = initial.stats(
                    v["medium"]["steps"] - v[name]["steps"] for v in group.values()
                )
                x["against_medium"] = matched(
                    *(
                        {i: v[n]["clean"] for i, v in group.items()}
                        for n in ("medium", name)
                    )
                )
    return result


def replay(t, base, batch):
    from rua_early import panel, run

    panel.suite.cv2.setNumThreads(1)
    for key in MODES:
        with TemporaryDirectory() as d:
            actual = run(Path(d), t, key, base)
            assert json.loads(json.dumps(actual, allow_nan=False)) == batch[key]


def pack(report, raw, base):
    p = read(raw / "plan.json")
    report.mkdir(parents=True)
    store(report / "plan.json", p)
    out = report / ARCHIVE
    with lzma.open(out, "xt", encoding="utf8", preset=3) as f:
        for split in ("pilot", "test"):
            for i in range(len(base["batches"][split])):
                batch = {
                    k: read(raw / split / f"{i:03}" / k / "outcome.json") for k in MODES
                }
                f.write(
                    json.dumps(
                        [split, i, batch], allow_nan=False, separators=(",", ":")
                    )
                    + "\n"
                )
    store(report / "study.json", dict(plan=digest(p), sha256=fingerprint(out)))


def verify(
    report, basefolder, reference, original, raw=None, simulate=(), shard=(0, 1)
):
    assert 0 <= shard[0] < shard[1]
    later.verify(reference, basefolder, original)
    subjects = read(original / "study.json")["subjects"]
    plan = read(basefolder / "plan.json")
    if raw:
        pack(report, raw, plan)
    p = read(report / "plan.json")
    extra = report / ARCHIVE
    assert read(report / "study.json") == dict(
        plan=digest(p), sha256=fingerprint(extra)
    )
    assert p["prior"] == read(basefolder / "study.json") and p["comparison"] == read(
        reference / "study.json"
    )
    assert datetime.fromisoformat(p["when"]).tzinfo and p["modes"] == list(MODES)
    assert (p["step_limit"], p["area"]) == (420, 0.001)
    assert p["sources"] == read(reference / "plan.json")["sources"] | {
        k: fingerprint(ROOT / k)
        for k in ("scripts/rua_axis/geometry.py", "scripts/rua_early.py")
    }
    result = {}
    with (
        lzma.open(basefolder / "extra.jsonl.xz", "rt") as old,
        lzma.open(reference / later.ARCHIVE, "rt") as second,
        lzma.open(extra, "rt") as stream,
    ):
        for split in ("pilot", "test"):
            rows = []
            for i, row in enumerate(plan["batches"][split]):
                s, k, prior = json.loads(old.readline())
                q, r, parent = json.loads(second.readline())
                u, j, batch = json.loads(stream.readline())
                assert (s, k) == (q, r) == (u, j) == (split, i)
                t = row["task"]
                try:
                    rows.append(
                        inspect(
                            t,
                            prior["direct"],
                            parent["medium"],
                            batch,
                            subjects[t["bddl_sha256"]],
                        )
                    )
                    if split in simulate and i % shard[1] == shard[0]:
                        replay(t, prior["direct"], batch)
                except Exception as exc:
                    raise RuntimeError(f"Failed {split}/{i:03}") from exc
            result[split] = dict(rows=rows, results=aggregate(rows))
            for key, z in result[split]["results"].items():
                print(
                    split,
                    key,
                    {m: (w["clean"], w["steps"]["p50"]) for m, w in z["modes"].items()},
                    flush=True,
                )
        assert not old.read(1) and not stream.read(1) and not second.read(1)
    if raw:
        store(report / "summary.json", result)
    assert read(report / "summary.json") == result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--baseline", type=Path, default=later.stored.REPORT)
    ap.add_argument("--comparison", type=Path, default=later.REPORT)
    ap.add_argument("--original", type=Path, default=initial.REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", choices=["pilot", "test"])
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    verify(
        a.report,
        a.baseline,
        a.comparison,
        a.original,
        a.pack_root,
        ("pilot", "test") if a.simulate == [] else a.simulate or (),
        a.shard,
    )
