"""Audit a single correction and include every unchanged and rejected episode."""

import argparse
from collections import deque
from datetime import datetime
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from rua_pairs import matched
from rua_runs import store
import verify_rua_affordance as action
import verify_rua_inspector as eyes
import verify_rua_unified as base
from verify_rua_transfer import ROOT, digest, read, fingerprint

REPORT = eyes.REPORT / "revisit"

if not __debug__:
    raise RuntimeError("Assertions required")


def flags(rows, review, responses):
    categories = {}
    for c, response in zip(review["cases"], responses, strict=True):
        categories.setdefault(c["i"], {})[c["style"]] = response
    changed = {}
    for i, row in enumerate(rows):
        if not row["confirmed"]:
            continue
        pair = [categories[i][k] for k in ("still", "views")]
        stated = sorted(u["decision"] for u in pair)
        if stated in (["N", "N"], ["N", "X"]):
            changed[i] = pair
    return changed


def waits(answer):
    if not answer:
        return 0
    return (answer["end"] - answer["sent"] + 49_999_999) // 50_000_000


def score(t, previous, pair, data, allowed):
    p, tr, j = data
    last = len(previous[1]["controls"])
    cs, events, states = tr["controls"], tr["frames"], j["native_trace"]
    n = len(cs)
    assert last <= n <= base.HORIZON and len(states) == n + 1 and j["identity"] == t
    assert (
        cs[:last] == previous[1]["controls"]
        and states[: last + 1] == previous[2]["native_trace"]
    )
    for k, c in enumerate(cs[last:], last):
        assert (
            c["step"] == k + 1
            and base.finite(c["action"], 7)
            and base.finite(c["proprio"], 8)
        )
        assert max(map(abs, c["action"])) <= 1
        q = states[k + 1]
        assert q["step"] == k + 1 and type(q["native"]) is bool
        assert q["poses"].keys() == states[0]["poses"].keys() and all(
            base.finite(x, 3) for x in q["poses"].values()
        )
    assert p["delay"] == sum(waits(r["answer"]) for r in pair)
    h = min(last + p["delay"], base.HORIZON)
    assert len(cs) >= h and all(
        c["phase"] == "review" and c["action"] == base.HOLD for c in cs[last:h]
    )
    assert p["begin"] <= p["end"]
    a, check = p["action"], p["confirmation"]
    valid = False
    if a is None:
        assert n == h and check is None and not events
        if h < last + p["delay"]:
            assert p["status"] == "BudgetStop"
        else:
            assert cs[h - 1]["proprio"][7] < 0.066 and p["status"] == "closed_gripper"
    else:
        assert p["begin"] <= a["begin"] <= a["end"] <= p["end"]
        assert a["instruction"] == t["language"] and cs[h - 1]["proprio"][7] >= 0.066
        assert events[0]["reason"] == "initial" and events[0]["step"] == h
        assert all(h <= e["step"] <= n for e in events)
        action.check_buttons(a)
        if a["requests"]:
            q = a["requests"][0]
            base.check_request(q, a["submitted"], a["answer"], 18)
            assert q["step"] == h
            end = h + len(a["holds"])
            base.check_holds(
                cs[h:end], "infer", a["submitted"], a["holds"], a["answer"]
            )
        if a["status"] == "verified":
            action.check_claim(a["program"], a["segments"])
            assert check and check["step"] == a["segments"][-1]["observation"]
            assert (
                events[-1]["reason"] == "after" and events[-1]["step"] == check["step"]
            )
            reply = check["request"]
            base.check_request(reply, a["end"], p["end"], 4)
            assert reply["text"] in ("Y", "N", "X")
            wanted = check["step"] + waits(reply)
            assert n == min(wanted, base.HORIZON)
            assert all(
                c["phase"] == "confirm" and c["action"] == base.HOLD
                for c in cs[check["step"] :]
            )
            if n < wanted:
                assert p["status"] == "BudgetStop"
            else:
                valid = reply["text"] == "Y"
                assert p["status"] == ("verified" if valid else "unconfirmed")
        else:
            assert check is None and p["status"] == a["status"]
            assert p["status"] in ("abstained", "BudgetStop", "Refusal", "MotionStop")
    others = {}
    for k, pose in states[10]["poses"].items():
        name = k.removesuffix("_pos")
        if any(x == name or x.startswith(name + "_") for x in allowed):
            continue
        drift = max(math.dist(y["poses"][k], pose) for y in states[10:])
        if drift > 0.015:
            others[k] = drift
    native = states[-1]["native"]
    stable = all(v["native"] for v in states[-10:])
    return dict(
        suite=t["suite"],
        index=t["index"],
        state=t["state"],
        language=t["language"],
        previous_steps=last,
        steps=n,
        review_wait=p["delay"],
        added=n - last,
        proposal=(a or {}).get("program"),
        status=p["status"],
        reason=(a or {}).get("reason"),
        motion=bool((a or {}).get("dispatched")),
        final=check["request"]["text"] if check else None,
        native=native,
        stable=stable,
        confirmed=valid,
        complete=stable and valid and not others,
        false_confirmation=valid and not native,
        others=others,
        wrong_motion=bool(others),
    )


def replay(t, previous, pair, data, profile):
    from rua_unified import evaluate as grid
    from rua_revisit.correction import correct
    import perform
    import decide

    p, tr, j = data
    grid.cv2.setNumThreads(1)
    a = p["action"] or {}
    replies = deque(a.get("requests", []))
    if p["confirmation"]:
        replies.append(p["confirmation"]["request"])
    until = len(previous[1]["controls"]) + p["delay"] + len(a.get("holds", []))

    def response(body, name):
        q = replies.popleft()
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        assert name == profile and sha256(raw).hexdigest() == q["request_sha256"]
        return dict(
            text=q.get("buttons", q["text"]),
            **{
                k: q[k]
                for k in (
                    "sent",
                    "first",
                    "end",
                    "input_tokens",
                    "output_tokens",
                    "request_sha256",
                )
            },
        )

    class Pool:
        def __init__(self, max_workers):
            assert max_workers == 1

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def submit(self, fn, *args):
            self.value = fn(*args)
            return self

        def done(self):
            return len(arm.trace) >= until

        def result(self):
            assert len(arm.trace) == until
            return self.value

    class Response:
        done = ()

    with (
        TemporaryDirectory() as d,
        grid.trial(Path(d), t) as arm,
        patch.object(perform, "ThreadPoolExecutor", Pool),
        patch.object(perform, "wait", lambda *args, **kwargs: Response()),
        patch.object(
            decide,
            "HTTPConnection",
            side_effect=AssertionError("No network during replay"),
        ),
    ):
        for c in previous[1]["controls"][grid.SETTLE :]:
            arm.advance(c["action"], c["phase"])
        got = correct(
            t["language"],
            pair,
            profile,
            arm.state,
            arm.photo,
            arm.advance,
            infer=response,
        )
        assert (
            not replies and arm.trace == tr["controls"] and arm.photos == tr["frames"]
        )
        assert arm.privileged == j["native_trace"]
        assert base.canonical(
            json.loads(json.dumps(got, allow_nan=False))
        ) == base.canonical(p)


def outcomes(before, changes):
    after = [changes.get(i, r) for i, r in enumerate(before)]
    result = {}
    for k in ("native", "complete", "false_confirmation", "wrong_motion"):
        table = matched(
            *({i: r[k] for i, r in enumerate(data)} for data in (before, after))
        )
        result[k] = {f: table[f] for f in ("n", "left", "right", "counts", "ids")}
    return dict(
        outcomes=result,
        disputed=len(changes),
        corrective_motion=sum(r["motion"] for r in changes.values()),
        branches={str(i): v for i, v in changes.items()},
    )


def verify(d, study, source, inspection, simulate=(), libero_source=None):
    assert study["schema"] == "rua-revisit-1"
    reg = read(d / "protocol.json")
    assert (
        datetime.fromisoformat(reg["when"]).tzinfo
        and digest(reg) == study["registered"]
    )
    names = study["batches"]
    assert names and len(set(names)) == len(names) and set(simulate) <= set(names)
    assert set(study["restarts"]) <= set(names)
    archive = d / base.ARCHIVE
    assert archive.with_suffix(".xz.sha256").read_text().split() == [
        fingerprint(archive),
        archive.name,
    ]
    iv = read(inspection / "study.json")
    assert eyes.verify(inspection, iv, source) == read(inspection / "summary.json")
    assert set(names) <= set(iv["batches"])
    response = {}
    with lzma.open(inspection / eyes.ARCHIVE, "rt", encoding="utf8") as f:
        for name in iv["batches"]:
            k, m, rs = json.loads(f.readline())
            assert k == name
            if k in names:
                response[k] = (m, rs)
        assert not f.read(1)
    by_group = {}
    with lzma.open(archive, "rt", encoding="utf8") as f:
        for name in names:
            k, m, allowed, records = json.loads(f.readline())
            assert k == name
            v = m["version"]
            review, answers = response[k]
            assert reg["groups"][k] == v and v["review"] == review["version"]
            assert v["horizon"] == base.HORIZON and v["checks"] == ["still", "views"]
            assert v["threshold"] == "At least one N and neither Y"
            assert (
                m["responses"] == digest([review, answers])
                and m["actor"] == review["actor"]
            )
            for path in (
                "rua_revisit/experiment",
                "rua_revisit/correction",
                "rua_palette/controls",
            ):
                assert "scripts/" + path + ".py" in v["sources"]
            for rel, h in v["sources"].items():
                assert (
                    not Path(rel).is_absolute()
                    and ".." not in Path(rel).parts
                    and fingerprint(ROOT / rel) == h
                )
            assert set(allowed) == {t["bddl_sha256"] for t in m["tasks"]}
            if libero_source:
                assert allowed == base.subjects(libero_source, m["tasks"])
            base.check_restart(records, study["restarts"].get(k, []))
            by_group.setdefault(v["review"]["policy"], []).append(
                (k, m, allowed, records)
            )
        assert not f.read(1)
    result = {}
    for group, actor, episodes, rows in eyes.get_actor(source, by_group):
        for key, m, allowed, records in by_group[group]:
            assert digest(actor) == m["actor"]
            assert all(
                m["version"]["sources"][p] == h
                for p, h in actor["version"]["sources"].items()
            )
            changes = {}
            choices = flags(rows, *response[key])
            assert m["indices"] == list(choices)
            assert m["tasks"] == [actor["tasks"][i] for i in choices]
            for t, (i, pair), data in zip(
                m["tasks"], choices.items(), records, strict=True
            ):
                try:
                    changes[i] = score(
                        t, episodes[i], pair, data, allowed[t["bddl_sha256"]]
                    )
                    if key in simulate:
                        replay(
                            t,
                            episodes[i],
                            pair,
                            data,
                            m["version"]["review"]["profile"],
                        )
                except Exception as exc:
                    raise RuntimeError(
                        f"Invalid correction in {key} for original case {i:03}"
                    ) from exc
            result[key] = outcomes(rows, changes)
    assert set(result) == set(names)
    return dict(study=digest(study), batches=result)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--source", type=Path, default=base.REPORT)
    ap.add_argument("--inspection", type=Path, default=eyes.REPORT)
    ap.add_argument("--report", type=Path, default=REPORT)
    ap.add_argument("--pack-root", type=Path)
    ap.add_argument("--libero-source", type=Path)
    ap.add_argument("--simulate", nargs="*")
    a = ap.parse_args()
    study = read(a.report / "study.json")
    if a.pack_root:
        if not a.libero_source:
            ap.error("Specify --libero-source to derive goal subjects")
        base.pack(a.report, study, a.pack_root, a.libero_source)
    selected = () if a.simulate is None else a.simulate or study["batches"]
    out = verify(a.report, study, a.source, a.inspection, selected, a.libero_source)
    if a.pack_root:
        store(a.report / "summary.json", out)
    assert out == read(a.report / "summary.json")
    for name, b in out["batches"].items():
        print(
            name,
            b["disputed"],
            b["corrective_motion"],
            {k: (t["left"], t["right"]) for k, t in b["outcomes"].items()},
        )


if __name__ == "__main__":
    main()
