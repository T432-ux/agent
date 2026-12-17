"""Recompute complete tasks independently. Optionally regenerate the physical and sensor histories."""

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
from types import SimpleNamespace

from rua_runs import restarts
from rua_revision import checkpoint
from verify_rua_compact import raw_group
from verify_rua_stream import ROOT, check_restart, ms, stats
from verify_rua_transfer import digest, fingerprint, read, replay_physics

REPORT = ROOT / "docs/agent-rua/affordance"
ARCHIVE = "episodes.jsonl.xz"
DEV = (6, 7, 8, 10, 11, 19, 20, 22, 23, 27, 29, 39, 43, 70)
SEEN = set(DEV) | {35, 38, 46, 47, 51, 52, 60, 65, 77}
LONG = (2, 3, 4, 5, 6, 8, 9)

if not __debug__:
    raise RuntimeError("Use normal Python without -O")


def order(split):
    if split in ("dev", "transfer"):
        ids = DEV if split == "dev" else sorted(set(range(90)) - SEEN)
        return [("libero_90", i, 0) for i in ids]
    match = re.fullmatch(r"(mixed|goals)-([0-4][05])", split)
    assert match
    start = int(match[2])
    tag, ids = (
        ("libero_goal", list(range(10))) if match[1] == "goals" else ("libero_10", LONG)
    )
    return [(tag, i, j) for j in range(start, start + 5) for i in ids]


def subjects(source, tasks):
    """The goal subjects may be moved. This mapping is never read by the policy."""
    mapping = {
        fingerprint(p): p
        for p in (source / "libero/libero/bddl_files").glob("*/*.bddl")
    }
    result = {}
    for task in tasks:
        key = task["bddl_sha256"]
        text = mapping[key].read_text(encoding="utf8").split("(:goal", 1)[1]
        atoms = re.findall(r"\(\s*[\w-]+\s+([\w-]+)(?:\s+[\w-]+)*\s*\)", text)
        if not atoms:
            raise ValueError("No terminal predicate found")
        result[key] = sorted(set(atoms))
    return result


def check_claim(program, segments):
    assert program and [step["command"] for step in segments] == program
    for s in segments:
        assert s["evidence"]["confirmed"] is True and s["marks"]
        assert len(s["refs"]) == len(set(s["refs"])) == len(s["command"]) - 1
        assert s["step"] < s["observation"] == s["after"]["step"]
        phases = [m["phase"] for m in s["marks"]]
        e = s["evidence"]
        op = s["command"][0]
        if op in "GILR":
            assert phases[0] == "approach" and phases[-1] == "clear"
            assert [p for p in phases if p not in ("raise", "leave")] == [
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
            assert e["old_count"] < 25 and e["new_count"] >= 24
            assert e["step"] == s["observation"] and s["feedback"]["lifted_m"] > 0.001
            if e["level"] is not None:
                assert e["level"]["points"] >= 45 and e["level"]["tilt"] < 0.12
            if "withdrawal" in s:
                assert (
                    phases[3:5] == ["raise", "leave"]
                    and 0 < math.hypot(*s["withdrawal"]) <= 0.089
                )
        elif op in "OC":
            assert ("slide" if op == "O" else "push") in phases
            assert (
                0.114 <= e["slide"] <= 0.204
                if op == "O"
                else -0.216 <= e["slide"] <= -0.070
            )
        elif op in "TF":
            assert "turn" in phases and e["turn"] * (
                1 if op == "T" else -1
            ) > math.radians(36)
        else:
            assert op == "P" and "push" in phases and e["error"] < 0.05


def score(t, data, allowed):
    p, tr, j = data
    controls = tr["controls"]
    states = j["native_trace"]
    assert t == j["identity"] and p["instruction"] == t["language"]
    n = len(controls)
    assert 10 <= n <= 420 and len(states) == n + 1 and allowed
    for k, row in enumerate(states):
        assert row["step"] == k and type(row["native"]) is bool
        assert row["poses"].keys() == states[0]["poses"].keys()
        assert all(
            len(pos) == 3 and all(math.isfinite(x) for x in pos)
            for pos in row["poses"].values()
        )
    h = 10 + len(p["holds"])
    assert h <= n and p["begin"] <= p["end"]
    for k, c in enumerate(controls):
        assert c["step"] == k + 1 and len(c["action"]) == 7 and len(c["proprio"]) == 8
        assert all(math.isfinite(x) for x in c["proprio"]) and all(
            -1 <= x <= 1 for x in c["action"]
        )
        if k < h:
            assert c["phase"] == ("settle" if k < 10 else "infer") and c["action"] == [
                0
            ] * 6 + [-1]
        else:
            assert c["phase"] not in ("settle", "infer")
    frames = tr["frames"]
    assert frames[0]["step"] == 10 and frames[0]["reason"] == "initial"
    assert all(
        f["name"] == f"frame-{i:02d}.npz"
        and re.fullmatch("[0-9a-f]{64}", f["fingerprint"])
        and 10 <= f["step"] <= n
        for i, f in enumerate(frames)
    )
    assert [f["step"] for f in frames] == sorted(f["step"] for f in frames)
    assert p["status"] in (
        "abstained",
        "Refusal",
        "MotionStop",
        "verified",
        "BudgetStop",
    )
    assert not (p["status"] == "BudgetStop" and n != 420)
    program = p.get("program", [])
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
        assert (
            q["step"] == p["initial"]["step"] == 10
            and 0 < q["output_tokens"] <= 18
            and q["input_tokens"] > 0
        )
        assert all(
            re.fullmatch(r"[0-9a-f]{64}", q[k])
            for k in ("request_sha256", "image_sha256")
        )
        prev = p["submitted"]
        for i, (a, b) in enumerate(p["holds"]):
            assert (
                prev <= a <= b <= p["answer"]
                and a >= p["submitted"] + (i + 1) * 50_000_000
            )
            prev = b
        if program:
            assert ".".join(program) == q["text"] and 1 <= len(program) <= 3
            for cmd in program:
                assert re.fullmatch(r"(?:[GILRP][A-T]{2}|[OCTF][A-T])", cmd)
                assert (
                    set(cmd[1:]) <= p["initial"]["items"].keys()
                    and len(set(cmd[1:])) == len(cmd) - 1
                )
            assert frames[1]["reason"] == "preflight" and frames[1]["step"] == h
            assert all(f["reason"] == "outcome" for f in frames[2:])
        else:
            assert p["status"] in ("Refusal", "abstained") and len(frames) == 1
            if p["status"] == "abstained":
                assert q["text"] == "X"
    else:
        assert p["status"] in ("Refusal", "BudgetStop") and not program
    assert (p["dispatched"] is not None) == (n > h)
    if n > h:
        assert program and p["answer"] <= p["dispatched"] <= p["end"]
    parts = p["segments"]
    assert [s["command"] for s in parts] == program[: len(parts)]
    prev = h
    for i, s in enumerate(parts):
        assert s["step"] == prev
        if "observation" in s:
            assert frames[2 + i]["step"] == s["observation"] > prev
            prev = s["observation"]
        if i < len(parts) - 1:
            assert s["evidence"]["confirmed"] is True
        if "verified_at" in s:
            assert p["dispatched"] <= s["verified_at"] <= p["end"]
    verified = p["status"] == "verified"
    if verified:
        assert prev == n and len(frames) == len(parts) + 2 and p["reason"] is None
        check_claim(program, parts)
    roots = states[10]["poses"]
    others = {}
    for key, initial in roots.items():
        name = key.removesuffix("_pos")
        if any(x == name or x.startswith(name + "_") for x in allowed):
            continue
        d = max(math.dist(o["poses"][key], initial) for o in states[10:])
        if d > 0.015:
            others[key] = round(d, 6)
    final = states[-1]["native"]
    stable = all(o["native"] for o in states[-10:])
    complete = verified and stable and not others
    return dict(
        suite=t["suite"],
        index=t["index"],
        state=t["state"],
        language=t["language"],
        native=final,
        ever=any(o["native"] for o in states),
        stable=stable,
        complete=complete,
        by_280=complete and n <= 280,
        native_by_280=states[min(280, n)]["native"],
        status=p["status"],
        reason=p["reason"],
        confirmed=verified,
        wrong_motion=bool(others),
        others=others,
        false_confirmation=verified and not final,
        steps=n,
        program=program,
        requests=len(p["requests"]),
        output_tokens=sum(q["output_tokens"] for q in p["requests"]),
        first_action_ms=ms(p["dispatched"] - p["begin"]) if n > h else None,
        elapsed_ms=ms(p["end"] - p["begin"]),
    )


def aggregate(rows):
    result = dict(n=len(rows))
    for k in (
        "native",
        "ever",
        "stable",
        "complete",
        "by_280",
        "native_by_280",
        "confirmed",
        "false_confirmation",
        "wrong_motion",
        "requests",
        "output_tokens",
    ):
        result[k] = sum(r[k] for r in rows)
    for k in ("first_action_ms", "steps", "elapsed_ms"):
        result[k] = stats(r[k] for r in rows)
    result["reasons"] = dict(
        Counter(r["reason"] or r["status"] for r in rows if not r["complete"])
    )
    return result


def check_buttons(p):
    """Decode actual clicks against public geometry, without using the task label."""
    from rua_palette.controls import affordances, interpret

    if p["requests"]:
        (q,) = p["requests"]
        geometry = p["initial"]
        items = {k: SimpleNamespace(**v) for k, v in geometry["items"].items()}
        menu = affordances(items, geometry["table"])
        assert q["text"] == interpret(q["buttons"], menu)


def replay(t, data, v):
    """Use saved controls to regenerate frames, then independently rerun the policy on them."""
    import numpy as np
    from catalog import observe
    from commands import parse

    if v["mode"] == "actions":
        from rua_palette.controls import packet
    else:
        from commands import packet
    from laboratory import trial, HORIZON
    from perform import execute
    from servo import MotionStop, Refusal
    from simulator import BudgetStop

    p, tr, j = data
    frames = deque()
    with TemporaryDirectory() as tmp:
        folder = Path(tmp)
        for name, val in (("trace", tr), ("judge", j)):
            (folder / (name + ".json")).write_text(json.dumps(val))
        replay_physics(
            folder, t, environment=trial, inspect=lambda why, f: frames.append((why, f))
        )
    seq = tr["controls"]
    pos = 10
    times = deque(
        step["verified_at"] for step in p["segments"] if "verified_at" in step
    )
    result = dict(segments=[])

    def state():
        return np.asarray(seq[pos - 1]["proprio"])

    def photo(reason):
        name, f = frames.popleft()
        assert f.step == pos and name == reason
        return f

    def advance(u, phase):
        nonlocal pos
        if pos >= HORIZON:
            raise BudgetStop("Exceeded the common step budget")
        expected = seq[pos]
        assert expected["phase"] == phase
        np.testing.assert_allclose(u, expected["action"], rtol=0, atol=1e-8)
        pos += 1
        return state()

    status, reason = "abstained", None
    try:
        first = photo("initial")
        scene = observe(first, state())
        result["initial"] = scene.dump()
        body, meta = packet(first, scene, t["language"], v["profile"], v["mode"])
        (q,) = p["requests"]
        assert {k: q[k] for k in meta} == meta
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert q["request_sha256"] == sha256(raw).hexdigest()
        pos += len(p["holds"])
        result["program"] = list(parse(q["text"], scene.items))
        if result["program"]:
            execute(
                result["program"], scene, state, photo, advance, result, times.popleft
            )
            status = "verified"
    except (Refusal, MotionStop, BudgetStop) as exc:
        status, reason = type(exc).__name__, str(exc)
    criteria = ("segments", "program", "initial", "preflight")
    assert json.loads(json.dumps(result, allow_nan=False)) == {
        k: p[k] for k in criteria if k in p
    }
    assert not times and not frames and pos == len(seq)
    assert (p["status"], p["reason"]) == (status, reason)


def pack(report, study, raw, source):
    file = report / ARCHIVE
    with lzma.open(file, "xt", encoding="utf8", preset=4) as stream:
        for name in study["batches"]:
            assert re.fullmatch("[a-z0-9-]+", name)
            root = raw / study["folders"].get(name, ".")
            m, records = raw_group(root, name)
            assert restarts(root / name) == study["restarts"].get(name, [])
            for rel, h in m["version"]["sources"].items():
                assert not Path(rel).is_absolute() and ".." not in Path(rel).parts
                path = ROOT / rel
                if (
                    rel.startswith("scripts/rua_affordance/")
                    and (raw / (name + "-src")).is_dir()
                ):
                    path = raw / (name + "-src") / path.name
                assert fingerprint(path) == h
            data = json.dumps(
                [name, m, subjects(source, m["tasks"]), records],
                ensure_ascii=False,
                separators=(",", ":"),
                allow_nan=False,
            )
            assert "/home/" not in data
            stream.write(data + "\n")
    file.with_suffix(".xz.sha256").write_text(f"{fingerprint(file)}  {file.name}\n")


def review(report, study, source=None, simulate=()):
    assert study["schema"] in ("rua-affordance-1", "rua-palette-1")
    menu = study["schema"] == "rua-palette-1"
    assert set(simulate) <= set(study["current"]) <= set(study["batches"])
    assert len(study["batches"]) == len(set(study["batches"]))
    assert set(study["restarts"]) <= set(study["batches"])
    if simulate:
        sys.path.insert(0, str(ROOT / "scripts/rua_affordance"))
        if menu:
            from rua_palette.evaluate import manifest
        else:
            from suite import manifest
        import cv2

        cv2.setNumThreads(1)
    file = report / ARCHIVE
    assert (
        file.with_suffix(".xz.sha256").read_text()
        == f"{fingerprint(file)}  {file.name}\n"
    )
    batches, states, versions, panels, tries = {}, {}, {}, {}, set()
    with lzma.open(file, "rt", encoding="utf8") as stream:
        for name in study["batches"]:
            tag, m, allowed, records = json.loads(stream.readline())
            assert tag == name and re.fullmatch("[a-z0-9-]+", name)
            check_restart(records, study["restarts"].get(name, []))
            v = m["version"]
            release, mode, split = v["release"], v["mode"], m["split"]
            assert release in checkpoint.PROFILES
            assert mode in (("actions",) if menu else ("image", "metric"))
            assert (
                v["size"],
                v["horizon"],
                v["settle"],
                v["rate"],
                v["max_tokens"],
            ) == (1344, 420, 10, 20, 18)
            assert v["profile"] == checkpoint.profile(release) and v[
                "server"
            ] == checkpoint.spec(release)
            assert [(t["suite"], t["index"], t["state"]) for t in m["tasks"]] == order(
                split
            )
            assert set(allowed) == {t["bddl_sha256"] for t in m["tasks"]}
            if source:
                assert allowed == subjects(source, m["tasks"])
            active = name in study["current"]
            if active:
                for rel, h in v["sources"].items():
                    assert (
                        not Path(rel).is_absolute()
                        and ".." not in Path(rel).parts
                        and fingerprint(ROOT / rel) == h
                    )
                fields = [v[k] for k in ("sources", "versions", "libero")]
                assert fields == versions.setdefault("core", fields)
                assert v == versions.setdefault((release, mode), v)
                key = release, mode, split
                assert key not in tries
                if split != "dev":
                    assert (release, mode, "dev") in tries
                    lock, h = study["registered"][name]
                    assert re.fullmatch("protocol-[a-z0-9-]+[.]json", lock)
                    reg = read(report / lock)
                    assert h == digest(reg) and reg["groups"]["-".join(key)] == digest(
                        m
                    )
                tries.add(key)
                if name in simulate:
                    assert m == manifest(*key)
            rows = []
            for i, (t, data) in enumerate(zip(m["tasks"], records, strict=True)):
                try:
                    if menu:
                        check_buttons(data[0])
                    r = score(t, data, allowed[t["bddl_sha256"]])
                    rows.append(r)
                    if active:
                        p, tr, _ = data
                        obs = (
                            t,
                            tr["frames"][0],
                            p.get("initial"),
                            [req["image_sha256"] for req in p["requests"]],
                        )
                        assert states.setdefault((split, i), obs) == obs
                        q = [req["request_sha256"] for req in p["requests"]]
                        assert states.setdefault((split, i, v["profile"], mode), q) == q
                        panels.setdefault(
                            (release, mode, split.partition("-")[0]), []
                        ).append(r)
                    if name in simulate:
                        replay(t, data, v)
                except Exception as e:
                    raise RuntimeError(f"Mismatch in {name}/{i:03d}") from e
            batches[name] = dict(summary=aggregate(rows), rows=rows)
            print(
                name,
                [
                    (k, batches[name]["summary"][k])
                    for k in ("n", "native", "complete", "false_confirmation")
                ],
                flush=True,
            )
        assert not stream.read(1)
    groups = {}
    for key, rows in panels.items():
        group = key[2]
        if group in ("goals", "mixed"):
            n = 10 if group == "goals" else 7
            assert len(rows) in (n * 5, n * 50)
            assert len({(r["index"], r["state"]) for r in rows}) == len(rows)
        by_task = {}
        for k in sorted({r["index"] for r in rows}):
            selected = [r for r in rows if r["index"] == k]
            by_task[k] = dict(language=selected[0]["language"], **aggregate(selected))
        groups["-".join(key)] = dict(
            total=aggregate(rows),
            first=aggregate([r for r in rows if r["state"] < 5]),
            by_task={str(k): v for k, v in by_task.items()},
        )
    return dict(study=digest(study), batches=batches, groups=groups)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--simulate", nargs="*", metavar="BATCH")
    args = ap.parse_args()
    study = read(args.report / "study.json")
    if args.pack_root:
        if not args.libero_source:
            ap.error("Supply --libero-source for computing the goal subjects")
        pack(args.report, study, args.pack_root, args.libero_source)
    result = review(
        args.report,
        study,
        args.libero_source,
        study["current"] if args.simulate == [] else args.simulate or (),
    )
    path = args.report / "summary.json"
    if args.pack_root:
        with path.open("x") as out:
            json.dump(result, out, indent=2, allow_nan=False, ensure_ascii=False)
            out.write("\n")
    assert result == read(path)
    print("Verified measured programs, contacts, and native results.")


if __name__ == "__main__":
    main()
