"""Check every continuation, including regressions and budget exhaustion."""

import argparse
from datetime import datetime
import json
import lzma
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from rua_pairs import matched
from rua_runs import store
import verify_rua_load as stored
import verify_rua_settle as initial
from verify_rua_transfer import ROOT, digest, fingerprint, read

REPORT = initial.REPORT / "reseat"
MODES = {"wait": 0, "small": 12, "medium": 25}
ARCHIVE = "continuations.jsonl.xz"
if not __debug__:
    raise RuntimeError("Enable assertions")


def score(mode, z, prior, allowed):
    cs = prior["controls"]
    n = len(cs)
    trace = dict(controls=cs[:26])
    start = dict(native_trace=prior["native"][:27])
    assert prior["mode"] == "direct" and prior["public"]["status"] == "returned"
    if mode == "direct":
        return initial.score(prior, trace, start, allowed)
    assert z["mode"] == mode and z["prefix"] == digest(prior)
    assert z["command"] == prior["command"] and z["start"] == n
    assert z["images"] == [prior["frames"][-1] | dict(name="frame-00.npz")]
    assert z["images"][0]["step"] == n
    p = z["public"]
    delta = math.radians(MODES[mode]) * (1 if prior["command"][0] == "T" else -1)
    assert p["angle"] == delta
    controls = z["controls"]
    assert len(controls) == len(z["native"]) and n + len(controls) <= 420
    if p["status"] == "BudgetStop":
        assert n + len(controls) == 420
    if mode == "wait":
        assert p["measurement"] is None and not p["marks"]
        assert len(controls) == min(180, 420 - n)
        assert p["status"] == ("returned" if n + 180 <= 420 else "BudgetStop")
        assert all(
            c["action"] == initial.HOLD
            and c["phase"] == ("wait" if i < 160 else "settle_after")
            for i, c in enumerate(controls)
        )
    else:
        visual = prior["visual"]
        if p["measurement"] is None:
            assert p["status"] == "Refusal" and not controls
        else:
            assert p["measurement"] == dict(
                label=visual["ref"], feature=visual["after"], step=n
            )
            item = visual["after"]
            assert cs[-1]["proprio"][7] >= 0.066
            if p["status"] == "returned":
                assert [v["phase"] for v in p["marks"]] == [
                    "above",
                    "down",
                    "close",
                    "turn",
                    "open",
                    "exit",
                    "clear",
                ]
                assert len(controls) > 20 and all(
                    c["phase"] == "settle_after" for c in controls[-20:]
                )
                assert [
                    c["phase"]
                    for i, c in enumerate(controls)
                    if i == 0 or controls[i - 1]["phase"] != c["phase"]
                ] == [v["phase"] for v in p["marks"]] + ["settle_after"]
            for mark in p["marks"]:
                goal = mark["target_m"]
                if mark["phase"] == "clear":
                    assert goal == cs[-1]["proprio"][:3]
                else:
                    assert goal[:2] == item["xy"]
                    zlevel = (
                        item["level"] + 0.252
                        if mark["phase"] in ("above", "exit")
                        else max(item["level"] + 0.017, item["top"] - 0.014)
                    )
                    assert abs(goal[2] - zlevel) < 1e-9
    joined = dict(
        mode="direct",
        public=p,
        command=prior["command"],
        controls=cs + controls,
        native=prior["native"] + z["native"],
    )
    return initial.score(joined, trace, start, allowed)


def inspect_case(row, prior, batch, allowed):
    assert prior["command"] == row["command"] and set(batch) == set(MODES)
    t = row["task"]
    values = {"direct": score("direct", None, prior, allowed)}
    for k in MODES:
        values[k] = score(k, batch[k], prior, allowed)
    # Same original state, new view, approach, depth and grip up to the first turn.
    a, b = batch["small"], batch["medium"]
    assert a["public"]["measurement"] == b["public"]["measurement"]
    h = next(
        (i for i, c in enumerate(a["controls"]) if c["phase"] == "turn"),
        len(a["controls"]),
    )
    assert a["controls"][:h] == b["controls"][:h] and a["native"][:h] == b["native"][:h]
    return dict(
        task=t["index"],
        state=t["state"],
        model="27b",
        command=prior["command"],
        modes=values,
    )


def summary(rows):
    results = initial.summary(rows, modes=("direct", *MODES))
    for k, b in results.items():
        group = {r["state"]: r["modes"] for r in rows if k == f"27b-{r['task']}"}
        for mode in ("small", "medium"):
            for base in ("wait", "direct"):
                b["modes"][mode]["vs_" + base] = matched(
                    *(
                        {i: r[q]["clean"] for i, r in group.items()}
                        for q in (base, mode)
                    )
                )
    return results


def replay(t, prior, batch):
    from rua_reseat import run, panel

    panel.suite.cv2.setNumThreads(1)
    for mode in MODES:
        with TemporaryDirectory() as d:
            actual = run(Path(d), t, mode, prior)
            assert json.loads(json.dumps(actual, allow_nan=False)) == batch[mode]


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


def verify(report, baseline, original, raw=None, simulate=(), shard=(0, 1)):
    assert 0 <= shard[0] < shard[1]
    stored.run(baseline, original)
    subjects = read(original / "study.json")["subjects"]
    base = read(baseline / "plan.json")
    if raw:
        pack(report, raw, base)
    p = read(report / "plan.json")
    extra = report / ARCHIVE
    assert read(report / "study.json") == dict(
        plan=digest(p), sha256=fingerprint(extra)
    )
    assert (
        p["baseline"] == read(baseline / "study.json")
        and datetime.fromisoformat(p["when"]).tzinfo
    )
    assert p["modes"] == MODES and (p["horizon"], p["settle"], p["wait"]) == (
        420,
        20,
        160,
    )
    assert p["sources"] == base["sources"] | {
        "scripts/rua_reseat.py": fingerprint(ROOT / "scripts/rua_reseat.py")
    }
    result = {}
    with (
        lzma.open(baseline / "extra.jsonl.xz", "rt") as old,
        lzma.open(extra, "rt") as stream,
    ):
        for split in ("pilot", "test"):
            rows = []
            for i, row in enumerate(base["batches"][split]):
                s, k, orig = json.loads(old.readline())
                q, r, batch = json.loads(stream.readline())
                assert (s, k) == (q, r) == (split, i)
                t = row["task"]
                prior = orig["direct"]
                try:
                    rows.append(
                        inspect_case(row, prior, batch, subjects[t["bddl_sha256"]])
                    )
                    if split in simulate and i % shard[1] == shard[0]:
                        replay(t, prior, batch)
                except Exception as exc:
                    raise RuntimeError(f"Failed {split}/{i:03}") from exc
            result[split] = dict(rows=rows, results=summary(rows))
            for k, z in result[split]["results"].items():
                print(
                    split,
                    k,
                    {m: z["modes"][m]["clean"] for m in ("direct", *MODES)},
                    flush=True,
                )
        assert not old.read(1) and not stream.read(1)
    if raw:
        store(report / "summary.json", result)
    assert read(report / "summary.json") == result


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--baseline", type=Path, default=stored.REPORT)
    ap.add_argument("--original", type=Path, default=initial.REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", choices=["pilot", "test"])
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    verify(
        a.report,
        a.baseline,
        a.original,
        a.pack_root,
        ("pilot", "test") if a.simulate == [] else a.simulate or (),
        a.shard,
    )
