"""Recover an offset pivot with RGB-D. Two paired translation-only interventions."""

import argparse
from hashlib import sha256
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from rua_load import panel, register as original, WAIT  # noqa:E402
from rua_axis.geometry import locate, consistent, orbit  # noqa:E402
from rua_runs import store  # noqa:E402
from rua_settle.turn import Rotation  # noqa:E402
from articulation import Contact  # noqa:E402
from catalog import observe, bind  # noqa:E402
from commands import parse  # noqa:E402
from servo import MotionStop, Refusal  # noqa:E402
from simulator import BudgetStop  # noqa:E402
import numpy as np  # noqa:E402

PAIRS = {"center": "direct", "orbit": "ramp"}


class Offset(Rotation):
    def __init__(self, mode, state, advance, center):
        super().__init__(PAIRS[mode], state, advance)
        self.plan = mode
        self.center = center

    def drive(self, target, yaw, close, phase, **kwargs):
        if self.center is None or phase == "clear":
            return super().drive(target, yaw, close, phase, **kwargs)
        if self.plan == "center":
            return super().drive(
                np.r_[self.center, target[2]], yaw, close, phase, **kwargs
            )
        if phase not in ("turn", "open", "exit"):
            return super().drive(target, yaw, close, phase, **kwargs)
        if self.start is None:
            raise MotionStop("No preceding grip")

        def at(angle):
            return np.r_[orbit(target[:2], self.center, angle - self.start), target[2]]

        if phase == "turn":
            if not close:
                raise MotionStop("Unconfirmed rotary contact")
            for angle in np.linspace(self.start, yaw, 16)[1:-1]:
                Contact.drive(
                    self, at(angle), angle, True, "sweep", tolerance=0.010, limit=2
                )
        return Contact.drive(self, at(yaw), yaw, close, phase, **kwargs)


def execute(mode, command, first, checked, before, after, state, advance):
    p = dict(status="Refusal", reason=None, marks=[], axis=None)
    try:
        program = parse(command, first.items)
        if (
            len(program) != 1
            or program[0][0] not in ("T", "F")
            or abs(first.table - checked.table) > 0.004
            or before.step != first.step
            or after.step != checked.step
            or after.step <= before.step
        ):
            raise Refusal("Need a selected rotation with two current measurements")
        op, key = program[0]
        old = first.items[key]
        ref, tab = bind(checked, old)
        a, b = locate(before.points(), old), locate(after.points(), tab)
        center = b["center"] if consistent(a, b) else None
        p.update(ref=ref, axis=dict(before=a, after=b, center=center))
        servo = Offset(mode, state, advance, center)
        home = state()[:3].copy()
        p["marks"] = servo.marks
        servo.rotate(checked, tab, 1 if op == "T" else -1)
        servo.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)
        for _ in range(20):
            advance(WAIT, "settle_after")
        p.update(status="returned")
    except (Refusal, MotionStop, BudgetStop) as e:
        p.update(status=type(e).__name__, reason=str(e))
    return p


def run(folder, t, command, mode):
    with panel.suite.trial(folder, t) as arm:
        before = arm.photo("initial")
        first = observe(before, arm.state())
        for _ in range(panel.HOLD):
            arm.advance(WAIT, "infer")
        after = arm.photo("preflight")
        checked = observe(after, arm.state())
        p = execute(
            mode, command, first, checked, before, after, arm.state, arm.advance
        )
        return dict(
            public=p,
            mode=mode,
            command=command,
            frames=arm.photos,
            controls=arm.trace,
            native=arm.privileged,
        )


def sources():
    from rua_load import sources as earlier

    return earlier() | {
        str(p.relative_to(panel.suite.ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in HERE.glob("*.py")
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--register", type=Path)
    ap.add_argument("--split", choices=panel.PANELS)
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    panel.suite.cv2.setNumThreads(1)
    if a.register:
        plan = original(a.register)
        plan.update(
            sources=sources(),
            modes=list(PAIRS),
            pairs=PAIRS,
            outcome="Reuse the actual 27B choices from two known tasks. Compare centered contact with direct and around-axis motion with ramp. Same grip height, angle, tolerances, pace and return criteria. Fit a circular supporting face below a measured grip in both exposures. Use the unchanged parent motion on insufficient evidence. Report all paired 20-step sustained outcomes after return, tracking stops, lost successes, new successes and collateral movement. Not a generalization test.",
        )
        a.root.mkdir()
        store(a.root / "plan.json", plan)
        return
    if not a.split or not 0 <= a.shard[0] < a.shard[1]:
        ap.error("Specify split and shard")
    plan = panel.read(a.root / "plan.json")
    if plan["pairs"] != PAIRS or plan["modes"] != list(PAIRS):
        raise ValueError("Changed variants")
    for i, row in enumerate(plan["batches"][a.split]):
        if i % a.shard[1] != a.shard[0]:
            continue
        for mode in PAIRS:
            if plan["sources"] != sources():
                raise ValueError("Changed code")
            folder = a.root / a.split / f"{i:03}" / mode
            dest = folder / "outcome.json"
            if dest.exists():
                continue
            folder.mkdir(parents=True)
            evidence = run(folder, row["task"], row["command"], mode)
            store(dest, evidence)
            p = evidence["public"]
            print(
                i,
                mode,
                p["status"],
                p["reason"],
                bool((p["axis"] or {}).get("center")),
                len(evidence["controls"]),
                all(x["native"] for x in evidence["native"][-20:]),
                flush=True,
            )


if __name__ == "__main__":
    main()
