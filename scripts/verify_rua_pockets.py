"""Audit compartment trials separately from automatic task selection."""

import argparse
from collections import Counter, deque
from datetime import datetime
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import random
import re
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rua_runs import restarts, store
import verify_rua_unified as base
from verify_rua_transfer import ROOT, digest, fingerprint, read

REPORT = ROOT / "docs/agent-rua/pockets"
IDS = (73, 74, 75, 78, 79, 80, 81, 82, 83)
if not __debug__:
    raise RuntimeError("Run without -O")


def order(split):
    if split == "dev":
        return [("libero_10", 5, 0)]
    states = {
        "previous": range(1),
        "early": range(1, 5),
        "late": range(45, 50),
        "middle": range(5, 45),
    }
    rows = []
    for index in (5, *IDS):
        for state in states[split]:
            if (index, state) != (5, 0):
                rows.append(("libero_10" if index == 5 else "libero_90", index, state))
    random.Random(123728).shuffle(rows)
    return rows


def heading(areas):
    out = {k: [] for k in areas}
    assert 2 <= len(out) <= 10
    for i, a, b in ((0, "FRONT", "BACK"), (1, "RIGHT", "LEFT")):
        keys = sorted(out, key=lambda k: areas[k]["center"][i])
        for end, second, label in ((-1, -2, a), (0, 1, b)):
            if (
                abs(areas[keys[end]]["center"][i] - areas[keys[second]]["center"][i])
                >= 0.015
            ):
                out[keys[end]].append(label)
    return {k: " ".join(v) for k, v in out.items()}


def evidence(p, frames):
    """Cross-check the individual aperture, its new binding and local evidence."""
    if not p.get("placed"):
        return False
    assert len(p["queries"]) == 2 and p["selected"] == p["queries"][1]["picked"]
    source, fresh = p["offered"][p["selected"]], p["rebound"]
    assert source["step"] == p["queries"][1]["step"] < fresh["step"]
    assert math.dist(source["center"], fresh["center"]) < 0.008
    assert all(abs(source[k] - fresh[k]) < 0.012 for k in ("length", "width", "wall"))
    assert abs(source["floor"] - fresh["floor"]) < 0.01
    assert p["previous"]["source_cleared"]
    assert [f["reason"] for f in frames] == [
        "look",
        "detail",
        "right",
        "recheck",
        "empty_wrist",
        "empty_wrist",
        "empty_wrist",
        "pre_grasp",
        "transport",
        "released_wrist",
        "after",
    ]
    assert [o["step"] for o in frames[4:6]] == [source["step"], fresh["step"]]
    assert frames[6]["step"] < frames[9]["step"] < frames[10]["step"]
    marks = p["transfer"]
    assert marks[-1]["phase"] == "released" and marks[-1]["jaw_mm"] >= 66
    phases = [m["phase"] for m in marks]
    idx = phases.index("waypoint_3")
    assert phases[idx - 2 :] == [
        "waypoint_1",
        "waypoint_2",
        "waypoint_3",
        "open",
        "withdraw",
        "clear",
        "released",
    ]
    assert math.dist(marks[idx]["target_m"][:2], fresh["center"]) < 1e-7
    found = []
    for k, v in p["changes"].items():
        assert 0 <= v["raised"] <= v["common"]
        assert v["present"] == (v["common"] >= 50 and v["raised"] >= 28)
        if v["present"]:
            found.append(k)
    assert found == [p["expected"]]
    return True


def score(t, record, allowed):
    p, tr, judge = record
    cs, frames, states = tr["controls"], tr["frames"], judge["native_trace"]
    assert judge["identity"] == t and p["instruction"] == t["language"]
    assert 10 <= len(cs) <= base.HORIZON and len(states) == len(cs) + 1 and allowed
    for k, row in enumerate(states):
        assert row["step"] == k and type(row["native"]) is bool
        assert row["poses"].keys() == states[0]["poses"].keys()
        assert all(base.finite(x, 3) for x in row["poses"].values())
    for k, row in enumerate(cs):
        assert row["step"] == k + 1 and base.finite(row["action"], 7)
        assert base.finite(row["proprio"], 8) and max(map(abs, row["action"])) <= 1
        if k < 10:
            assert row["phase"] == "settle" and row["action"] == base.HOLD
    for i, f in enumerate(frames):
        assert 10 <= f["step"] <= len(cs) and f["name"] == f"frame-{i:02}.npz"
        assert re.fullmatch("[a-f0-9]{64}", f["fingerprint"])
        assert not i or f["step"] >= frames[i - 1]["step"]
    asked = p["queries"]
    assert 1 <= len(asked) <= 2 and asked[0]["step"] == 10
    assert [q["kind"] for q in asked] == ["objects", "aperture"][: len(asked)]
    timing, recorded = p["begin"], set()
    for i, q in enumerate(asked):
        assert timing <= q["begin"] <= q["end"] <= p["end"]
        timing = q["end"]
        start, n = q["step"], len(q["holds"])
        base.check_holds(
            cs[start : start + n], "infer", q["begin"], q["holds"], q["end"]
        )
        if not n:
            assert cs[start]["action"] == base.HOLD and cs[start]["phase"] == "refresh"
        recorded.update(range(start, start + max(1, n)))
        assert len(q["requests"]) == (1 if i or p["initial"]["objects"] else 0)
        for r in q["requests"]:
            base.check_request(r, q["begin"], q["end"], 4 if i else 24)
            if not i:
                assert r["choice"] == q["picked"]
                if q["picked"]:
                    assert r["valid"] and re.split("[,>]", r["text"]) == q["picked"]
            else:
                assert r["text"] == q["picked"] and r["text"] in (*p["offered"], "X")
                assert p["hints"] == heading(p["offered"])
                assert q["step"] > asked[0]["step"]
    assert recorded == {
        i for i, row in enumerate(cs) if row["phase"] in ("infer", "refresh")
    }
    assert p["status"] in (
        "observed",
        "MotionStop",
        "BudgetStop",
        "Refusal",
        "abstained",
    )
    if p["status"] == "abstained":
        assert asked[-1]["picked"] in (None, "X")
        assert len(cs) == asked[-1]["step"] + max(len(asked[-1]["holds"]), 1)
    local = evidence(p, frames)
    assert local == (p["status"] == "observed")
    others = {}
    for key, pose in states[10]["poses"].items():
        name = key.removesuffix("_pos")
        if any(a == name or a.startswith(name + "_") for a in allowed):
            continue
        d = max(math.dist(pose, s["poses"][key]) for s in states[10:])
        if d > 0.015:
            others[key] = d
    target = re.findall(r"\b(left|right|back|front) compartment\b", t["language"])
    assert len(target) == 1
    predicted = (
        p.get("hints", {}).get(asked[-1]["picked"], "") if len(asked) == 2 else ""
    )
    native = states[-1]["native"]
    stable = all(o["native"] for o in states[-10:])
    return dict(
        suite=t["suite"],
        index=t["index"],
        state=t["state"],
        asked=target[0],
        predicted=predicted,
        reached=len(asked) == 2,
        directional=target[0].upper() in predicted.split(),
        requests=sum(len(q["requests"]) for q in asked),
        steps=len(cs),
        ever=any(o["native"] for o in states[10:]),
        native=native,
        stable=stable,
        observed=local,
        contradicted=local and not native,
        complete=stable and local and not others,
        wrong_motion=bool(others),
        status=p["status"],
        reason=p["reason"],
        elapsed_ms=base.ms(p["end"] - p["begin"]),
    )


def aggregate(rows):
    counts = {
        k: sum(r[k] for r in rows)
        for k in (
            "reached",
            "directional",
            "requests",
            "ever",
            "native",
            "stable",
            "observed",
            "contradicted",
            "complete",
            "wrong_motion",
        )
    }
    return dict(
        n=len(rows),
        **counts,
        statuses=dict(Counter(r["status"] for r in rows)),
        reasons=dict(Counter(r["reason"] for r in rows if r["reason"])),
        steps=base.stats(r["steps"] for r in rows),
        elapsed_ms=base.stats(r["elapsed_ms"] for r in rows),
    )


def replay(t, record, v):
    from rua_pockets import operate
    from platform_env import trial
    import decide

    p, tr, judge = record
    pending = deque(p["queries"])

    def query(log, kind, frame, action, advance):
        item = pending.popleft()
        assert kind == item["kind"] and frame.step == item["step"]
        replies.extend(item["requests"])
        answer, history = action()
        assert not replies
        for _ in item["holds"]:
            advance(base.HOLD, "infer")
        if not item["holds"]:
            advance(base.HOLD, "refresh")
        log["queries"].append(dict(item, picked=answer, requests=history))
        return answer

    replies = deque()

    def infer(req, profile):
        q = replies.popleft()
        blob = json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode()
        assert (
            sha256(blob).hexdigest() == q["request_sha256"] and profile == v["profile"]
        )
        return {
            k: q[k]
            for k in (
                "text",
                "sent",
                "first",
                "end",
                "input_tokens",
                "output_tokens",
                "request_sha256",
            )
        }

    with (
        TemporaryDirectory() as tmp,
        trial(Path(tmp), t) as env,
        patch.object(operate, "query", query),
        patch.object(
            decide, "HTTPConnection", side_effect=AssertionError("Offline replay")
        ),
    ):
        got = operate.play(
            t["language"],
            v["profile"],
            v["panel"],
            env.state,
            env.photo,
            env.advance,
            infer,
        )
        assert not pending and not replies
        assert env.trace == tr["controls"] and env.photos == tr["frames"]
        assert env.privileged == judge["native_trace"]
        assert base.canonical(
            json.loads(json.dumps(got, allow_nan=False))
        ) == base.canonical(p)


def verify(report, study, source=None, simulate=()):
    assert study["schema"] == "rua-pockets-1"
    batches = study["batches"]
    assert (
        len(set(batches)) == len(batches) and batches and set(simulate) <= set(batches)
    )
    assert set(study["restarts"]) <= set(batches)
    if study["registered"]:
        reg = read(report / "protocol.json")
        assert (
            digest(reg) == study["registered"]
            and datetime.fromisoformat(reg["when"]).tzinfo
        )
    archive = report / base.ARCHIVE
    assert archive.with_suffix(".xz.sha256").read_text().split() == [
        fingerprint(archive),
        archive.name,
    ]
    if simulate:
        from rua_pockets.experiment import manifest, grid

        grid.cv2.setNumThreads(1)
    seen, results, previous = {}, {}, {}
    with lzma.open(archive, "rt", encoding="utf8") as stream:
        for name in batches:
            tag, m, allowed, records = json.loads(stream.readline())
            assert tag == name
            base.check_restart(records, study["restarts"].get(name, []))
            v = m["version"]
            model, mode, split = v["release"], v["panel"], m["split"]
            assert name == f"{model}-{mode}-{split}" and mode in ("labels", "buttons")
            assert v["endpoint"] == base.checkpoint.spec(model)
            assert v["profile"] == base.checkpoint.profile(model)
            assert (v["step_limit"], v["settle"], v["hz"]) == (base.HORIZON, 10, 20)
            assert v["views"] == dict(look=448, close=1344, side=1280, wrist=448)
            common = [v[k] for k in ("sources", "libero", "versions")]
            assert seen.setdefault("common", common) == common
            for file, h in v["sources"].items():
                assert not Path(file).is_absolute() and ".." not in Path(file).parts
                assert fingerprint(ROOT / file) == h
            for k in ("act", "operate", "panel", "regions", "experiment"):
                assert f"scripts/rua_pockets/{k}.py" in v["sources"]
            assert [(t["suite"], t["index"], t["state"]) for t in m["tasks"]] == order(
                split
            )
            assert set(allowed) == {t["bddl_sha256"] for t in m["tasks"]}
            if source:
                assert allowed == base.subjects(source, m["tasks"])
            if split != "dev":
                assert f"{model}-{mode}-dev" in results
                assert study["registered"] and reg["groups"][name] == digest(m)
            if name in simulate:
                assert m == manifest(model, mode, split)
            rows = []
            for i, (t, data) in enumerate(zip(m["tasks"], records, strict=True)):
                try:
                    r = score(t, data, allowed[t["bddl_sha256"]])
                    rows.append(r)
                    initial = [t, data[1]["frames"][:3], data[2]["native_trace"][:11]]
                    assert (
                        seen.setdefault(t["state_sha256"] + t["bddl_sha256"], initial)
                        == initial
                    )
                    if name in simulate:
                        replay(t, data, v)
                except Exception as e:
                    raise RuntimeError(f"{name} {i}") from e
            result = dict(total=aggregate(rows), rows=rows)
            key = model, split
            if key in previous:
                prior = previous[key]
                result["paired_vs"] = prior
                result["paired"] = {
                    item: dict(
                        Counter(
                            str(int(a[item])) + str(int(b[item]))
                            for a, b in zip(results[prior]["rows"], rows, strict=True)
                        )
                    )
                    for item in ("directional", "native", "complete")
                }
            previous[key] = name
            results[name] = result
        assert not stream.read()
    return results


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        assert a.libero_source
        assert all(
            restarts(a.pack_root / n) == study["restarts"].get(n, [])
            for n in study["batches"]
        )
        base.pack(a.report, study, a.pack_root, a.libero_source)
    selected = () if a.simulate is None else a.simulate or study["batches"]
    summary = verify(a.report, study, a.libero_source, selected)
    if a.pack_root:
        store(a.report / "summary.json", summary)
    assert read(a.report / "summary.json") == summary
    for k, item in summary.items():
        row = item["total"]
        print(
            k,
            [
                row[f]
                for f in (
                    "n",
                    "reached",
                    "directional",
                    "native",
                    "complete",
                    "contradicted",
                    "wrong_motion",
                )
            ],
        )


if __name__ == "__main__":
    main()
