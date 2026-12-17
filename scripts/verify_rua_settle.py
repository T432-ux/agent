"""Keep image decisions separate from paired changes to a simulated contact trajectory."""

import argparse
from collections import Counter
import json
import lzma
import math
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from rua_palette.controls import affordances, interpret
from rua_revision import checkpoint
from rua_runs import store
from verify_rua_affordance import subjects
from verify_rua_transfer import ROOT, digest, fingerprint, read
from verify_rua_stream import stats

REPORT = ROOT / "docs/agent-rua/settle"
MODES = ("direct", "ramp", "dwell")
HOLD = [0.0] * 6 + [-1.0]
if not __debug__:
    raise RuntimeError("Checks require standard Python")


def sources(m):
    assert m["modes"] == list(MODES) and m["hold"] == 16 and m["after"] == 20
    assert m["models"] == {v: checkpoint.spec(v) for v in checkpoint.PROFILES}
    assert "scripts/rua_settle/turn.py" in m["sources"]
    assert "scripts/rua_palette/controls.py" in m["sources"]
    for f, h in m["sources"].items():
        assert not Path(f).is_absolute() and ".." not in Path(f).parts
        assert fingerprint(ROOT / f) == h


def original(d, models):
    return dict(
        geometry=read(d / "measure.json"),
        trace=read(d / "trace.json"),
        initial=read(d / "judge.json"),
        answers={k: read(d / (k + ".json")) for k in models},
        trials=[read(f) for f in sorted(d.glob("motion-*.json"))],
    )


def score(run, trace, initial, allowed, *, modes=MODES):
    assert run["mode"] in modes
    cs = run["controls"]
    j = run["native"]
    info = run["public"]
    n = len(cs)
    assert 26 <= n <= 420 and len(j) == n + 1
    assert cs[:26] == trace["controls"] and j[:27] == initial["native_trace"]
    for i, c in enumerate(cs):
        assert c["step"] == i + 1 and len(c["action"]) == 7 and len(c["proprio"]) == 8
        assert all(-1 <= v <= 1 for v in c["action"]) and all(
            math.isfinite(x) for x in c["proprio"]
        )
        if i < 26:
            assert c["action"] == HOLD and c["phase"] == (
                "settle" if i < 10 else "infer"
            )
    for i, item in enumerate(j):
        assert item["step"] == i and type(item["native"]) is bool
        assert item["poses"].keys() == j[0]["poses"].keys()
        for pose in item["poses"].values():
            assert len(pose) == 3 and all(math.isfinite(x) for x in pose)
    assert info["status"] in ("returned", "Refusal", "MotionStop", "BudgetStop")
    returned = info["status"] == "returned"
    phases = [x["phase"] for x in cs]
    if returned:
        assert re.fullmatch("[TF][A-T]", run["command"])
        assert phases[-20:] == ["settle_after"] * 20
        assert all(x["action"] == HOLD for x in cs[-20:])
        stages = ("above", "down", "close", "turn", "open", "exit", "clear")
        assert all(k in phases for k in stages)
        order = [phases.index(k) for k in stages]
        assert order == sorted(order)
        if run["mode"] == "ramp" and "sweep" in phases:
            assert order[2] < phases.index("sweep") < order[3]
        if run["mode"] == "dwell":
            assert order[3] < phases.index("damp") < order[4]
        assert [p["phase"] for p in info["marks"]].count("sweep") == 14 * (
            run["mode"] == "ramp"
        )
        assert ("damp" in phases) == (run["mode"] == "dwell")
    else:
        assert info["reason"]
    assert run["mode"] == "ramp" or "sweep" not in phases
    assert run["mode"] == "dwell" or "damp" not in phases
    other = {}
    for k, point in j[10]["poses"].items():
        root = k.removesuffix("_pos")
        if any(x == root or x.startswith(root + "_") for x in allowed):
            continue
        d = max(math.dist(row["poses"][k], point) for row in j[10:])
        if d > 0.015:
            other[k] = round(d, 6)
    ok = j[-1]["native"]
    stable = all(r["native"] for r in j[-10:])
    late = returned and all(r["native"] for r in j[-20:])
    ever = any(x["native"] for x in j[26:])
    return dict(
        steps=n,
        actuated=n > 26,
        status=info["status"],
        reason=info["reason"],
        returned=returned,
        native=ok,
        stable=stable,
        ever=ever,
        transient=ever and not ok,
        maintained=late,
        others=other,
        clean=late and not other,
    )


def case(m, t, record, allowed):
    stamp = digest([m["sources"], 16, t])
    geometry = record["geometry"]
    assert stamp == geometry["stamp"]
    assert record["initial"]["identity"] == t
    frames = record["trace"]["frames"]
    assert [(x["step"], x["reason"]) for x in frames] == [
        (10, "initial"),
        (26, "preflight"),
    ]
    assert len(geometry["scenes"]) == 2
    for f, scene in zip(frames, geometry["scenes"], strict=True):
        assert re.fullmatch(r"[a-f0-9]{64}", f["fingerprint"])
        assert scene is None or scene["step"] == f["step"]
    initial = geometry["scenes"][0]
    if initial:
        menu = affordances(
            {k: SimpleNamespace(**z) for k, z in initial["items"].items()},
            initial["table"],
        )
    answers = record["answers"]
    assert set(answers) == set(m["models"])
    queries, images = {}, set()
    for label, reply in answers.items():
        assert reply["stamp"] == stamp and reply["model"] == label
        q = reply["request"]
        if initial:
            assert (
                q["step"] == 10
                and 0 < q["output_tokens"] <= 18
                and q["input_tokens"] > 0
            )
            assert q["sent"] <= q["first"] <= q["end"]
            assert re.fullmatch("[a-f0-9]{64}", q["request_sha256"]) and re.fullmatch(
                "[a-f0-9]{64}", q["image_sha256"]
            )
            assert reply["command"] == interpret(q["text"], menu)
            images.add(q["image_sha256"])
            assert (
                queries.setdefault(checkpoint.profile(label), q["request_sha256"])
                == q["request_sha256"]
            )
        else:
            assert not q and reply["command"] == "X"
    assert len(images) <= 1
    expected = {(r["command"], k) for r in answers.values() for k in MODES}
    data = {}
    pre = {}
    for run in record["trials"]:
        pair = run["command"], run["mode"]
        assert pair not in data
        data[pair] = score(run, record["trace"], record["initial"], allowed)
        controls = run["controls"]
        idx = next(
            (i for i, c in enumerate(controls) if c["phase"] in ("sweep", "turn")),
            len(controls),
        )
        assert pre.setdefault(pair[0], controls[:idx]) == controls[:idx]
    assert set(data) == expected
    return [
        dict(
            model=k,
            task=t["index"],
            state=t["state"],
            command=v["command"],
            modes={mode: data[v["command"], mode] for mode in MODES},
        )
        for k, v in answers.items()
    ]


def summary(rows, *, modes=MODES):
    out = {}
    for key in sorted({(r["model"], r["task"]) for r in rows}):
        batch = [r for r in rows if (r["model"], r["task"]) == key]
        vals = {}
        for mode in modes:
            seq = [r["modes"][mode] for r in batch]
            bins = Counter(
                f"{int(r['modes']['direct']['clean'])}{int(r['modes'][mode]['clean'])}"
                for r in batch
            )
            n = bins["10"] + bins["01"]
            tail = sum(math.comb(n, i) for i in range(min(bins["10"], bins["01"]) + 1))
            vals[mode] = dict(
                n=len(seq),
                **{
                    k: sum(x[k] for x in seq)
                    for k in (
                        "native",
                        "stable",
                        "maintained",
                        "clean",
                        "actuated",
                        "returned",
                        "ever",
                        "transient",
                    )
                },
                wrong_motion=sum(bool(x["others"]) for x in seq),
                steps=stats(x["steps"] for x in seq if x["actuated"]),
                against_direct=dict(bins),
                p=min(1, 2 * tail / (2**n)),
            )
        out["%s-%s" % key] = dict(
            proposals=dict(Counter(r["command"] for r in batch)), modes=vals
        )
    return out


def replay(m, t, record):
    from rua_settle.panel import capture, decide, redo, suite

    suite.cv2.setNumThreads(1)
    with TemporaryDirectory() as tmp:
        d = Path(tmp) / "case"
        capture(d, m, t)
        for key, filename in (
            ("geometry", "measure"),
            ("initial", "judge"),
            ("trace", "trace"),
        ):
            assert record[key] == read(d / (filename + ".json"))
        for label, ans in record["answers"].items():
            assert ans == decide(d, m, t, label, ans["request"])
        for run in record["trials"]:
            assert redo(d, m, t, run["command"], run["mode"]) == run


def verify(report, raw=None, source=None, simulation=()):
    study_file = report / "study.json"
    archive = report / "episodes.jsonl.xz"
    if raw:
        assert source
        report.mkdir(parents=True)
        schemas = {}
        with lzma.open(archive, "xt", encoding="utf8", preset=3) as out:
            for split in ("pilot", "test"):
                m = read(raw / split / "protocol.json")
                store(report / (split + ".json"), m)
                schemas[split] = digest(m)
                for i in range(len(m["tasks"])):
                    x = original(raw / split / f"{i:03d}", m["models"])
                    out.write(
                        json.dumps(
                            [split, i, x], separators=(",", ":"), allow_nan=False
                        )
                        + "\n"
                    )
        allowed = subjects(source, m["tasks"])
        store(
            study_file,
            dict(groups=schemas, files=fingerprint(archive), subjects=allowed),
        )
    study = read(study_file)
    assert study["files"] == fingerprint(archive)
    out = {}
    reference = {}
    with lzma.open(archive, "rt", encoding="utf8") as stream:
        for split in ("pilot", "test"):
            m = read(report / (split + ".json"))
            sources(m)
            assert digest(m) == study["groups"][split] and m["split"] == split
            for k, v in m.items():
                if k not in ("when", "tasks", "split"):
                    assert reference.setdefault(k, v) == v
            order = [
                ("libero_90", i, j)
                for j in ((0,) if split == "pilot" else range(1, 50))
                for i in (20, 39)
            ]
            assert [(t["suite"], t["index"], t["state"]) for t in m["tasks"]] == order
            if source:
                assert subjects(source, m["tasks"]) == study["subjects"]
            rows = []
            motion = 0
            for i, t in enumerate(m["tasks"]):
                g, j, x = json.loads(stream.readline())
                assert (g, j) == (split, i)
                rows.extend(case(m, t, x, study["subjects"][t["bddl_sha256"]]))
                motion += len(x["trials"])
                if split in simulation:
                    replay(m, t, x)
            out[split] = dict(results=summary(rows), rows=rows, unique_trials=motion)
            for name, g in out[split]["results"].items():
                print(split, name, [g["modes"][k]["clean"] for k in MODES], flush=True)
        assert not stream.read(1)
    output = report / "summary.json"
    if raw:
        store(output, out)
    assert out == read(output)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", choices=("pilot", "test"))
    args = ap.parse_args()
    verify(
        args.report,
        args.pack_root,
        args.libero_source,
        ["pilot", "test"] if args.simulate == [] else args.simulate or [],
    )
