"""Resolve ambiguous wrist and support images with independent measurements."""

from time import monotonic_ns
from rua_anchor.controller import hold
from rua_dojo.arm import Blocked
from rua_forms import ridge
from rua_layout import board
from rua_surface.controller import frame
from . import edges, material, rims


class Feedback:
    def attached(self, obs, stage):
        near = self.near_view
        leg = self.textured
        stable = material.review(near, obs, leg)
        reference = material.review(near, self.high_view, leg)
        valid = stable["steady"] and not reference["steady"]
        self.mark(
            "material", stage=stage, observed=stable, control=reference, valid=valid
        )
        return valid

    def inspect_surface(self, obs, stage):
        self.sample(obs)
        leg = self.textured
        line, error = ridge.read(obs, leg)
        status = ridge.risk(line, error, self.edge)
        if status in ("missing", "shift"):
            wide = edges.additional(obs, leg)
            self.mark(
                "alternate_edge",
                stage=stage,
                original=vars(line) if line else None,
                issue=status,
                wide=vars(wide) if wide else None,
            )
            if wide is not None:
                line = wide
                status = ridge.risk(line, error, self.edge)
            if (
                stage != "closed"
                and status in ("missing", "shift")
                and self.attached(obs, stage)
            ):
                status = "texture"
        self.mark(
            "ridge",
            stage=stage,
            side=leg.arm.side,
            edge=vars(line) if line else None,
            error=error,
            status=status,
        )
        if status not in ("steady", "texture"):
            raise Blocked("Unverified object relative to gripper")
        if stage == "closed":
            self.near_view = obs
        if status == "steady":
            self.edge = line

    def reobserve(self, obs, seen, expected, stage, turn):
        consecutive = 0
        for attempt in range(5):
            self.sample(obs)
            started = monotonic_ns()
            try:
                pieces = board.verify(frame(obs), seen, expected)
            except Blocked as exc:
                if str(exc) != "Cannot reidentify a physical pad":
                    raise
                try:
                    pieces, evidence = rims.restore(frame(obs), seen, expected)
                except Blocked as problem:
                    if "disagrees" in str(problem):
                        raise
                    self.mark("incomplete", detail=str(problem))
                    pieces = None
                else:
                    self.mark("support_arcs", stage=stage, turn=turn, **evidence)
            else:
                if attempt == 0:
                    consecutive = 1
            consecutive = consecutive + 1 if pieces is not None else 0
            if consecutive >= 2:
                self.mark(
                    "occupancy",
                    turn=turn,
                    stage=stage,
                    locations=expected,
                    observed=[p.dump() for p in pieces],
                    elapsed_ms=(monotonic_ns() - started) / 1e6,
                    extra=attempt,
                )
                return obs, pieces
            if attempt < 4:
                self.mark(
                    "reobserve",
                    turn=turn,
                    stage=stage,
                    attempt=attempt,
                    matched=consecutive,
                )
                self.phase = "reobserve"
                obs = yield hold(obs["state"])
        raise Blocked("No stable pad identification after waiting")
