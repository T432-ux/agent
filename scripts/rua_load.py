"""Simulation-only comparison of a fixed angle margin and a measured grasp deflection."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import math
from pathlib import Path

import numpy as np

from rua_settle import panel
from rua_runs import store
from articulation import Contact, difference
from catalog import observe, bind
from commands import parse
from servo import Refusal, MotionStop
from simulator import BudgetStop

MODES = ("direct", "fixed", "feedback")
WAIT = panel.WAIT


def additional_angle(delta, length):
    """Bound angular slack by the observed lateral drift at half the grip length."""
    if not (0 <= delta <= 0.013 and 0.032 <= length <= 0.205):
        raise MotionStop("Outside the measured contact envelope")
    return min(math.radians(14), math.atan2(delta, length / 2))


class Turn(Contact):
    def __init__(self, state, advance, mode, measured, sign):
        super().__init__(state, advance, None)
        if mode not in MODES or sign not in (-1, 1):
            raise ValueError("Unknown turn")
        self.mode = mode
        self.span = measured.length
        self.sign = sign
        self.margin = 0.0
        self.check = None

    def drive(self, target, yaw, close, phase, **kwargs):
        if phase == "turn":
            if self.mode == "fixed":
                self.margin = math.radians(10)
            super().drive(target, yaw + self.sign * self.margin, close, phase, **kwargs)
            if self.mode == "feedback":
                drift = float(np.linalg.norm(self.feedback[:2] - target[:2]))
                gap = float(self.feedback[7])
                self.check = dict(lateral_m=drift, jaw_m=gap, span_m=self.span)
                if not 0.008 <= gap <= 0.060:
                    raise MotionStop("Turning contact unconfirmed")
                self.margin = additional_angle(drift, self.span)
                if self.margin > math.radians(1):
                    super().drive(
                        target,
                        yaw + self.sign * self.margin,
                        True,
                        "adjust",
                        sustain=3,
                        tolerance=0.010,
                    )
            return
        if phase in ("open", "exit"):
            yaw += self.sign * self.margin
        super().drive(target, yaw, close, phase, **kwargs)


def indicator(frame, tab):
    """High chroma near but outside the grip. A diagnostic, never a success flag."""
    rgb = frame.rgb.astype(np.int16)
    candidates = (rgb.max(2) - rgb.min(2) > 120) & (rgb.max(2) > 190)
    xyz = frame.points()[candidates]
    radius = np.linalg.norm(xyz[:, :2] - tab.xy, axis=1)
    return int(
        ((radius > 0.06) & (radius < 0.24) & (abs(xyz[:, 2] - tab.top) < 0.09)).sum()
    )


def execute(mode, command, first, checked, state, advance):
    p = dict(status="Refusal", reason=None, marks=[], check=None, margin=0.0)
    servo = None
    try:
        program = parse(command, first.items)
        if (
            len(program) != 1
            or program[0][0] not in ("T", "F")
            or abs(first.table - checked.table) > 0.004
        ):
            raise Refusal("Need a single bound turn")
        op, key = program[0]
        tag, tab = bind(checked, first.items[key])
        p["ref"] = tag
        sign = 1 if op == "T" else -1
        home = state()[:3].copy()
        servo = Turn(state, advance, mode, tab, sign)
        p["marks"] = servo.marks
        servo.rotate(checked, tab, sign)
        servo.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)
        for _ in range(20):
            advance(WAIT, "settle_after")
        p["status"] = "returned"
    except (MotionStop, Refusal, BudgetStop) as exc:
        p.update(status=type(exc).__name__, reason=str(exc))
    if servo:
        p.update(check=servo.check, margin=servo.margin)
    return p


def run(folder, t, command, mode):
    with panel.suite.trial(folder, t) as arm:
        first = observe(arm.photo("initial"), arm.state())
        for _ in range(panel.HOLD):
            arm.advance(WAIT, "infer")
        pre = arm.photo("preflight")
        scene = observe(pre, arm.state())
        p = execute(mode, command, first, scene, arm.state, arm.advance)
        visual = None
        if p["status"] == "returned":
            frame = arm.photo("released")
            assert frame.step > scene.step and frame.step == len(arm.trace)
            old = scene.items[p["ref"]]
            try:
                fresh = observe(frame, arm.state())
                tag, new = bind(fresh, old, radius=0.025)
                visual = dict(
                    before=old.dump(),
                    after=new.dump(),
                    ref=tag,
                    motion=difference(new.yaw, old.yaw),
                    signal=[indicator(pre, old), indicator(frame, new)],
                    distance=math.dist(old.xy, new.xy),
                )
            except Refusal as exc:
                visual = dict(reason=str(exc))
        result = dict(
            public=p,
            visual=visual,
            command=command,
            mode=mode,
            frames=arm.photos,
            controls=arm.trace,
            native=arm.privileged,
        )
    return result


def sources():
    return panel.sources() | {
        "scripts/rua_load.py": sha256(Path(__file__).read_bytes()).hexdigest()
    }


def register(raw):
    """Freeze the actual answers, references and previous outcomes before new motions."""
    batches = {}
    for split in ("pilot", "test"):
        plan = panel.read(raw / split / "protocol.json")
        if plan["sources"] != panel.sources():
            raise ValueError("Different measured interface")
        rows = []
        for i, task in enumerate(plan["tasks"]):
            folder = raw / split / f"{i:03d}"
            answer = panel.read(folder / "27b.json")
            if answer["stamp"] != panel.stamp(plan, task):
                raise ValueError("Changed decision")
            rows.append(
                dict(
                    task=task,
                    answer=panel.suite.study.digest(answer),
                    command=answer["command"],
                )
            )
        batches[split] = rows
    return dict(
        batches=batches,
        sources=sources(),
        modes=list(MODES),
        when=datetime.now(timezone.utc).isoformat(),
        outcome="Reuse the fixed 27B claims. Compare 68 degrees, 78 degrees, and 68 followed by a bounded correction from lateral tracking error. Preserve the original tracking tolerance. Require the same 20-step stable release with no other motion. Compare all via paired switches on 49 repeated initial states per task. Show tracking stops, visual remeasurement and ambiguous indicators separately.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--register", type=Path)
    ap.add_argument("--split", choices=("pilot", "test"))
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    panel.suite.cv2.setNumThreads(1)
    if a.register:
        a.root.mkdir()
        store(a.root / "plan.json", register(a.register))
        return
    if not a.split or not 0 <= a.shard[0] < a.shard[1]:
        ap.error("Choose a split and shard")
    plan = panel.read(a.root / "plan.json")
    if plan["modes"] != list(MODES):
        raise ValueError("Changed methods")
    for i, row in enumerate(plan["batches"][a.split]):
        if i % a.shard[1] != a.shard[0]:
            continue
        for mode in MODES:
            if sources() != plan["sources"]:
                raise ValueError("Changed inputs")
            folder = a.root / a.split / f"{i:03d}" / mode
            dest = folder / "outcome.json"
            if dest.exists():
                continue
            folder.mkdir(parents=True)
            record = run(folder, row["task"], row["command"], mode)
            store(dest, record)
            print(
                "tested",
                a.split,
                i,
                mode,
                record["public"]["status"],
                len(record["controls"]),
                record["native"][-1]["native"],
                flush=True,
            )


if __name__ == "__main__":
    main()
