"""RGB-only policy process for isolated RoboDojo trials. Never imports the simulator."""

from hashlib import sha256
import json
import math
from time import monotonic_ns

import numpy as np

from rua_revision.checkpoint import profile
from .arm import Arm, Blocked, SIDES, TABLE
from .intent import infer, parse
from .trajectory import plan, schedule, Servo
from .relay import select_route
from .consistency import contradiction, review, validate
from .vision import detect, remeasure


def serial(x):
    if isinstance(x, np.ndarray):
        return x.tolist()
    if isinstance(x, np.generic):
        return x.item()
    raise TypeError(type(x))


class Controller(Servo):
    """Ground once. Rebind each grasp and the visible support from fresh images."""

    def __init__(self, release, folder, *, decide=infer, reconsider=review):
        super().__init__()
        self.release = release
        self.folder = folder
        self.decide = decide
        self.reconsider = reconsider
        self.stream = None
        self.terminal = None
        self.instruction = None
        self.snapshots = set()

    def sample(self, obs):
        if self.t in self.snapshots:
            return
        # Exact runtime arrays keep local input reconstruction independent of
        # JPEG quality, with no conversion or decoding in the adapter.
        with (self.folder / f"rgb-{self.t:04d}.npz").open("xb") as f:
            np.savez_compressed(f, **{k: v["color"] for k, v in obs["vision"].items()})
        self.snapshots.add(self.t)

    def run(self, obs):
        self.sample(obs)
        arms = [Arm.observe(side, obs["state"]) for side in SIDES]
        rgb = obs["vision"]["cam_head"]["color"]
        items = detect(rgb)
        self.mark(
            "initial",
            surfaces={k: v.dump() for k, v in items.items()},
            mounts={
                arm.side: dict(base=arm.base, yaw=arm.yaw, home=arm.home)
                for arm in arms
            },
        )
        if not items:
            raise Blocked("No graspable surface in initial image")
        response = self.decide(rgb, items, self.instruction, profile(self.release))
        self.mark("decision", response=response)
        program = parse(response["text"], items)
        if contradiction(program, items, self.instruction):
            self.mark("conflict")
            response = self.reconsider(
                rgb, items, self.instruction, profile(self.release)
            )
            self.mark("review", response=response)
            program = validate(parse(response["text"], items), items, self.instruction)
        order = schedule(arms, program, items)
        self.mark("program", operation=program.operator, order=order)
        if program.operator == "H":
            route = plan(arms, items[order[0]])
            obs = yield from self.transfer(obs, route)
            self.mark("finish_hold")
            return
        support = items[order[0]]
        floor = TABLE + support.height
        for idx, key in enumerate(order[1:]):
            visible = obs["vision"]["cam_head"]["color"]
            source = items[key] if idx == 0 else remeasure(visible, items[key])
            pending = [items[k] for k in order[idx + 2 :]]
            route, relay = select_route(arms, source, support, floor, pending)
            if relay:
                self.mark(
                    "propose_handoff",
                    xy=list(relay.expected.xy),
                    next_arm=relay.proposed.arm.side,
                )
                # Transfer to bare table. The next grasp must be measured,
                # never dispatched from its predicted destination.
                obs = yield from self.transfer(obs, route)
                self.sample(obs)
                fresh = obs["vision"]["cam_head"]["color"]
                source = remeasure(fresh, relay.expected, limit=0.032)
                layer = floor - support.height
                updated = remeasure(fresh, support, layer)
                if abs(updated.height - support.height) > 0.005:
                    self.mark("height_update", old=floor, new=layer + updated.height)
                support = updated
                floor = layer + updated.height
                self.mark(
                    "handoff",
                    measurement=source.dump(),
                    support=support.dump(),
                    error=math.dist(source.xy, relay.expected.xy),
                )
                route = plan([relay.proposed.arm], source, support, floor)
            obs = yield from self.transfer(obs, route, support)
            floor = self.last_landing.floor
            self.sample(obs)
            # At the next grasp, only the previous placement can serve as the
            # new landing surface. Require a unique match at its observed height.
            from dataclasses import replace

            top = remeasure(
                obs["vision"]["cam_head"]["color"],
                replace(source, xy=self.last_landing.xy),
                base=floor,
                limit=0.040,
            )
            delta = math.dist(top.xy, self.last_landing.xy)
            self.mark("placement", measurement=top.dump(), error=delta)
            if delta > min(source.width, support.width) * 0.46:
                raise Blocked("Placement has inadequate measured overlap")
            support = top
            floor += top.height
        self.mark("finish_stack")

    def step(self, obs):
        if self.terminal:
            raise RuntimeError("No steps after end of episode")
        started = monotonic_ns()
        state = obs["state"]
        text = obs["instruction"]
        self.notes = []
        previous = self.phase
        action = None
        try:
            if not isinstance(text, str) or not text.strip():
                raise Blocked("Missing instruction")
            if self.stream is None:
                self.instruction = text
                self.stream = self.run(obs)
                action = next(self.stream)
            elif text != self.instruction:
                raise Blocked("Instruction changed")
            else:
                action = self.stream.send(obs)
        except StopIteration:
            self.terminal = "finished"
        except Blocked as exc:
            self.terminal = "stopped"
            self.mark("reason", reason=str(exc))
        decided = monotonic_ns()
        if previous != self.phase or self.terminal or self.notes:
            self.sample(obs)
        digests = {
            k: sha256(np.ascontiguousarray(v["color"])).hexdigest()
            for k, v in obs["vision"].items()
        }
        row = dict(
            tick=self.t,
            started=started,
            decided=decided,
            phase=self.phase,
            instruction=text,
            images=digests,
            saved=self.t in self.snapshots,
            state=state,
            events=self.notes,
            action=action,
            terminal=self.terminal,
            done=monotonic_ns(),
        )
        self.record(row)
        self.t += 1
        return action

    def record(self, row):
        with (self.folder / "policy.jsonl").open("a", encoding="utf8") as f:
            f.write(
                json.dumps(
                    row,
                    ensure_ascii=False,
                    separators=(",", ":"),
                    allow_nan=False,
                    default=serial,
                )
                + "\n"
            )
        if self.notes or self.t % 25 == 0:
            print(
                self.folder.name,
                self.t,
                self.phase,
                [e.get("reason") or e["event"] for e in self.notes],
                flush=True,
            )
