"""Re-score wrist images from three actual phases of a single grasp.

The verifier alone pairs the scores with native episode outcomes and the
previously collected delayed-clamp controls. Nothing is dispatched.
"""

import argparse
import json
import lzma
from hashlib import sha256
from pathlib import Path

from rua_dojo.protocol import read, ROOT
from rua_runs import store
from verify_rua_dojo import ARCHIVE, REPORT, check_resume, check_result
from verify_rua_parallax import events
import verify_rua_regrasp as interventions

SOURCE = "8c0e32f8d9f1aadf597d92bdf24fa85b1fc61e8a5b87f8e8650c50675e077564"
PRIMARY = ("base27-one-c18", "feedback27-one-c18-v2-joined")
PRIOR = ("grip-dev-delay-watch", "grip-dev-normal-watch")


def batches():
    for d, archive, groups in (
        (REPORT, ARCHIVE, PRIMARY),
        (REPORT / "regrasp", "trials.jsonl.xz", PRIOR),
    ):
        study = read(d / "study.json")
        names = study.get("batches", study.get("groups"))
        assert set(groups) <= set(study.get("current", names))
        file = d / archive
        assert sha256(file.read_bytes()).hexdigest() == study["sha256"]
        with lzma.open(file, "rt", encoding="utf8") as stream:
            for name in names:
                line = stream.readline(256 << 20)
                if name in groups:
                    batch = json.loads(line)
                    label, lock, official, episodes, *history = batch
                    assert name == label
                    if name in PRIOR:
                        interventions.grade(batch)
                    elif history:
                        assert len(history) == 1
                        check_resume(history[0], lock["protocol"], official, episodes)
                    native = check_result(official)
                    assert [r["layout_id"] for r in native] == list(
                        range(len(episodes))
                    )
                    yield name, episodes, native
            assert not stream.read(1)


def triples(episode):
    for binding, before, lift, _ in events(episode)[0]:
        (close,) = [
            r
            for r in episode[before["tick"] : lift["tick"]]
            for e in r["events"]
            if e["event"] == "arrive" and e["phase"] == "close"
        ]
        assert before["tick"] < close["tick"] < lift["tick"]
        assert all(r["saved"] for r in (before, close, lift))
        yield binding, (before, close, lift)


def recompute(folder, binding, records):
    from rua_dojo.trajectory import Goal
    from rua_dojo.vision import Patch
    from rua_dojo.arm import Blocked
    from rua_parallax.pairs import visible
    from rua_surface.motion import check

    obs = [dict(state=r["state"], vision=visible(folder, r)) for r in records]
    try:
        return check(
            *obs, binding["side"], Patch(**binding["source"]), Goal(**binding["pick"])
        )
    except Blocked as exc:
        return dict(held=False, error=str(exc))


def confirm(p):
    if "error" in p:
        assert p == dict(held=False, error=p["error"]) and p["error"]
        return False
    assert min(p["near_count"], p["far_count"]) >= 100
    assert 0 <= p["shift"] <= 0.004 and p["height"] > 0.047
    assert all(0 <= p[k] <= 255 for k in ("appeared", "departed", "retained"))
    verdict = (
        p["appeared"] >= 14
        and p["departed"] >= 15
        and p["retained"] < min(46, 0.8 * p["appeared"])
    )
    assert p["held"] is verdict
    return verdict


def report(local, folder, write):
    dst = folder / "lift.json"
    assert (
        sha256((ROOT / "scripts/rua_surface/motion.py").read_bytes()).hexdigest()
        == SOURCE
    )
    if write and not local:
        raise ValueError("Missing images")
    old = {} if write else read(dst)["data"]
    data = {}
    totals = {}
    for name, episodes, native in batches():
        rows = []
        for i, (episode, truth) in enumerate(zip(episodes, native, strict=True)):
            for b, trio in triples(episode):
                proof = (
                    recompute(local / name / f"{i:03d}", b, trio)
                    if local
                    else old[name][len(rows)]["proof"]
                )
                cam = "cam_" + b["side"] + "_wrist"
                rows.append(
                    dict(
                        layout=i,
                        side=b["side"],
                        ticks=[r["tick"] for r in trio],
                        wrist=[r["images"][cam] for r in trio],
                        passed=truth["success"],
                        confirmed=confirm(proof),
                        proof=proof,
                    )
                )
        data[name] = rows
        totals[name] = dict(
            n=len(rows),
            seen=sum(r["confirmed"] for r in rows),
            in_success=sum(r["passed"] for r in rows),
            success_seen=sum(r["passed"] and r["confirmed"] for r in rows),
            missing=sum("error" in r["proof"] for r in rows),
        )
        print(name, totals[name], flush=True)
    assert set(data) == set(PRIMARY + PRIOR)
    audit = dict(source=SOURCE, data=data, totals=totals)
    if write:
        store(dst, audit)
    assert read(dst) == audit
    return totals


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, default=REPORT / "surface")
    p.add_argument("--local", type=Path)
    p.add_argument("--write", action="store_true")
    a = p.parse_args()
    report(a.local, a.out, a.write)
