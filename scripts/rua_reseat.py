"""Re-sense a rotated grip after release and test one limited second contact."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import lzma
import math
from pathlib import Path

from rua_load import panel, sources as previous, WAIT
from rua_runs import store
from articulation import Contact
from catalog import observe, bind, Feature
from servo import MotionStop, Refusal
from simulator import BudgetStop

MODES = {"wait": 0, "small": 12, "medium": 25}
BASE = panel.suite.ROOT / "docs/agent-rua/settle/load"


class Limited(Contact):
    def __init__(self, state, advance, angle):
        super().__init__(state, advance, None)
        self.angle = angle
        self.start = None

    def drive(self, target, yaw, close, phase, **kwargs):
        if phase == "close":
            self.start = yaw
        if phase in ("turn", "open", "exit"):
            if self.start is None:
                raise MotionStop("Missing initial contact")
            yaw = self.start + self.angle
        return super().drive(target, yaw, close, phase, **kwargs)


def second(mode, op, original, frame, state, advance):
    """Use only the first reference, a fresh view and measured robot feedback."""
    if op not in ("T", "F") or mode not in MODES:
        raise ValueError("Unsupported correction")
    angle = (1 if op == "T" else -1) * math.radians(MODES[mode])
    grip = Limited(state, advance, angle)
    record = dict(
        angle=angle,
        marks=grip.marks,
        status="unconfirmed",
        reason=None,
        measurement=None,
    )
    try:
        if not angle:
            for _ in range(160):
                advance(WAIT, "wait")
        else:
            hand = state()
            if hand[7] < 0.066:
                raise Refusal("Gripper did not open after the first motion")
            now = observe(frame, hand)
            if abs(now.table - original.level) > 0.004:
                raise Refusal("Table height changed")
            label, p = bind(now, original, radius=0.025)
            record["measurement"] = dict(label=label, feature=p.dump(), step=frame.step)
            home = hand[:3].copy()
            grip.rotate(now, p, 1 if angle > 0 else -1)
            grip.drive(home, 0.0, False, "clear", tolerance=0.010, sustain=10)
        for _ in range(20):
            advance(WAIT, "settle_after")
        record.update(status="returned")
    except (MotionStop, Refusal, BudgetStop) as exc:
        record.update(status=type(exc).__name__, reason=str(exc))
    return record


def run(folder, t, mode, prior):
    if prior["public"]["status"] != "returned" or "before" not in prior["visual"]:
        raise ValueError(
            "This study requires the original returned, visually tracked trials"
        )
    command = prior["command"]
    control = prior["visual"]["before"]
    old = Feature(**(control | dict(normal=tuple(control["normal"]))))
    with panel.suite.trial(folder, t) as arm:
        cs = prior["controls"]
        for c in cs[10:]:
            arm.advance(c["action"], c["phase"])
        if arm.trace != cs:
            raise ValueError("First contact changed")
        frame = arm.photo("released")
        h = prior["frames"][-1]
        if frame.step != len(cs) or frame.fingerprint != h["fingerprint"]:
            raise ValueError("Could not reproduce the released view")
        p = second(mode, command[0], old, frame, arm.state, arm.advance)
        if arm.privileged[: len(cs) + 1] != prior["native"]:
            raise ValueError("Different physical prefix")
        return dict(
            mode=mode,
            public=p,
            command=command,
            start=len(cs),
            images=arm.photos,
            prefix=panel.suite.study.digest(prior),
            controls=arm.trace[len(cs) :],
            native=arm.privileged[len(cs) + 1 :],
        )


def sources():
    return previous() | {
        "scripts/rua_reseat.py": sha256(Path(__file__).read_bytes()).hexdigest()
    }


def plan(base):
    reference = panel.read(base / "study.json")
    if (
        sha256((base / "extra.jsonl.xz").read_bytes()).hexdigest()
        != reference["sha256"]
    ):
        raise ValueError("Missing initial evidence")
    return dict(
        when=datetime.now(timezone.utc).isoformat(),
        sources=sources(),
        baseline=reference,
        modes=MODES,
        horizon=420,
        settle=20,
        wait=160,
        outcome="Known tasks only. Continue both directions from the original returned 27B trajectories, regardless of first success or failure. Compare 160 extra holds and two bounded re-grips with the actual new camera exposure (12 or 25 degrees in the requested direction). Include all tracking errors and second attempts on previously successful cases. Require complete withdrawal, twenty sustained native steps and no collateral displacement over 15 mm within the original budget. No new model call. Report against unchanged initial and extended waiting separately.",
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, required=True)
    ap.add_argument("--baseline", type=Path, default=BASE)
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--split", choices=panel.PANELS)
    ap.add_argument("--shard", type=int, nargs=2, default=(0, 1))
    a = ap.parse_args()
    panel.suite.cv2.setNumThreads(1)
    p = plan(a.baseline)
    if a.register:
        a.root.mkdir()
        store(a.root / "plan.json", p)
        return
    if not a.split or not 0 <= a.shard[0] < a.shard[1]:
        ap.error("Specify split and shard")
    frozen = panel.read(a.root / "plan.json")
    if p | dict(when=frozen["when"]) != frozen:
        raise ValueError("Different registration")
    base = panel.read(a.baseline / "plan.json")
    if panel.suite.study.digest(base) != p["baseline"]["plan"]:
        raise ValueError("Different initial tasks")
    with lzma.open(a.baseline / "extra.jsonl.xz", "rt", encoding="utf-8") as f:
        for line in f:
            part, i, all_modes = json.loads(line)
            if part != a.split or i % a.shard[1] != a.shard[0]:
                continue
            row = base["batches"][part][i]
            prior = all_modes["direct"]
            if prior["command"] != row["command"]:
                raise ValueError("Decision mismatch")
            for mode in MODES:
                if p["sources"] != sources():
                    raise ValueError("Changed code")
                folder = a.root / a.split / f"{i:03}" / mode
                if (folder / "outcome.json").exists():
                    continue
                folder.mkdir(parents=True)
                v = run(folder, row["task"], mode, prior)
                store(folder / "outcome.json", v)
                print(
                    i,
                    mode,
                    v["public"]["status"],
                    v["public"]["reason"],
                    len(v["controls"]) + v["start"],
                    all(u["native"] for u in v["native"][-20:]),
                    flush=True,
                )


if __name__ == "__main__":
    main()
