"""After release, compare geometric prediction with a new view before returning."""

import argparse
from dataclasses import replace
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path

from rua_load import panel, indicator, WAIT
from rua_axis.geometry import locate, orbit
from rua_reseat import BASE, Limited, sources as prior_sources
from rua_runs import store
from catalog import observe, bind, Scene
from servo import MotionStop, Refusal
from simulator import BudgetStop

MODES = ("predicted", "early")
REFERENCE = BASE.parent / "reseat"


def positive(op, start, end, area):
    """Use the appearance of a strong visible cue to forgo a redundant on command."""
    if (
        op not in ("T", "F")
        or area <= 0
        or min(start, end) < 0
        or max(start, end) > area
    ):
        raise ValueError("Invalid signal")
    return op == "T" and end - start > 0.001 * area


def prediction(grip, axis, sign):
    if sign not in (-1, 1) or grip.form != "tab" or not axis:
        raise Refusal("No supported pivot estimate")
    angle = math.radians(68) * sign
    center = orbit(grip.xy, axis["center"], angle)
    yaw = (grip.yaw + angle + math.pi / 2) % math.pi - math.pi / 2
    return replace(grip, xy=tuple(map(float, center)), yaw=yaw)


def plan_action(mode, op, grip, before, fresh, state):
    """No judge state, task identity or final reference measurement crosses here."""
    hand = state()
    if op not in ("T", "F") or mode not in MODES or hand[7] < 0.066:
        raise Refusal("Unavailable second contact")
    if mode == "predicted":
        if fresh is not None:
            raise ValueError("Prediction must be blind to the released view")
        axis = locate(before.points(), grip)
        updated = prediction(grip, axis, 1 if op == "T" else -1)
        return updated, dict(axis=axis, repeat=True)
    if fresh.step <= before.step:
        raise Refusal("Outdated camera")
    scene = observe(fresh, hand)
    if abs(scene.table - grip.level) > 0.004:
        raise Refusal("Reference height changed")
    label, observed = bind(scene, grip, radius=0.025)
    a, b = indicator(before, grip), indicator(fresh, observed)
    defer = positive(op, a, b, before.rgb.shape[0] * before.rgb.shape[1])
    return observed, dict(label=label, light=[a, b], repeat=not defer)


def respond(mode, op, grip, before, fresh, home, state, advance):
    sign = 1 if op == "T" else -1
    drive = Limited(state, advance, math.radians(25) * sign)
    p = dict(
        status="unconfirmed",
        reason=None,
        marks=drive.marks,
        decision=None,
        feature=None,
    )
    try:
        contact, decision = plan_action(mode, op, grip, before, fresh, state)
        p.update(decision=decision, feature=contact.dump())
        if not decision["repeat"]:
            p["status"] = "deferred"
            return p
        current = Scene(contact.level, (fresh or before).step, dict(A=contact))
        drive.rotate(current, contact, sign)
        drive.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)
        for _ in range(20):
            advance(WAIT, "settle_after")
        p.update(status="returned")
    except (Refusal, MotionStop, BudgetStop) as exc:
        p.update(status=type(exc).__name__, reason=str(exc))
    return p


def run(folder, t, mode, prior):
    command = prior["command"]
    cs = prior["controls"]
    start = (
        next(i for i, c in enumerate(cs) if c["phase"] == "clear")
        if mode == "early"
        else len(cs)
    )
    with panel.suite.trial(folder, t) as arm:
        for c in cs[10:26]:
            arm.advance(c["action"], c["phase"])
        pre = arm.photo("preflight")
        grip = observe(pre, arm.state()).items[prior["public"]["ref"]]
        if pre.fingerprint != prior["frames"][1]["fingerprint"]:
            raise ValueError("Changed preflight view")
        home = arm.state()[:3].copy()
        for c in cs[26:start]:
            arm.advance(c["action"], c["phase"])
        if arm.trace != cs[:start]:
            raise ValueError("Changed initial controls")
        if mode == "predicted":
            home = arm.state()[:3].copy()
        fresh = arm.photo("released") if mode == "early" else None
        p = respond(mode, command[0], grip, pre, fresh, home, arm.state, arm.advance)
        if p["status"] == "deferred":
            for c in cs[start:]:
                arm.advance(c["action"], c["phase"])
        if arm.privileged[: start + 1] != prior["native"][: start + 1]:
            raise ValueError("Different dynamics before the branch")
        return dict(
            mode=mode,
            start=start,
            command=command,
            public=p,
            images=arm.photos,
            prefix=panel.suite.study.digest(prior),
            controls=arm.trace[start:],
            native=arm.privileged[start + 1 :],
        )


def sources():
    names = ("scripts/rua_axis/geometry.py", "scripts/rua_early.py")
    return prior_sources() | {
        k: sha256((panel.suite.ROOT / k).read_bytes()).hexdigest() for k in names
    }


def plan(base, reference):
    return dict(
        when=datetime.now(timezone.utc).isoformat(),
        sources=sources(),
        prior=panel.read(base / "study.json"),
        comparison=panel.read(reference / "study.json"),
        modes=list(MODES),
        step_limit=420,
        area=0.001,
        outcome="Same known cases. In one arm predict the second grasp from the first observed rotary support and commanded 68 degree motion without a later camera. In the other, measure on withdrawal as soon as the first ascent ends. If a large positive indicator appears for an ON request, finish the original retreat. Disappearance cannot prove OFF. Refuse stale or ambiguous grasps. Compare both with one pass and with 25 degree full-return regrasp, including new losses, failures during withdrawal and time cost. No selection by outcome.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--baseline", type=Path, default=BASE)
    ap.add_argument("--comparison", type=Path, default=REFERENCE)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--split", choices=panel.PANELS)
    ap.add_argument("--shard", nargs=2, type=int, default=(0, 1))
    a = ap.parse_args()
    panel.suite.cv2.setNumThreads(1)
    p = plan(a.baseline, a.comparison)
    if a.register:
        a.root.mkdir()
        store(a.root / "plan.json", p)
        return
    if not a.split or not 0 <= a.shard[0] < a.shard[1]:
        ap.error("Specify split and shard")
    frozen = panel.read(a.root / "plan.json")
    if p | dict(when=frozen["when"]) != frozen:
        raise ValueError("Different protocol")
    base = panel.read(a.baseline / "plan.json")
    path = a.baseline / "extra.jsonl.xz"
    if (
        panel.suite.study.digest(base) != p["prior"]["plan"]
        or sha256(path.read_bytes()).hexdigest() != p["prior"]["sha256"]
    ):
        raise ValueError("Wrong first operation")
    with lzma.open(path, "rt", encoding="utf8") as f:
        for line in f:
            split, i, batch = json.loads(line)
            if split != a.split or i % a.shard[1] != a.shard[0]:
                continue
            t = base["batches"][split][i]["task"]
            for mode in MODES:
                folder = a.root / split / f"{i:03}" / mode
                if (folder / "outcome.json").exists():
                    continue
                if p["sources"] != sources():
                    raise ValueError("Changed code")
                folder.mkdir(parents=True)
                result = run(folder, t, mode, batch["direct"])
                store(folder / "outcome.json", result)
                q = result["public"]
                print(
                    i,
                    mode,
                    q["status"],
                    q["reason"],
                    result["start"] + len(result["controls"]),
                    len(result["native"]) >= 20
                    and all(c["native"] for c in result["native"][-20:]),
                    flush=True,
                )


if __name__ == "__main__":
    main()
