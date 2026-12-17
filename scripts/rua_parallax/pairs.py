"""Reconstruct witness tests from the actual stored wrist exposures."""

from hashlib import sha256
import json
import math

import numpy as np
from rua_dojo.arm import Arm, Blocked, sensors
from rua_dojo.trajectory import Goal, witness
from rua_dojo.vision import Patch
from .grip import evidence, confirms


def visible(root, row):
    assert row["saved"]
    with np.load(root / f"rgb-{row['tick']:04}.npz", allow_pickle=False) as data:
        images = {k: data[k] for k in data.files}
    assert row["images"] == {
        k: sha256(f.tobytes()).hexdigest() for k, f in images.items()
    }
    return {k: dict(color=f) for k, f in images.items()}


def exam(root, row, event):
    side = event["side"]
    item = Patch(**event["source"])
    goal = Goal(**event["pick"])
    state = row["state"]
    vis = visible(root, row)
    arm = Arm.observe(side, state)
    old = witness(dict(state=state, vision=vis), arm, item, goal)
    _, pos, basis = sensors(state, side)
    # No finger channel in the new evidence function.
    pose = {
        side + "_" + field: state[side + "_" + field]
        for field in ("arm_joint_state", "ee_pose")
    }
    name = "cam_" + side + "_wrist"
    signal = wide = error = None
    try:
        image = vis[name]["color"]
        signal = evidence(image, pose, side, item, goal)
        wide = evidence(image, pose, side, item, goal, relative=False)
    except Blocked as exc:
        error = str(exc)
    return dict(
        tick=row["tick"],
        images=row["images"],
        link=pos.tolist(),
        basis=basis.tolist(),
        prior=old,
        vote=bool(old["seen"] and old["elevated"]),
        signal=signal,
        wide=wide,
        broad=bool(wide and confirms(wide)),
        error=error,
        confirmed=bool(signal and confirms(signal)),
    )


def collect(path):
    rows = list(map(json.loads, (path / "policy.jsonl").read_text().splitlines()))
    before = binding = None
    results = []
    for i, r in enumerate(rows):
        assert r["tick"] == i
        for event in r["events"]:
            k = event["event"]
            if k == "bind":
                assert before is None and binding is None
                binding = event
            elif k == "arrive" and event["phase"] == "approach":
                assert binding["side"] == event["side"] and before is None
                before = r
            elif k == "lift":
                assert before and binding
                neg, pos = (exam(path, record, binding) for record in (before, r))
                delta = math.dist(neg["prior"]["xyz"], pos["prior"]["xyz"])
                assert all(
                    np.allclose(a, event[key], rtol=0, atol=1e-8)
                    for key, a in pos["prior"].items()
                )
                phases = [
                    e["phase"]
                    for rec in rows[before["tick"] : i + 1]
                    for e in rec["events"]
                    if e["event"] == "arrive"
                ]
                assert phases == ["approach", "lower", "close", "lift"]
                results.append(
                    dict(bind=binding, before=neg, after=pos, distance=delta)
                )
                binding = before = None
    return results, binding is not None
