"""Audit bounded visual programs and their original LIBERO contacts without a model service."""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory

from rua_runs import restarts
from verify_rua_stream import check_restart, stats, ms
from verify_rua_transfer import read, digest, fingerprint, replay_physics, ROOT
from rua_transfer.serve_models import spec

if not __debug__:
    raise RuntimeError("The verifier requires assertions")
REPORT = ROOT / "docs/agent-rua/compact"
ARCHIVE = "episodes.jsonl.xz"


def goals(source, tasks):
    files = {
        fingerprint(p): p
        for p in (source / "libero/libero/bddl_files").glob("*/*.bddl")
    }
    result = {}
    for t in tasks:
        h = t["bddl_sha256"]
        tail = files[h].read_text().split("(:goal", 1)[1]
        pattern = r"\(In\s+(\w+)\s+(\w+)_contain_region\)"
        assert re.fullmatch(
            r"\s*\(And\s+(?:" + pattern + r"\s*){1,2}\)\s*\)\s*\)\s*", tail
        )
        matches = re.findall(pattern, tail)
        assert len({v for _, v in matches}) == 1
        result[h] = [k for k, _ in matches]
    return result


def selected(p, v):
    answers = []
    qs = p["requests"]
    start = p["submitted"]
    mode = v["mode"]
    if v.get("viewpoint"):
        assert v["viewpoint"] == 1 and mode in ("single", "twin", "angles", "sweep")
        mode = "single"
    keys = [obj["ref"] for obj in p["initial"]["objects"]]
    assert len(set(keys)) == len(keys)
    assert mode in ("single", "review")
    assert len(qs) <= (1 if mode == "single" else 3)
    if not keys:
        assert not qs
        return None
    assert qs
    for idx, q in enumerate(qs):
        assert start <= q["sent"] <= q["first"] <= q["end"] <= p["answer"]
        start = q["end"]
        assert idx == q["variant"]
        for k in ("image_sha256", "request_sha256"):
            assert re.fullmatch("[0-9a-f]{64}", q[k])
        assert q["input_tokens"] > 0 and 0 < q["output_tokens"] <= 24
        order = (keys, keys[::-1], keys[1::2] + keys[::2])[idx]
        labels = [f"{chr(65 + j)}{idx + 1}" for j in range(len(keys))]
        mapping = dict(zip(labels, order, strict=True))
        assert mapping == q["mapping"]
        tokens = re.split("[,>]", q["text"])
        valid = bool(
            re.fullmatch(r"[A-Z]\d+(?:,[A-Z]\d+)?>[A-Z]\d+", q["text"])
            and len(set(tokens)) == len(tokens)
            and set(tokens) <= mapping.keys()
            and (
                not v.get("explicit_both")
                or not re.search(r"\bboth\b", p["instruction"], re.I)
                or len(tokens) == 3
            )
        )
        choice = [mapping[k] for k in tokens] if valid else None
        assert q["valid"] == (valid or q["text"] == "X") and choice == q["choice"]
        if mode == "single":
            return choice
        for prev in answers:
            if prev == choice or (
                prev
                and choice
                and prev[-1] == choice[-1]
                and set(prev[:-1]) == set(choice[:-1])
            ):
                assert idx == len(qs) - 1
                return prev
        answers.append(choice)
    assert len(qs) == 3
    return None


def score(t, data, v, predicate):
    p, trace, j = data
    assert t == j["identity"] and t["language"] == p["instruction"]
    assert not any(
        k in json.dumps(p)
        for k in (
            "bddl_sha256",
            "_1_pos",
            "native_trace",
            "state_sha256",
            "_contain_region",
        )
    )
    qs = p["requests"]
    assert p["begin"] <= p["submitted"] <= p["answer"] <= p["end"]
    choice = selected(p, v)
    assert p["choice"] == choice
    seq = trace["controls"]
    states = j["native_trace"]
    frames = trace["frames"]
    assert 10 <= len(seq) <= v["horizon"][t["suite"]] and len(states) == len(seq) + 1
    assert len(predicate) == (2 if t["suite"] == "libero_10" else 1)
    assert [f["step"] for f in states] == list(range(len(states)))
    assert not any(f["native"] for f in states[:11])
    for k in states:
        assert (
            type(k["native"]) is bool and k["poses"].keys() == states[0]["poses"].keys()
        )
        assert all(
            len(x) == 3 and all(math.isfinite(a) for a in x)
            for x in k["poses"].values()
        )
    assert all(
        f["step"] == i + 1
        and len(f["action"]) == 7
        and len(f["proprio"]) == 8
        and all(math.isfinite(x) and abs(x) <= 1 for x in f["action"])
        and all(math.isfinite(x) for x in f["proprio"])
        for i, f in enumerate(seq)
    )
    assert [f["reason"] for f in frames[:2]] == ["look", "detail"]
    assert frames[0]["step"] == frames[1]["step"] == p["initial"]["step"] == 10
    if v.get("viewpoint"):
        sides = [f for f in frames if f["reason"] in ("left", "right")]
        if v["mode"] in ("angles", "sweep"):
            assert sides == [frames[2]]
            assert frames[2]["step"] == 10 and frames[2]["reason"] == "right"
            assert frames[2]["fingerprint"] != frames[1]["fingerprint"]
        else:
            assert not sides
    assert [f["step"] for f in frames] == sorted(f["step"] for f in frames)
    assert all(
        f["step"] <= len(seq) and re.fullmatch("[a-f0-9]{64}", f["fingerprint"])
        for f in frames
    )
    holds = p["holds"]
    cursor = 10 + len(holds)
    assert cursor <= len(seq)
    for i, f in enumerate(seq[:cursor]):
        assert f["phase"] == ("settle" if i < 10 else "infer")
        assert f["action"] == [0] * 6 + [-1]
    for i, (a, b) in enumerate(holds):
        assert p["submitted"] + (i + 1) * 50_000_000 <= a <= b <= p["answer"]
        if i:
            assert a >= holds[i - 1][1]
    moves = p["actions"]
    assert bool(choice) == bool(moves)
    assert len(moves) <= (len(choice) - 1 if choice else 0)
    previous = p["answer"]
    released = 0
    dispatched = []
    checks = []
    for i, action in enumerate(moves):
        assert action["step"] == action["before"]["step"] == cursor
        assert previous <= action["camera"] <= p["end"]
        assert action["source"] == choice[i] and action["receiver"] == choice[-1]
        assert any(f["reason"] == "recheck" and f["step"] == cursor for f in frames)
        if action["dispatched"] is None:
            assert (
                i == len(moves) - 1 and p["status"] == "Refusal" and not action["after"]
            )
            break
        assert action["camera"] <= action["dispatched"] <= p["end"]
        previous = action["dispatched"]
        dispatched.append(previous)
        if v.get("palm_offset"):
            x, y, z = action["offset_m"]
            assert z == 0 and math.hypot(x, y) <= 0.026001
        if v.get("viewpoint"):
            if v["mode"] == "sweep":
                assert type(action["alternate"]) is bool
                assert abs(action["yaw_rad"]) <= math.pi
            else:
                assert "alternate" not in action and "yaw_rad" not in action
        assert len(set(action["refs"])) == 2
        assert set(action["refs"]) <= {o["ref"] for o in action["before"]["objects"]}
        if not action["after"]:
            assert i == len(moves) - 1 and p["status"] in ("MotionStop", "BudgetStop")
            cursor = len(seq)
            break
        end = action["after"]["step"]
        assert cursor < end <= len(seq)
        segment = seq[cursor:end]
        phases = list(dict.fromkeys(f["phase"] for f in segment))
        required = [
            "inspect",
            "approach",
            "descend",
            "close",
            "waypoint_1",
            "waypoint_2",
            "waypoint_3",
            "open",
            "withdraw",
            "clear",
        ]
        assert [k for k in phases if k in required] == required
        assert segment[-1]["proprio"][-1] > 0.066 and segment[-1]["action"][-1] < 0
        assert action["marks"][-1]["phase"] == "released"
        cameras = [f["reason"] for f in frames if cursor < f["step"] <= end]
        for kind in (
            "empty_wrist",
            "pre_grasp",
            "transport",
            "released_wrist",
            "after",
        ):
            assert kind in cameras
        e = action["evidence"]
        if v.get("wrist_if_hidden"):
            prior = action.get("overhead", e)
            expected = (
                prior.get("source_footprint_pixels", 20) < 20
                and prior.get("matched_wrist_cells", 0) >= 40
                and prior.get("raised_cells", 0) >= 14
            )
            assert expected == ("overhead" in action)
            assert cameras.count("source_wrist") == int(expected)
            if expected:
                assert any(
                    f["reason"] == "source_wrist" and f["step"] == end for f in frames
                )
                assert not prior["source_cleared"] and not prior["supported"]
                assert [prior[k] for k in ("matched_wrist_cells", "raised_cells")] == [
                    e[k] for k in ("matched_wrist_cells", "raised_cells")
                ]
        if "raised_cells" in e:
            assert e["source_cleared"] == (
                e["visible_support_pixels"] >= 20
                and e["visible_support_pixels"] > 0.7 * e["source_footprint_pixels"]
            )
            assert e["supported"] == (
                e["source_cleared"]
                and e["matched_wrist_cells"] >= 40
                and e["raised_cells"] >= 14
            )
        else:
            assert not e["supported"]
        checks.append(e["supported"])
        released += 1
        cursor = end
        if not e["supported"]:
            assert i == len(moves) - 1 and p["status"] == "unconfirmed"
    assert cursor == len(seq)
    # Derive local completion from the *entire* sequence. Even correct camera
    # evidence on the first pick alone cannot certify a two-part program.
    verified = bool(choice and released == len(choice) - 1 and all(checks))
    assert (p["status"] == "verified") == verified
    assert (p["status"] == "abstained") == (choice is None)
    assert (p["status"] == "unconfirmed") == (False in checks)
    assert p["status"] in {
        "verified",
        "abstained",
        "unconfirmed",
        "BudgetStop",
        "Refusal",
        "MotionStop",
    }
    assert bool(p["reason"]) == (p["status"] in {"BudgetStop", "MotionStop", "Refusal"})
    assert not (p["status"] == "BudgetStop" and len(seq) != v["horizon"][t["suite"]])
    if not (verified or p["status"] == "unconfirmed" or choice is None):
        assert moves[-1]["after"] is None
    native = bool(states[-1]["native"])
    stable = all(f["native"] for f in states[-10:])
    origins = states[10]["poses"]
    offsets = {
        k: max(math.dist(s["poses"][k], xyz) for s in states[10:])
        for k, xyz in origins.items()
    }
    wanted = {key + "_pos" for key in predicate}
    assert wanted <= offsets.keys()
    bystanders = sorted(k for k in offsets if k not in wanted and offsets[k] > 0.015)
    moved = sum(offsets[k] > 0.03 for k in wanted)
    complete = bool(
        verified and stable and not bystanders and released == len(wanted) == moved
    )
    # Object movement is diagnostic only. No answer is sent to the policy.
    return dict(
        suite=t["suite"],
        index=t["index"],
        state=t["state"],
        language=t["language"],
        complete=complete,
        native=native,
        stable=stable,
        ever=any(i["native"] for i in states),
        status=p["status"],
        reason=p["reason"],
        wrong_motion=bool(bystanders),
        others=bystanders,
        moved=moved,
        verified=verified,
        false_confirmation=verified and not native,
        partial=bool(not complete and released and len(wanted) > 1),
        unsupported_count=bool(choice and len(choice) - 1 != len(wanted)),
        selected_count=len(choice) - 1 if choice else 0,
        transferred=released,
        dispatches=len(dispatched),
        choice=choice,
        abstained=not choice,
        steps=len(seq),
        inference_steps=len(holds),
        requests=len(qs),
        input_tokens=sum(r["input_tokens"] for r in qs),
        output_tokens=sum(r["output_tokens"] for r in qs),
        turn_ms=[ms(q["end"] - q["sent"]) for q in qs],
        decide_ms=ms(p["answer"] - p["submitted"]),
        capture_to_action_ms=ms(dispatched[0] - p["begin"]) if dispatched else None,
        elapsed_ms=ms(p["end"] - p["begin"]),
        **(
            {
                "alternates": sum(bool(a.get("alternate")) for a in moves),
                "capture_ms": ms(p["submitted"] - p["begin"]),
            }
            if v.get("viewpoint")
            else {}
        ),
    )


def aggregate(rows):
    totals = {
        k: sum(r[k] for r in rows)
        for k in (
            "complete",
            "native",
            "stable",
            "ever",
            "wrong_motion",
            "false_confirmation",
            "partial",
            "unsupported_count",
            "verified",
            "transferred",
            "dispatches",
            "abstained",
            "inference_steps",
            "requests",
            "input_tokens",
            "output_tokens",
        )
    }
    for k in ("capture_to_action_ms", "decide_ms", "elapsed_ms", "steps"):
        totals[k] = stats(r[k] for r in rows)
    if rows and "alternates" in rows[0]:
        totals["alternates"] = sum(r["alternates"] for r in rows)
        totals["capture_ms"] = stats(r["capture_ms"] for r in rows)
    return dict(
        n=len(rows),
        **totals,
        statuses=dict(Counter(r["status"] for r in rows)),
        turn_ms=stats(t for r in rows for t in r["turn_ms"]),
    )


def raw_group(root, name):
    d = root / name
    m = read(d / "manifest.json")
    return m, [
        [
            read(d / f"{i:03}" / (part + ".json"))
            for part in ("public", "trace", "judge")
        ]
        for i in range(len(m["tasks"]))
    ]


def replay(t, data, version):
    sys.path[:0] = [
        str(ROOT / k)
        for k in (
            "src",
            "scripts/rua_stream",
            "scripts/rua_transfer",
            "scripts/rua_compact",
        )
    ]
    from lab import trial
    from choose import layout, packet
    from dataclasses import replace
    from execute import rebind, clearance, allocate, needs_wrist
    from servo import plan
    from sensing import measure, deposition_evidence

    p, trace, j = data
    extra = version.get("viewpoint")
    mode = version["mode"]
    environment = trial
    if extra:
        sys.path.insert(0, str(ROOT / "scripts/rua_viewpoint"))
        from products import Paired, payload
        from rig import equipped
        from sweep import approach, geometry_id

        assert geometry_id() == version["palm_sha256"]
        if mode in ("angles", "sweep"):
            environment = equipped
    frames = []
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, item in (("trace", trace), ("judge", j)):
            (folder / (name + ".json")).write_text(json.dumps(item))
        replay_physics(
            folder,
            t,
            environment=environment,
            inspect=lambda reason, f: frames.append((reason, f)),
        )
    initial = measure(frames[0][1], 1)
    assert initial.describe() == p["initial"]
    for q in p["requests"]:
        if extra and mode != "single":
            side = None if mode == "twin" else frames[2][1]
            sheet = Paired(**vars(initial), side=side)
            png, req = payload(
                sheet, frames[1][1], p["instruction"], version["profile"]
            )
        else:
            sheet, mapping = layout(initial, q["variant"])
            png = sheet.detail(frames[1][1])
            req = packet(
                p["instruction"], png, mapping, version["profile"], q["variant"]
            )
        assert sha256(png).hexdigest() == q["image_sha256"]
        assert (
            sha256(
                json.dumps(req, ensure_ascii=False, separators=(",", ":")).encode()
            ).hexdigest()
            == q["request_sha256"]
        )
    for i, rec in enumerate(p["actions"]):

        def find(kind):
            at = rec["step"]
            return next(
                f
                for reason, f in frames
                if reason == kind
                and (f.step == at if kind == "recheck" else f.step > at)
            )

        before = measure(find("recheck"), 2 * i + 2)
        assert before.describe() == rec["before"]
        if rec["dispatched"] is not None:
            assert rec["refs"] == [
                rebind(initial.patches[rec[k]], before, receiving=k == "receiver")
                for k in ("source", "receiver")
            ]
            if version.get("palm_offset"):
                pick, tray = rec["refs"]
                route = plan(
                    before, dict(source_ref=pick, target_ref=tray, relation="inside")
                )
                allocated = allocate(route, i, len(p["choice"]) - 1)
                if extra and mode == "sweep":
                    alt, off, used = approach(before, allocated)
                    assert used == rec["alternate"] and alt.source.yaw == rec["yaw_rad"]
                else:
                    off = clearance(before, allocated)
                assert off.tolist() == rec["offset_m"]
        if rec["after"]:
            after = measure(find("after"), 2 * i + 3)
            assert after.describe() == rec["after"]
            pick, tray = rec["refs"]

            def check(view):
                return deposition_evidence(
                    before,
                    view,
                    before.patches[pick],
                    before.patches[tray],
                    find("empty_wrist"),
                    find("released_wrist"),
                )

            base = check(after)
            if version.get("wrist_if_hidden") and needs_wrist(base):
                assert base == rec["overhead"]
                alternate = find("source_wrist")
                assert alternate.step == after.frame.step
                base = check(replace(after, frame=alternate))
            assert base == rec["evidence"]


def pack(raw, report, study, source):
    path = report / ARCHIVE
    with lzma.open(path, "xt", encoding="utf8", preset=5) as output:
        for name in study["batches"]:
            if not re.fullmatch("[a-z0-9-]+", name):
                raise ValueError("Batch name")
            m, rs = raw_group(raw, name)
            assert study.get("restarts", {}).get(name, []) == restarts(raw / name)
            for rel, key in m["version"]["sources"].items():
                stage = (
                    "rua_viewpoint" if m["version"].get("viewpoint") else "rua_compact"
                )
                f = (
                    raw / (name + "-src") / Path(rel).name
                    if rel.startswith(f"scripts/{stage}/")
                    and (raw / (name + "-src")).is_dir()
                    else ROOT / rel
                )
                assert fingerprint(f) == key
            row = [name, m, goals(source, m["tasks"]), rs]
            text = json.dumps(
                row, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            )
            if any(s in text for s in ("/home/", "/dev/shm/")):
                raise ValueError("Local paths are not part of the evidence")
            output.write(text + "\n")
    path.with_suffix(".xz.sha256").write_text(f"{fingerprint(path)}  {ARCHIVE}\n")


def review(report, study, simulate=(), source=None, current=True, *, collect=None):
    path = report / ARCHIVE
    assert fingerprint(path) == path.with_suffix(".xz.sha256").read_text().split()[0]
    items = {}
    manifests = {}
    paired = {}
    if set(simulate) - set(study["batches"]):
        raise ValueError("Unrecognized batch")
    with lzma.open(path, "rt", encoding="utf8") as f:
        for n in study["batches"]:
            line = f.readline(128 << 20)
            assert line.endswith("\n")
            name, m, g, rs = json.loads(line)
            assert name == n and name not in items
            manifests[name] = m
            if collect is not None:
                collect(name, m, rs)
            check_restart(rs, study.get("restarts", {}).get(name, []))
            v = m["version"]
            if v.get("viewpoint"):
                from rua_revision import checkpoint

                assert v["profile"] == checkpoint.profile(v["release"])
                server = checkpoint.spec(v["release"])
            else:
                server = spec(v["profile"])
            assert v["server"] == server and v["horizon"] == {
                "libero_90": 300,
                "libero_10": 520,
                "libero_object": 300,
            }
            if name in study["current"] and current:
                for rel, key in v["sources"].items():
                    assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                    if fingerprint(ROOT / rel) != key:
                        raise ValueError("Source drift: " + rel)
            if source:
                assert g == goals(source, m["tasks"])
            if name in study["registered"]:
                ref = study["registered"][name]
                if isinstance(ref, list):
                    file, block = ref
                    assert re.fullmatch(
                        r"lock-(objects|pairs)-(4b|27b|fast)\.json", file
                    )
                    lock = read(report / file)["batches"][block]
                    assert m["split"] == block
                else:
                    lock = read(report / ref)
                assert lock["groups"][v.get("release", v["profile"]) + "-" + v["mode"]][
                    "digest"
                ] == digest(m)
            rows = []
            for i, (t, row) in enumerate(zip(m["tasks"], rs, strict=True)):
                try:
                    result = score(t, row, v, g[t["bddl_sha256"]])
                    rows.append(result)
                    if name in simulate:
                        replay(t, row, v)
                    if name in study["current"]:
                        p, tr, _ = row
                        key = (t["suite"], t["index"], t["state"])
                        base = [t, tr["frames"][:2], p["initial"]]
                        assert paired.setdefault(key, base) == base
                        condition = "original"
                        if v.get("viewpoint"):
                            condition = "angles" if v["mode"] == "sweep" else v["mode"]
                            if condition == "angles":
                                assert (
                                    paired.setdefault((key, "lens"), tr["frames"][2])
                                    == tr["frames"][2]
                                )
                        png = [q["image_sha256"] for q in p["requests"][:1]]
                        assert paired.setdefault((key, condition), png) == png
                        if v.get("viewpoint"):
                            packets = [q["request_sha256"] for q in p["requests"]]
                            assert (
                                paired.setdefault(
                                    (key, condition, v["profile"]), packets
                                )
                                == packets
                            )
                except Exception as error:
                    raise RuntimeError(f"Evidence error {name}/{i:03}") from error
            groups = {
                key: aggregate([r for r in rows if r["suite"] == key])
                for key in sorted({r["suite"] for r in rows})
            }
            items[name] = dict(suites=groups, rows=rows)
            print(
                name,
                [
                    (
                        k,
                        a["complete"],
                        a["n"],
                        a["wrong_motion"],
                        a["false_confirmation"],
                    )
                    for k, a in groups.items()
                ],
                flush=True,
            )
        assert not f.read(1)
    for a, b in study["frozen"]:
        assert manifests[a]["version"] == manifests[b]["version"]
    for panel in study["comparisons"]:
        first = manifests[panel[0]]
        for name in panel[1:]:
            other = manifests[name]
            assert first["tasks"] == other["tasks"]
            for key in (
                "sources",
                "libero",
                "versions",
                "horizon",
                "settle",
                "size",
                "during_inference_hz",
            ):
                assert first["version"][key] == other["version"][key]
    return dict(study_sha256=digest(study), batches=items)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--records-only", action="store_true")
    ap.add_argument("--simulate", nargs="+", default=[])
    args = ap.parse_args()
    study = read(args.report / "study.json")
    if args.pack_root:
        if not args.libero_source:
            ap.error("--pack-root needs --libero-source")
        pack(args.pack_root, args.report, study, args.libero_source)
    actual = review(
        args.report, study, args.simulate, args.libero_source, not args.records_only
    )
    target = args.report / "summary.json"
    if args.pack_root:
        with target.open("x", encoding="utf8") as f:
            json.dump(actual, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    assert actual == read(target)
    print("Verified compact programs, measurements and independent outcomes.")


if __name__ == "__main__":
    main()
