"""Test a policy against recorded observations only through the first new command.

No simulator stepping or new model inference. The original native outcome
belongs exclusively to the earlier policy. No outcome is assigned to a branch.
"""

import argparse
from collections import Counter
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path

from rua_dojo.protocol import digest, files, read
from rua_runs import store
from rua_vantage.protocol import sources
from rua_vantage_replay import replay
import verify_rua_dojo as original


def summarize(items):
    return dict(
        episodes=len(items),
        actions=sum(r["prior_actions"] for r in items),
        original_passes=sum(r["original_pass"] for r in items),
        identical=sum(r["branch"] is None for r in items),
        proposed=sum(bool(r["branch"] and r["branch"]["proposed"]) for r in items),
        changed_passes=sum(
            r["original_pass"] and r["branch"] is not None for r in items
        ),
        reasons=dict(Counter(r["branch"]["original"] for r in items if r["branch"])),
    )


def check(saved, r):
    assert saved["terminal"] == "stopped" and saved["action"] is None
    assert saved["tick"] == r["tick"]
    assert saved["events"][-1]["reason"] == r["original"]
    assert r["events"][0]["reason"] == r["original"]
    assert r["proposed"] is (r["next_command"] is not None)
    if not r["proposed"]:
        assert r["events"][-1]["event"] == "reason"
        return
    cmd = r["next_command"]
    original.channels(cmd, observed=False)
    changes = []
    for side in ("left", "right"):
        key = side + "_arm_joint_state"
        changes.append(
            max(abs(x - y) for x, y in zip(saved["state"][key], cmd[key], strict=True))
        )
    assert min(changes) <= 1e-7 and max(changes) <= 0.1250001
    target = r["events"][1]
    if r["events"][0]["event"] == "tilt_refusal":
        assert target["event"] == "transit" and target["old_pick"] > 0.32
        assert max(target["pick"], target["place"], target["old_place"]) <= 0.32
        assert any(
            math.isclose(target["old_top"] - target["top"], k)
            for k in (0.004, 0.008, 0.012, 0.016)
        )
    else:
        assert r["events"][0]["event"] == "visibility_refusal"
        assert target["event"] == "reveal_patch"
        assert target["margin"] >= max(0.008, target["initial"] + 0.004)
        assert 0 < target["travel"] < 0.22


def audit(name, plan, result, trials, root, prior=None):
    assert plan["adapter"] == "AgentFeedback" and plan["profile"] == "27b"
    assert plan["sources"] == files("AgentFeedback")
    assert plan["development_ids"] == []
    assert len(trials) == len(plan["layouts"]) == 50
    native = original.check_result(result)
    assert [r["layout_id"] for r in native] == list(range(len(trials)))
    output = []
    for i, (rows, score) in enumerate(zip(trials, native, strict=True)):
        item = original.check_episode(rows)
        if root is not None:
            branch = replay(
                root / name / f"{i:03d}", plan["profile"], rows, prefix=True
            )
        else:
            branch = prior["items"][i]["branch"]
        if branch:
            check(rows[-1], branch)
        output.append(
            dict(
                layout=i,
                fingerprint=plan["layouts"][i],
                recording=digest(rows),
                original_pass=score["success"],
                prior_actions=item["steps"],
                original_stop=item["reason"],
                branch=branch,
            )
        )
        if root and (i + 1) % 5 == 0:
            print(name, i + 1, flush=True)
    return dict(
        source=digest(plan),
        candidate=digest(files("AgentFeedback") | sources()),
        seed=plan["seed"],
        items=output,
        summary=summarize(output),
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--report", type=Path, default=original.REPORT)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--local", type=Path)
    ap.add_argument("--write", action="store_true")
    a = ap.parse_args()
    if a.write and not a.local:
        ap.error("Archiving a first difference requires the original RGB frames")
    study = read(a.report / "study.json")
    assert a.name in study["batches"]
    path = a.report / original.ARCHIVE
    assert sha256(path.read_bytes()).hexdigest() == study["sha256"]
    with lzma.open(path, "rb") as stream:
        for name in study["batches"]:
            data = stream.readline()
            if name != a.name:
                continue
            tag, lock, result, rows, *history = json.loads(data)
            assert tag == a.name and len(history) <= 1
            if history:
                original.check_resume(history[0], lock["protocol"], result, rows)
            record = audit(
                tag,
                lock["protocol"],
                result,
                rows,
                a.local,
                None if a.local else read(a.output),
            )
            if a.write:
                store(a.output, record)
            assert record == read(a.output)
            print(a.name, record["summary"])
            return
    raise ValueError("Missing historical evidence")


if __name__ == "__main__":
    main()
