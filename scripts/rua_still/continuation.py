"""Simulate late disturbances and score the physical tails separately from the observer."""

from dataclasses import asdict
from math import cos, sin, pi, dist
import random

from observe import measure
from rua_relative.episode import TAIL
from rua_relative.rig import Apparatus
from rua_relative.judge import evaluate
from rua_relative.protocol import digest
from .witness import View, WINDOW, confirm


BRANCHES = ("quiet", "reference", "held", "other")
SEEDS = {"pilot": 31679, "test": 89119, "transfer": 331883}


def script(case, branch):
    if branch not in BRANCHES:
        raise ValueError("Unknown intervention")
    if branch == "quiet":
        return {}
    rng = random.Random(SEEDS[case.split] + case.index)
    a, b = case.first[0], case.second[0]
    other = next(i for i in range(len(case.layout.pieces)) if i not in (a, b))
    angle = rng.uniform(-pi, pi)
    magnitude = rng.choice((0.46, 0.57, 0.68))
    return dict(
        who=dict(reference=a, held=b, other=other)[branch],
        vector=[magnitude * cos(angle), magnitude * sin(angle)],
        after=rng.choice((2, 4, 6)),
    )


def run(case, old, branch):
    if WINDOW != TAIL or not old["score"]["claimed"]:
        raise ValueError("Only unconditional claims have a post-release tail")
    public = old["public"]
    private = old["private"]
    change = script(case, branch)
    commands = public["commands"]
    observations = []
    arms = []
    truth = []
    with Apparatus(case.layout) as w:
        start = View.from_shot(measure(0, 0, w.view()))
        if start.rgbd != public["frame"]:
            raise ValueError("Different initial exposure")
        for t, cmd in enumerate(commands):
            if t == private["at"].get("touch"):
                w.touch(case.first[0], case.force)
            if (
                w.read().tolist() != public["actual"][t]
                or w.truth().tolist() != private["poses"][t]
            ):
                raise ValueError(f"Different original history at {t}")
            w.advance(cmd)
        for i in range(WINDOW):
            tick = len(commands) + i
            observations.append(asdict(View.from_shot(measure(tick, tick, w.view()))))
            arms.append(w.read().tolist())
            truth.append(w.truth().tolist())
            stimulus = (
                (change["who"], change["vector"]) if i == change.get("after") else None
            )
            w.advance(commands[-1], stimulus)
    return dict(
        before=asdict(start),
        frames=observations,
        poses=truth,
        encoders=arms,
        force=change,
    )


def grade(case, old, new, branch):
    pub = old["public"]
    priv = old["private"]
    if new["force"] != script(case, branch) or new["before"]["rgbd"] != pub["frame"]:
        raise ValueError("Unexpected input")
    h = View(**new["before"])
    if {k: r["xy"] for k, r in h.pieces.items()} != pub["measurements"]:
        raise ValueError("Different starting positions")
    n = len(pub["commands"])
    if not (len(new["poses"]) == len(new["encoders"]) == len(new["frames"]) == TAIL):
        raise ValueError("Truncated tail")
    original = priv["poses"][-TAIL:]
    change = new["force"]
    if (
        original[: change.get("after", TAIL - 1) + 1]
        != new["poses"][: change.get("after", TAIL - 1) + 1]
    ):
        raise ValueError("Early physical change")
    actual = dict(pub, actual=pub["actual"][:n] + new["encoders"])
    interior = dict(priv, poses=priv["poses"][:n] + new["poses"])
    score = evaluate(case, actual, interior)
    if not score["claimed"]:
        raise ValueError("Missing original declaration")
    if branch == "quiet" and (
        score != old["score"] or pub != actual or priv != interior
    ):
        raise ValueError("Quiet replay is different")
    samples = [View(**f) for f in new["frames"]]
    program = pub["turns"][-1]["reply"]["text"]
    status = dict(
        instant=None,
        latest=confirm(h, n, samples[-1:], program, history=False),
        series=confirm(h, n, samples, program, history=True),
    )
    motion = None
    if change:
        idx = change["who"]
        motion = round(
            max(
                dist(x[idx][:3], y[idx][:3])
                for x, y in zip(new["poses"], original, strict=True)
            )
            * 1000,
            3,
        )
    return dict(
        truth=score["passed"],
        wrong=score["wrong"],
        claimed=status,
        induced_mm=motion,
        precondition=digest(
            [new["before"], new["frames"][: change.get("after", TAIL - 1) + 1]]
        ),
    )


def compare(case, old, readings):
    if set(readings) != set(BRANCHES):
        raise ValueError("Missing intervention")
    rows = {}
    base = readings["quiet"]
    for branch in BRANCHES:
        details = readings[branch]
        row = grade(case, old, details, branch)
        until = details["force"].get("after", TAIL - 1) + 1
        if details["before"] != base["before"] or any(
            details[k][:until] != base[k][:until]
            for k in ("poses", "frames", "encoders")
        ):
            raise ValueError("Unmatched prefix")
        rows[branch] = row
    return rows
