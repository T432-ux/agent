"""Independent scores and optional exact control, visual and physics replay for LIBERO-Spatial."""

import argparse
from collections import Counter, deque
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from rua_revision import checkpoint
from rua_runs import restarts
from verify_rua_compact import raw_group
from verify_rua_stream import ROOT, check_restart, ms, stats
from verify_rua_transfer import digest, fingerprint, read, replay_physics

if not __debug__:
    raise RuntimeError("Assertions are required")

REPORT = ROOT / "docs/agent-rua/rim"
ARCHIVE = "episodes.jsonl.xz"
IDLE = [0.0] * 6 + [-1.0]
PHASES = [
    "approach",
    "descend",
    "close",
    "lift",
    "carry",
    "lower",
    "open",
    "withdraw",
    "clear",
]


def predicates(source, tasks):
    directory = source / "libero/libero/bddl_files/libero_spatial"
    paths = {fingerprint(p): p for p in directory.glob("*.bddl")}
    mapping = {}
    for t in tasks:
        key = t["bddl_sha256"]
        expr = paths[key].read_text().split("(:goal", 1)[1]
        m = re.fullmatch(r"\s*\(And\s+\(On\s+(\w+)\s+(\w+)\)\s*\)\s*\)\s*\)\s*", expr)
        assert m and m.group(1) != m.group(2)
        mapping[key] = list(m.groups())
    return mapping


def judge(states, expected, actions):
    """Do not use proposed tags or detector output to decide which item moved."""
    src, dst = (p + "_pos" for p in expected)
    assert len(states) == len(actions) + 1
    ref = states[10]["poses"]
    assert {src, dst} <= ref.keys() and not states[10]["native"]
    for i, s in enumerate(states):
        assert s["step"] == i and type(s["native"]) is bool
        assert ref.keys() == s["poses"].keys()
        for v in s["poses"].values():
            assert len(v) == 3 and all(math.isfinite(x) for x in v)

    def excursion(name):
        return max(math.dist(s["poses"][name], ref[name]) for s in states[10:])

    bystanders = sorted(k for k in ref if k not in (src, dst) and excursion(k) > 0.015)
    raised = max(
        (
            s["poses"][src][2] - ref[src][2]
            for c, s in zip(actions, states[1:], strict=True)
            if c["phase"] in ("lift", "carry")
        ),
        default=0.0,
    )
    native = states[-1]["native"]
    stable = all(s["native"] for s in states[-10:])
    goal_error = math.dist(states[-1]["poses"][src][:2], states[-1]["poses"][dst][:2])
    return dict(
        native=native,
        stable=stable,
        ever=any(s["native"] for s in states[10:]),
        by_230=any(s["native"] for s in states[10:231]),
        wrong_motion=bool(bystanders),
        others=bystanders,
        lift=raised > 0.045,
        raised_mm=round(1000 * raised, 3),
        destination_mm=round(1000 * excursion(dst), 3),
        center_error_mm=round(1000 * goal_error, 3),
    )


def score(t, items, goal):
    p, tr, j = items
    assert (
        t == j["identity"]
        and t["suite"] == "libero_spatial"
        and p["instruction"] == t["language"]
    )
    controls = tr["controls"]
    raw = tr["frames"]
    assert 10 <= len(controls) <= 300 and raw
    d = judge(j["native_trace"], goal, controls)
    h = len(p["holds"])
    n = 10 + h
    for i, c in enumerate(controls):
        assert i + 1 == c["step"] and len(c["action"]) == 7 and len(c["proprio"]) == 8
        assert all(math.isfinite(x) for x in c["proprio"])
        assert all(-1 <= x <= 1 for x in c["action"])
        if i < n:
            assert c["action"] == IDLE and c["phase"] == (
                "settle" if i < 10 else "infer"
            )
    assert p["begin"] <= p["end"] and len(p["requests"]) <= 1
    assert p["initial"]["step"] == 10
    assert [r["step"] for r in raw] == [10] + ([n] if p["current"] else []) + (
        [len(controls)] if p["evidence"] else []
    )
    for i, f in enumerate(raw):
        assert f["reason"] == "detail" and f["name"] == f"frame-{i:02d}.npz"
        assert re.fullmatch("[0-9a-f]{64}", f["fingerprint"])
    choice = None
    if p["requests"]:
        (q,) = p["requests"]
        assert (
            p["begin"]
            <= p["submitted"]
            <= q["sent"]
            <= q["first"]
            <= q["end"]
            <= p["answer"]
            <= p["end"]
        )
        assert 0 < q["output_tokens"] <= 6 and q["input_tokens"] > 0 and q["step"] == 10
        assert q["keys"] == list(p["initial"]["items"])
        for k in ("image_sha256", "request_sha256"):
            assert re.fullmatch("[a-f0-9]{64}", q[k])
        prev = p["submitted"]
        for i, (a, b) in enumerate(p["holds"]):
            assert (
                prev <= a <= b <= p["answer"]
                and a >= p["submitted"] + (i + 1) * 50_000_000
            )
            prev = b
        choice = q["text"]
        if p["current"]:
            assert len(choice) == len(set(choice)) == 2 and set(choice) <= set(
                q["keys"]
            )
            assert p["current"]["step"] == n
    else:
        assert not p["current"] and not h and p["status"] == "Refusal"
    if p["dispatched"] is not None:
        assert p["answer"] <= p["dispatched"] <= p["end"]
        assert p["proprio"] == controls[n - 1]["proprio"]
        route = p["route"]
        assert route["step"] == n
        assert [route["source"], route["destination"]] == p["refs"]
        src, dst = [p["current"]["items"][k] for k in p["refs"]]
        for i in (0, 1):
            assert (
                abs(
                    (dst["xy"][i] - src["xy"][i])
                    - (route["release"][i] - route["grip"][i])
                )
                < 1e-9
            )
        assert route["transit"] >= max(route["grip"][2], route["release"][2]) + 0.05
    else:
        assert len(controls) == n and not p["route"] and not p["marks"]
    groups = []
    for c in controls[n:]:
        name = c["phase"]
        if not groups or groups[-1] != name:
            groups.append(name)
        assert c["action"][-1] == (
            1 if name in ("close", "lift", "carry", "lower") else -1
        )
    assert groups in [
        g[: len(groups)]
        for g in (PHASES, ["approach", "descend", "close", "reopen", "withdraw"])
    ]
    assert [m["phase"] for m in p["marks"]] == groups[: len(p["marks"])]
    confirmed = p["status"] == "verified"
    assert p["status"] in (
        "verified",
        "unconfirmed",
        "MotionStop",
        "BudgetStop",
        "Refusal",
        "abstained",
    )
    if p["evidence"]:
        a = p["evidence"]
        assert a["step"] == len(controls) and len(p["marks"]) == len(groups) == len(
            PHASES
        )
        assert p["closed"]["rise"] > 0.045 and p["closed"]["lifted_m"] >= 0.0015
        assert confirmed == a["confirmed"] == (a["vacated"] and len(a["matched"]) == 1)
        assert p["status"] in ("verified", "unconfirmed")
    else:
        assert not confirmed and p["status"] != "unconfirmed"
    complete = confirmed and d["stable"] and d["lift"] and not d["wrong_motion"]
    return dict(
        index=t["index"],
        state=t["state"],
        language=t["language"],
        status=p["status"],
        reason=p["reason"],
        choice=choice,
        steps=len(controls),
        inference_steps=h,
        requests=len(p["requests"]),
        phase=controls[-1]["phase"],
        verified=confirmed,
        complete=complete,
        false_confirmation=confirmed and not d["native"],
        first_action_ms=ms(p["dispatched"] - p["begin"]) if p["dispatched"] else None,
        model_ms=ms(q["end"] - q["sent"]) if p["requests"] else None,
        elapsed_ms=ms(p["end"] - p["begin"]),
        **d,
    )


def aggregate(rows):
    counters = (
        "complete",
        "native",
        "stable",
        "by_230",
        "ever",
        "lift",
        "verified",
        "wrong_motion",
        "false_confirmation",
        "requests",
    )
    times = ("first_action_ms", "model_ms", "steps", "inference_steps", "elapsed_ms")
    return dict(
        n=len(rows),
        **{k: sum(r[k] for r in rows) for k in counters},
        **{k: stats(r[k] for r in rows) for k in times},
        statuses=dict(Counter(r["status"] for r in rows)),
        tasks={
            str(i): [
                sum(r["complete"] for r in rows if r["index"] == i),
                sum(r["native"] for r in rows if r["index"] == i),
                sum(r["index"] == i for r in rows),
            ]
            for i in range(10)
        },
    )


def plain(value):
    return json.loads(json.dumps(value, allow_nan=False))


def replay(t, data, v, *, build_packet=None):
    from vessels import trial
    from cycle import observe
    from contact import Pinch, choose, evidence
    from resolve import packet, match, selection
    from servo import MotionStop, Refusal
    from simulator import BudgetStop
    import numpy as np

    p, tr, j = data
    frames = deque()
    with TemporaryDirectory() as tmp:
        d = Path(tmp)
        for name, entry in zip(("trace", "judge"), (tr, j), strict=True):
            (d / (name + ".json")).write_text(json.dumps(entry))
        replay_physics(d, t, environment=trial, inspect=lambda _, f: frames.append(f))
    first = frames.popleft()
    table, labels, obs = observe(first)
    assert plain(obs) == p["initial"]
    controls = tr["controls"]
    index = 10 + len(p["holds"])

    def state():
        return np.asarray(controls[index - 1]["proprio"])

    def advance(u, phase):
        nonlocal index
        if index == 300:
            raise BudgetStop("Simulation step budget reached")
        nxt = controls[index]
        assert phase == nxt["phase"]
        np.testing.assert_allclose(u, nxt["action"], rtol=0, atol=1e-8)
        index += 1
        return state()

    marks = []
    closed = {}
    status, reason = "abstained", None
    out = None
    try:
        if len(labels) < 2:
            raise Refusal("Fewer than two visible rims")
        req = p["requests"][0]
        body, meta = (build_packet or packet)(
            first, table, labels, t["language"], v["profile"], v["mode"]
        )
        assert meta == {k: req[k] for k in meta}
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert sha256(raw).hexdigest() == req["request_sha256"]
        selected = selection(req["text"], labels)
        if selected:
            current = frames.popleft()
            plane, items, now = observe(current)
            assert plain(now) == p["current"]
            if abs(plane - table) > 0.003:
                raise Refusal("Support estimate changed")
            a, b = [match(items, s)[0] for s in selected]
            route = choose(current, plane, items, a, b, state())
            assert plain(route.dump()) == p["route"]
            arm = Pinch(state, advance, None, witness=closed)
            marks = arm.marks
            arm.run(route)
            out = evidence(frames.popleft(), items[a], items[b])
            status = "verified" if out["confirmed"] else "unconfirmed"
    except (BudgetStop, Refusal, MotionStop) as err:
        status, reason = type(err).__name__, str(err)
    assert (
        plain(marks) == p["marks"]
        and plain(out) == p["evidence"]
        and plain(closed) == p["closed"]
    )
    assert (
        (status, reason) == (p["status"], p["reason"])
        and index == len(controls)
        and not frames
    )


def pack(raw, report, source, study):
    path = report / ARCHIVE
    with lzma.open(path, "xt", encoding="utf8", preset=4) as out:
        for name in study["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            root = raw if "-more-" not in name else raw / study["more_folder"]
            m, rs = raw_group(root, name)
            assert restarts(root / name) == study["restarts"].get(name, [])
            for rel, key in m["version"]["sources"].items():
                assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                file = ROOT / rel
                if (
                    rel.startswith("scripts/rua_rim/")
                    and (raw / (name + "-src")).is_dir()
                ):
                    file = raw / (name + "-src") / file.name
                assert fingerprint(file) == key
            item = [name, m, predicates(source, m["tasks"]), rs]
            line = json.dumps(
                item, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            assert "/home/" not in line
            out.write(line + "\n")
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {ARCHIVE}\n")


def verify(report, study, simulate=(), source=None):
    assert set(simulate) <= set(study["current"])
    if simulate:
        sys.path[:0] = [str(ROOT / "scripts/rua_rim"), str(ROOT / "src")]
        from vessels import manifest
        import cv2

        cv2.setNumThreads(1)
    path = report / ARCHIVE
    assert fingerprint(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    batches, inputs, drivers, versions, active, joined = {}, {}, {}, {}, {}, {}
    with lzma.open(path, "rt", encoding="utf8") as f:
        for name in study["batches"]:
            batch, m, goals, rs = json.loads(f.readline(128 << 20))
            assert batch == name and batch not in batches
            check_restart(rs, study["restarts"].get(name, []))
            v = m["version"]
            split, model, mode = m["split"], v["release"], v["mode"]
            assert v["profile"] == checkpoint.profile(model) and v[
                "server"
            ] == checkpoint.spec(model)
            assert mode in ("image", "metric")
            assert (v["horizon"], v["settle"], v["hz"], v["max_tokens"]) == (
                300,
                10,
                20,
                6,
            )
            if source:
                assert goals == predicates(source, m["tasks"])
            if split == "dev":
                states = [0]
            elif split == "new":
                states = list(range(1, 5))
            else:
                assert re.fullmatch(r"more-(05|10|15|20|25|30|35|40|45)", split)
                start = int(split[-2:])
                states = list(range(start, start + 5))
            assert [(t["index"], t["state"]) for t in m["tasks"]] == [
                (i, k) for k in states for i in range(10)
            ]
            current = name in study["current"]
            if current:
                for rel, h in v["sources"].items():
                    assert ".." not in Path(rel).parts and not Path(rel).is_absolute()
                    assert fingerprint(ROOT / rel) == h
                same = [v[k] for k in ("libero", "versions", "sources")]
                assert drivers.setdefault("core", same) == same
                assert v == versions.setdefault((model, mode), v)
                assert (model, mode, split) not in active
                active[model, mode, split] = batch
                if split != "dev":
                    lock, h = study["registered"][name]
                    assert (
                        lock
                        == "protocol-"
                        + ("new" if split == "new" else "more")
                        + "-"
                        + ("fast" if model == "fast" else "base")
                        + ".json"
                    )
                    reg = read(report / lock)
                    assert digest(reg) == h
                    assert reg["groups"][f"{model}-{mode}-{split}"] == digest(m)
                if name in simulate:
                    assert m == manifest(model, mode, split)
            rows = []
            for i, (t, data) in enumerate(zip(m["tasks"], rs, strict=True)):
                try:
                    p, tr, _ = data
                    r = score(t, data, goals[t["bddl_sha256"]])
                    rows.append(r)
                    if current:
                        key = (t["index"], t["state"])
                        frame = [t, tr["frames"][0], p["initial"], tr["controls"][:10]]
                        assert inputs.setdefault(key, frame) == frame
                        if p["requests"]:
                            q = p["requests"][0]
                            assert (
                                inputs.setdefault((key, "png"), q["image_sha256"])
                                == q["image_sha256"]
                            )
                            assert (
                                inputs.setdefault(
                                    (key, mode, v["profile"]), q["request_sha256"]
                                )
                                == q["request_sha256"]
                            )
                        bucket = joined.setdefault((model, mode), {})
                        assert key not in bucket
                        bucket[key] = r
                    if name in simulate:
                        replay(t, data, v)
                except Exception as exc:
                    raise RuntimeError(f"Rim evidence error {name}/{i:03d}") from exc
            batches[name] = dict(rows=rows, summary=aggregate(rows))
            a = batches[name]["summary"]
            print(
                name,
                {
                    k: a[k]
                    for k in (
                        "complete",
                        "native",
                        "n",
                        "wrong_motion",
                        "false_confirmation",
                    )
                },
                flush=True,
            )
        assert not f.read(1)
    assert set(active.values()) == set(study["current"])
    assert {n for (_, _, split), n in active.items() if split != "dev"} == set(
        study["registered"]
    )
    for model, mode in joined:
        assert (model, mode, "dev") in active
    comparisons = {}
    for model, mode, s in active:
        if mode != "metric" or (model, "image", s) not in active:
            continue
        left = batches[active[model, "image", s]]["rows"]
        right = batches[active[model, mode, s]]["rows"]
        pairs = Counter(
            f"{int(a['complete'])}{int(b['complete'])}"
            for a, b in zip(left, right, strict=True)
        )
        comparisons[f"{model}-{s}"] = dict(pairs)
    grids = {}
    for (model, mode), cases in joined.items():
        if max(k for i, k in cases) < 5:
            continue
        assert set(cases) == {(i, k) for i in range(10) for k in range(50)}
        grids[model + "-" + mode] = dict(
            fresh=aggregate([r for (_, k), r in cases.items() if k >= 5]),
            full=aggregate(list(cases.values())),
        )
    return dict(study=digest(study), batches=batches, paired=comparisons, grids=grids)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--simulate", nargs="*", metavar="BATCH")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        if not a.libero_source:
            ap.error("Need original BDDL files")
        pack(a.pack_root, a.report, a.libero_source, study)
    sim = study["current"] if a.simulate == [] else a.simulate or ()
    results = verify(a.report, study, sim, a.libero_source)
    path = a.report / "summary.json"
    if a.pack_root:
        with path.open("x") as f:
            json.dump(results, f, indent=2, ensure_ascii=False, allow_nan=False)
            f.write("\n")
    assert results == read(path)
    print("Verified rim geometry records, original predicates, and final outcomes.")


if __name__ == "__main__":
    main()
