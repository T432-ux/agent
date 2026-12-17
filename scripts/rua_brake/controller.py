"""Stop a small adjustment in time. Remeasure once the fingers have moved away."""

from time import monotonic_ns
import numpy as np

from rua_dojo.arm import Blocked, TABLE, controls, stride
from rua_glide.route import HIGH, aside
from rua_steer.route import LOW, target, tail
from rua_steer.controller import Controller as Base
from rua_sight.contact import compare
from .rule import adjusted, may_return, qualifies

OPTIONS = ("original", "fixed", "image", "combined")


class Controller(Base):
    mode = "image"

    def picture(self, obs):
        return obs["vision"]["cam_head"]["color"]

    def measure(self, obs, reference):
        self.current = super().measure(obs, reference)
        return self.current

    def mark(self, event, **fields):
        super().mark(event, **fields)
        if event == "propose":
            self.trim = fields.get("trim")

    def contact(self, obs, sweep):
        if self.mode not in OPTIONS:
            raise Blocked("Unknown small-motion policy")
        if not self.trim or self.mode == "original":
            return (yield from super().contact(obs, sweep))
        margin = 0.0035 if self.mode in ("fixed", "combined") else 0.0
        camera = self.mode in ("image", "combined")
        path, changed = adjusted(sweep, margin)
        arm, g = sweep.arm, sweep.grip
        first, last = path[0], path[-1]
        self.mark(
            "trim_path",
            policy=self.mode,
            length=len(path) - 1,
            margin=margin if changed else 0.0,
            end=last,
        )
        high = target(arm, first[:2], HIGH, first[2], sweep.roll)
        obs = yield from self.drive(obs, arm, "above", high, g, dwell=2)
        obs = yield from self.position(obs, arm, "lower", first[:2], LOW, first[2], g)
        self.phase = "slide"
        previous = first
        release = False
        for index, nxt in enumerate(path[1:]):
            q, xyz = arm.measured(obs["state"])
            if (
                np.linalg.norm(xyz[:2] - previous[:2]) > 0.016
                or abs(xyz[2] - TABLE - LOW) > 0.008
            ):
                raise Blocked("Contact path lost tracking")
            if camera and index >= 4:
                rgb = self.picture(obs)
                start = monotonic_ns()
                watch = compare(rgb, self.current, sweep.held, sweep.yaw, last[2])
                left = float(last[2] - previous[2])
                proposed = qualifies(watch, left)
                release = proposed and may_return(arm, previous, q)
                self.mark(
                    "trim_watch",
                    index=index,
                    angle_left=left,
                    reading=watch,
                    proposed=proposed,
                    release=release,
                    elapsed_ms=(monotonic_ns() - start) / 1e6,
                )
                if release:
                    break
            goal = target(arm, nxt[:2], LOW, nxt[2], q[-1])
            command = stride(q, goal, 0.109)
            if arm.clearance(command, 0.044) < 0.0007:
                raise Blocked("Contact would cross table")
            obs = yield controls(obs["state"], arm.side, command, g)
            previous = nxt
        if not release:
            obs = yield from self.position(
                obs, arm, "settle", previous[:2], LOW, previous[2], g
            )
        off = tail(previous[:2], previous[2])
        obs = yield from self.position(obs, arm, "separate", off, LOW, previous[2], g)
        obs = yield from self.position(obs, arm, "rise", off, HIGH, previous[2], g)
        return (yield from self.drive(obs, arm, "reveal", aside(arm), g, dwell=3))
