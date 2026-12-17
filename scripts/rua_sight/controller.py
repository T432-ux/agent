"""Watch the contact while it is moving, then independently remeasure at rest."""

from time import monotonic_ns

import numpy as np
from rua_dojo.arm import Blocked, TABLE, controls, stride
from rua_glide.route import HIGH, aside
from rua_steer.controller import Controller as Base
from rua_steer.route import LOW, target, tail
from rua_steer.edges import lateral
from rua_sight.contact import compare, prior
from rua_sight.adapt import Response, update, progress, stage


class Controller(Base):
    mode = "bend"
    cadence = 4

    def measure(self, obs, reference):
        self.current = super().measure(obs, reference)
        return self.current

    def mark(self, event, **fields):
        super().mark(event, **fields)
        if event == "propose":
            self.proposal = fields

    def picture(self, obs):
        return obs["vision"]["cam_head"]["color"]

    def contact(self, obs, sweep):
        arm, points, g = sweep.arm, sweep.points, sweep.grip
        first = points[0]
        high = target(arm, first[:2], HIGH, first[2], sweep.roll)
        obs = yield from self.drive(obs, arm, "above", high, g, dwell=2)
        obs = yield from self.position(obs, arm, "lower", first[:2], LOW, first[2], g)
        self.phase = "slide"
        previous = first
        command = Response()
        adjustment = 0.0
        for i, nxt in enumerate(points[1:]):
            q, xyz = arm.measured(obs["state"])
            if (
                np.linalg.norm(xyz[:2] - previous[:2]) > 0.016
                or abs(xyz[2] - TABLE - LOW) > 0.008
            ):
                raise Blocked("Contact path lost tracking")
            if "trim" not in self.proposal and i >= 6 and (i - 6) % self.cadence == 0:
                begin = monotonic_ns()
                center, orient, heading = prior(obs["state"], self.proposal, i)
                watch = compare(
                    self.picture(obs), self.current, center, orient, heading
                )
                mode = stage(self.proposal, i, self.mode)
                command = update(command, watch, mode, len(points) - 1 - i)
                self.mark(
                    "watch",
                    index=i,
                    contact=watch,
                    offset_mm=adjustment,
                    aim_mm=command.target_mm,
                    leave=command.release,
                    elapsed_ms=(monotonic_ns() - begin) / 1e6,
                )
                if command.release:
                    break
            adjustment = progress(adjustment, command.target_mm)
            xy = nxt[:2] + adjustment * 0.001 * lateral(nxt[2])
            if np.any(abs(xy) > [0.548, 0.305]):
                raise Blocked("Contact would leave the visible work area")
            goal = target(arm, xy, LOW, nxt[2], q[-1])
            step = stride(q, goal, 0.109)
            if arm.clearance(step, 0.044) < 0.0007:
                raise Blocked("Contact would cross table")
            obs = yield controls(obs["state"], arm.side, step, g)
            previous = np.r_[xy, nxt[2]]
        if not command.release:
            obs = yield from self.position(
                obs, arm, "settle", previous[:2], LOW, previous[2], g
            )
        off = tail(previous[:2], previous[2])
        obs = yield from self.position(obs, arm, "separate", off, LOW, previous[2], g)
        obs = yield from self.position(obs, arm, "rise", off, HIGH, previous[2], g)
        return (yield from self.drive(obs, arm, "reveal", aside(arm), g, dwell=3))
