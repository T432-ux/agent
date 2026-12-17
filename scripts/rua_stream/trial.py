"""Wall-clock experiments. Stimuli and private physics traces stay outside the policy."""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import time
import threading

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts/rua_transfer"))
sys.path.insert(0, str(ROOT / "src"))

from cases import KINDS, SEEDS, suite  # noqa: E402
from decide import FORMATS, MEMORIES  # noqa: E402
from observe import measure  # noqa: E402
from runtime import Controller, MAX_AGE_MS, MAX_REQUESTS  # noqa: E402
from serve_models import PROFILES, verify  # noqa: E402
from world import HZ, World  # noqa: E402

START = 12
HORIZON = 260
NS = int(1e9 / HZ)


def write(file, data):
    with file.open("x", encoding="utf8") as f:
        json.dump(data, f, separators=(",", ":"), allow_nan=False, ensure_ascii=False)
        f.write("\n")


def sources():
    files = list(HERE.glob("*.py")) + [
        ROOT / p
        for p in (
            "scripts/rua_transfer/serve_models.py",
            "scripts/rua_stage3/serve.py",
            "src/gpt_g1/g1_perception.py",
        )
    ]
    return {
        str(p.relative_to(ROOT)): sha256(p.read_bytes()).hexdigest()
        for p in sorted(files)
    }


def expose(world, when):
    return measure(world.clock, when, world.view())


class LanguageStream:
    """Deliver an operator event on a separate wall clock between two simulator polls."""

    def __init__(self):
        self.timer = None
        self.message = None

    def schedule(self, case, origin):
        if self.timer is not None or not (case.update or case.family == "stop"):
            return
        due = origin + case.delay_ticks * NS - case.lead_ms * 1_000_000

        def arrive():
            self.message = dict(
                at=time.monotonic_ns(),
                due=due,
                message=case.update or None,
                stop=case.family == "stop",
            )

        self.timer = threading.Timer(max(0, (due - time.monotonic_ns()) / 1e9), arrive)
        self.timer.start()

    def close(self):
        if self.timer:
            self.timer.cancel()
            self.timer.join()


def stimulus(case, world, control, changed, channel=None):
    """Deliver future inputs through the public channel. No event schedule reaches decide()."""
    tick = world.clock
    if tick == START and case.canonical:
        if (
            case.cue is None
            or case.family != "history"
            or (control.first_dispatch is not None and control.first_dispatch < tick)
        ):
            raise RuntimeError("Invalid pre-instruction synchronization")
        world.synchronize()
    if tick < START and case.cue is not None:
        x, y = case.layout.pieces[case.cue].xy
        world.intervention(case.cue, (x, y + 0.102 * max(0, 1 - tick / (START - 2))))
    if changed or case.family in ("static", "history", "absent"):
        return None
    if case.shift is not None:
        if (
            control.first_dispatch is None
            or tick < control.first_dispatch + case.delay_ticks
        ):
            return None
        world.intervention(case.pick, case.shift)
        return dict(tick=tick, at=time.monotonic_ns(), message=None, stop=False)
    if channel is not None:
        return dict(channel.message, tick=tick) if channel.message else None
    # Offline verification uses the recorded reception tick, with no wall-clock waits.
    if control.reception is not None and tick == control.reception:
        return dict(tick=tick, message=case.update or None, stop=case.family == "stop")
    return None


def play(case, controller, folder, *, paced=True):
    with World(case.layout) as world:
        # Prime OpenGL, geometry and the wrist camera outside the timed interval.
        expose(world, time.monotonic_ns())
        world.view("wrist")
        ticks, change = [], None
        channel = LanguageStream()
        end_tick = None
        start = time.monotonic_ns()
        try:
            for tick in range(HORIZON):
                if tick != world.clock:
                    raise RuntimeError("Physics clock drift")
                target = start + tick * NS + controller.blocked_ns
                if paced:
                    remaining = (target - time.monotonic_ns()) / 1e9
                    if remaining > 0:
                        time.sleep(remaining)
                if tick == START and case.family == "inflight":
                    channel.schedule(case, target)
                event = stimulus(case, world, controller, change, channel)
                if event:
                    change = event
                actual = world.read()
                before = time.monotonic_ns()
                shot = expose(world, before)
                exposed = time.monotonic_ns()
                command, phase = controller.tick_once(
                    shot,
                    actual,
                    lambda: world.view("wrist"),
                    start=tick == START,
                    message=event and event["message"],
                    stop=event and event["stop"],
                )
                issued = time.monotonic_ns()
                if (case.family == "carry" and phase == "carry") or (
                    case.family not in ("carry", "inflight")
                    and tick == controller.first_dispatch
                ):
                    channel.schedule(case, target)
                row = dict(
                    tick=tick,
                    target=target,
                    captured=before,
                    observed=exposed,
                    issued=issued,
                    phase=phase,
                    epoch=controller.epoch,
                    action_epoch=controller.action_epoch,
                    command=command.tolist(),
                    actual=actual.tolist(),
                    poses=world.truth().tolist(),
                    frame=shot.fingerprint,
                    blocked=controller.blocked_ns,
                )
                world.step(command)
                row["done"] = time.monotonic_ns()
                ticks.append(row)
                if controller.terminal:
                    if end_tick is None:
                        end_tick = tick
                    if tick >= end_tick + 6:
                        break
        finally:
            channel.close()
            controller.close()
            record = dict(
                ticks=ticks,
                change=change,
                events=controller.events,
                requests=controller.requests,
                submitted=controller.submitted,
                status=controller.terminal or "timeout",
                first_dispatch=controller.first_dispatch,
                blocked=controller.blocked_ns,
            )
            write(folder / "record.json", record)
        return record


def main():
    import importlib.metadata as packages

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--model", choices=PROFILES, required=True)
    ap.add_argument("--server", type=Path, required=True)
    ap.add_argument("--delivery", choices=("live", "turn"), default="live")
    ap.add_argument("--memory", choices=MEMORIES, default="delta")
    ap.add_argument("--syntax", choices=FORMATS, default="brief")
    ap.add_argument("--clock", choices=("wall", "paused"), default="wall")
    ap.add_argument("--split", choices=SEEDS, required=True)
    ap.add_argument("--families", choices=KINDS, nargs="+")
    ap.add_argument("--freeze-from", type=Path)
    args = ap.parse_args()
    if os.getenv("MUJOCO_GL") != "egl":
        ap.error("Use the headless EGL renderer")
    config = dict(
        profile=args.model,
        memory=args.memory,
        syntax=args.syntax,
        delivery=args.delivery,
        paused=args.clock == "paused",
    )
    version = dict(
        sources=sources(),
        server=verify(args.model, args.server),
        config=config,
        packages={
            p: packages.version(p)
            for p in ("numpy", "mujoco", "opencv-python", "Pillow")
        },
        hz=HZ,
        operator="asynchronous",
        preface="synchronized",
        held_tool=True,
        max_age_ms=MAX_AGE_MS,
        requests=MAX_REQUESTS,
        horizon=HORIZON,
        start=START,
    )
    if args.split in ("reserve", "extension") and not args.freeze_from:
        ap.error("Use a frozen development directory")
    if args.freeze_from:
        path = args.freeze_from
        old = json.loads((path / "manifest.json").read_bytes())
        if old["split"] not in ("pilot", "development") or old["version"] != version:
            raise ValueError("Condition differs from frozen development run")
        if not all(
            (path / f"{i:03}" / "record.json").is_file()
            for i in range(len(old["cases"]))
        ):
            raise ValueError("Incomplete development run")
    cases = [
        c for c in suite(args.split) if not args.families or c.family in args.families
    ]
    args.out.mkdir(parents=True)
    write(
        args.out / "manifest.json",
        dict(
            version=version,
            split=args.split,
            seed=SEEDS[args.split],
            cases=[c.describe() for c in cases],
        ),
    )
    for i, c in enumerate(cases):
        if sources() != version["sources"]:
            raise RuntimeError("Sources changed")
        folder = args.out / f"{i:03}"
        folder.mkdir()
        ctrl = Controller(c.instruction, **config)
        log = play(c, ctrl, folder)
        print(
            i,
            c.name,
            log["status"],
            len(log["ticks"]),
            [
                (r["pair"], round((r["ready"] - r["started"]) / 1e6))
                for r in log["requests"]
            ],
            [(e["tick"], e["kind"]) for e in log["events"]],
            flush=True,
        )
    if sources() != version["sources"]:
        raise RuntimeError("Sources changed")


if __name__ == "__main__":
    main()
