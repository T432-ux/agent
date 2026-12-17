"""Use a moving wrist as a stereo pair after a language-grounded selection."""

from time import monotonic_ns
from types import SimpleNamespace

from rua_dojo.arm import Arm, Blocked, SIDES
from rua_glide.route import aside
from rua_revision.checkpoint import profile
from rua_surface.controller import Controller as Surface, frame
from rua_surface.motion import check
from . import pinch, selection, stereo, views


def witness(before, close, now, side, move):
    # Observe a conservative central patch of the opposed faces, regardless
    # of the outer shape. A close command alone is not evidence of a lift.
    p = move.pose
    patch = SimpleNamespace(
        xy=p.xy, yaw=p.normal, width=min(0.024, 0.69 * p.width), height=p.height
    )
    return check(before, close, now, side, patch, move.approach)


class Controller(Surface):
    def __init__(self, *args, identify=selection.identify, **kwargs):
        super().__init__(*args, **kwargs)
        self.identify = identify

    def locate(self, obs, arms):
        rgb = frame(obs)
        regions = selection.regions(rgb)
        self.mark("regions", surfaces={k: v.dump() for k, v in regions.items()})
        reply = self.identify(rgb, regions, self.instruction, profile(self.release))
        self.mark("decision", response=reply)
        key = reply["text"]
        if key == "X":
            raise Blocked("Model abstained")
        if not isinstance(key, str) or key not in regions:
            raise Blocked("Unknown region")
        target = regions[key]
        view = views.plan(arms, target.target)
        self.mark("baseline", tag=key, **view.dump())
        return target, view

    def measure_pair(self, obs, target, view):
        arm = view.arm
        frames = []
        for mark, q in zip(("scan_left", "scan_right"), view.joints, strict=True):
            obs = yield from self.drive(obs, arm, mark, q, 1.0, dwell=3)
            self.sample(obs)
            frames.append(obs)
        t0 = monotonic_ns()
        cloud = stereo.survey(*frames, arm.side, view.target)
        self.mark("stereo", elapsed_ms=(monotonic_ns() - t0) / 1e6, **cloud.stats())
        t0 = monotonic_ns()
        candidates, info = pinch.proposals(cloud, target)
        move = pinch.plan(arm, arm.measured(obs["state"])[0], candidates)
        self.mark(
            "pinch",
            elapsed_ms=(monotonic_ns() - t0) / 1e6,
            side=arm.side,
            observations=info,
            candidates=len(candidates),
            piece=vars(move.pose),
            pick=vars(move.approach),
            high=move.high,
            opened=move.opened,
            closed=move.closed,
        )
        return obs, move

    def raise_part(self, obs, arm, move):
        pick, high, grip = move.approach, move.high, move.closed
        top = pick.at(arm, high)
        above = yield from self.drive(obs, arm, "approach", top, move.opened, dwell=2)
        obs = yield from self.straight(above, arm, "lower", pick, pick.low, move.opened)
        closed = yield from self.drive(
            obs, arm, "close", pick.at(arm, pick.low), grip, dwell=5, close=True
        )
        obs = yield from self.straight(closed, arm, "lift", pick, high, grip, dwell=3)
        proof = witness(above, closed, obs, arm.side, move)
        self.mark("lift", proof=proof, elevated=True, seen=proof["held"])
        if not proof["held"]:
            raise Blocked("No matched movement in the wrist image")
        obs = yield from self.drive(obs, arm, "hold", top, grip, dwell=7)
        stable = witness(above, closed, obs, arm.side, move)
        self.mark("held", proof=stable)
        if not stable["held"] or stable["height"] < 0.100:
            raise Blocked("No sustained lift")
        self.mark("finish_hold")

    def handle(self, obs):
        if self.choice != "H":
            yield from super().handle(obs)
            return
        arms = [Arm.observe(k, obs["state"]) for k in SIDES]
        self.mark(
            "survey",
            mounts={a.side: dict(home=a.home, base=a.base, yaw=a.yaw) for a in arms},
        )
        for arm in arms:
            obs = yield from self.drive(obs, arm, "park", aside(arm), 1.0, dwell=2)
        self.sample(obs)
        try:
            target, view = self.locate(obs, arms)
        except Blocked:
            yield from self.home(obs, arms)
            raise
        obs, move = yield from self.measure_pair(obs, target, view)
        yield from self.raise_part(obs, view.arm, move)
