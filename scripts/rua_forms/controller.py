"""Recheck visible membership, body shape and wrist motion using live observations."""

import re
from time import monotonic_ns

from rua_dojo.arm import Blocked
from rua_inhand.witness import aperture
from rua_revision.checkpoint import profile
from rua_steady.controller import Controller as Steady
from rua_surface.controller import frame
from rua_surface.menu import checked, NUMBERS
from rua_survey import stereo
from . import menu, ridge, shape


def all_candidates(items, words):
    """Do not turn a question about a subset or an order into an unordered set."""
    counts = re.findall(r"\b(?:one|two|three|four|five|\d+)\b", words.lower())
    if (
        len(counts) != 1
        or NUMBERS.get(counts[0]) != len(items)
        or not 2 <= len(items) <= 4
        or re.search(
            r"\b(?:except|without|not|ignore|or|instead|avoid|skip|only|leave|then|"
            r"on|over|under|onto|and|next|between|base|start|finish|cm|mm|times)\b",
            words.lower(),
        )
    ):
        raise Blocked("No unique unordered cardinality")
    return checked("U" + "".join(items), items, words, "S")


class Controller(Steady):
    def __init__(self, *args, detail=menu.detail, grouping=menu.grouping, **kwargs):
        super().__init__(*args, **kwargs)
        self.detail = detail
        self.grouping = grouping
        self.body = None
        self.textured = None

    def program(self, rgb, items):
        try:
            return super().program(rgb, items)
        except Blocked as exc:
            if self.choice != "S" or str(exc) != "Model abstained":
                raise
        proposed = all_candidates(items, self.instruction)
        reply = self.grouping(rgb, items, self.instruction, profile(self.release))
        self.mark("grouping", response=reply)
        if reply["text"] != "YES":
            raise Blocked("Set membership was not confirmed")
        return proposed

    def locate(self, obs, arms):
        item, view = super().locate(obs, arms)
        rgb = frame(obs)
        parts = shape.split(rgb, item)
        if parts:
            self.mark("subregions", surfaces={k: v.dump() for k, v in parts.items()})
            reply = self.detail(rgb, parts, self.instruction, profile(self.release))
            self.mark("detail", response=reply)
            if reply["text"] not in parts:
                raise Blocked("Ambiguous material selection")
            item = parts[reply["text"]]
        self.body = shape.silhouette(item)
        if self.body is not None:
            self.mark("profile", body=vars(self.body))
        return item, view

    def measure_pair(self, obs, target, view):
        if self.body is None:
            return (yield from super().measure_pair(obs, target, view))
        arm, frames = view.arm, []
        for mark, q in zip(("scan_left", "scan_right"), view.joints, strict=True):
            obs = yield from self.drive(obs, arm, mark, q, 1.0, dwell=3)
            self.sample(obs)
            frames.append(obs)
        t0 = monotonic_ns()
        cloud = stereo.survey(*frames, arm.side, view.target)
        self.mark("stereo", elapsed_ms=(monotonic_ns() - t0) / 1e6, **cloud.stats())
        t0 = monotonic_ns()
        proof = shape.corroborate(cloud, target, self.body)
        self.mark("corroboration", **proof)
        move = shape.reach(cloud, self.body, proof, arm, arm.measured(obs["state"])[0])
        self.mark(
            "pinch",
            elapsed_ms=(monotonic_ns() - t0) / 1e6,
            side=arm.side,
            observations=proof,
            candidates=1,
            piece=vars(move.pose),
            pick=vars(move.approach),
            high=move.high,
            opened=move.opened,
            closed=move.closed,
        )
        return obs, move

    def relocate(self, obs, route, support=None):
        if self.choice != "S" or route.place is None:
            return (yield from super().relocate(obs, route, support))
        self.textured, self.edge = route, None
        try:
            return (yield from super().relocate(obs, route, support))
        finally:
            self.textured = None

    def inspect_surface(self, obs, stage):
        self.sample(obs)
        line, error = ridge.read(obs, self.textured)
        status = ridge.risk(line, error, self.edge)
        self.mark(
            "ridge",
            stage=stage,
            side=self.textured.arm.side,
            edge=vars(line) if line else None,
            error=error,
            status=status,
        )
        if status != "steady":
            raise Blocked("Unverified edge relative to gripper")
        self.edge = line

    def straight(self, obs, arm, phase, goal, z, grip, **kwargs):
        if self.textured is not None and phase in ("lift", "deposit"):
            self.inspect_surface(obs, "closed" if phase == "lift" else "before_descent")
        if self.body is not None and phase == "lift":
            self.sample(obs)
            width = aperture(obs["state"], arm.side)
            self.mark("closure", measured=width, requested=grip)
            if not grip - 0.08 <= width <= min(0.95, grip + 0.30):
                raise Blocked("Closure incompatible with measured profile")
        return (yield from super().straight(obs, arm, phase, goal, z, grip, **kwargs))

    def drive(self, obs, arm, phase, target, grip, **kwargs):
        if self.textured is not None and phase == "carry":
            self.inspect_surface(obs, "raised")
        return (yield from super().drive(obs, arm, phase, target, grip, **kwargs))
