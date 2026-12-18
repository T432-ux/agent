"""Reject inconsistent candidates before descent. Require a clear landing view."""

from math import dist
import numpy as np

from rua_dojo.arm import Blocked
from rua_margins.controller import Controller as Margins
from rua_sense.solids import references, exterior
from rua_surface.controller import frame
from rua_surface.outline import detect
from rua_surface.tracking import fresh
from rua_survey.selection import support as appearance
from rua_vantage.visibility import expose, clearance, path_clear

from .check import measure


def coherent_alternative(rgb, items):
    # A nearby distractor can spoil the background fit around a real block.
    # Reconsider such proposals only for an inconsistent mixed-size set.
    if len(items) < 3:
        return None
    scale = references(list(items.values()))
    if not scale or all(abs(p.width - scale) < 0.16 * scale for p in items.values()):
        return None
    try:
        candidates = detect(rgb)
        _, response = appearance(rgb)
    except Blocked:
        return None
    matched = []
    for p in candidates.values():
        if p.residual > 0.21 or abs(p.width - scale) > 0.055 * scale:
            continue
        context = exterior(rgb, response, p)
        if not context["clear"] and (
            context["table"] < 0.70 or context["deviation"] > 53
        ):
            continue
        if any(dist(p.xy, q.xy) < scale for q in matched):
            return None
        matched.append(p)
    if not 3 <= len(matched) <= 6:
        return None
    if any(
        not any(dist(p.xy, q.xy) < 0.006 for q in matched)
        for p in items.values()
        if abs(p.width - scale) < 0.055 * scale and p.residual <= 0.20
    ):
        return None
    return {chr(i + 65): p for i, p in enumerate(sorted(matched, key=lambda p: p.xy))}


class Controller(Margins):
    def program(self, rgb, items):
        if self.choice == "S":
            replacement = coherent_alternative(rgb, items)
            if replacement:
                self.mark(
                    "reconsider_shapes",
                    surfaces={k: p.dump() for k, p in replacement.items()},
                )
                # Parent executes against this same inventory. The model sees
                # the updated image and must choose the members itself.
                items.clear()
                items.update(replacement)
        return super().program(rgb, items)

    def straight(self, obs, arm, phase, goal, z, grip, **kwargs):
        if phase == "lower" and self.choice == "S":
            leg = self.textured
            if leg is None or leg.arm is not arm or goal is not leg.pick:
                raise Blocked("No measured approach")
            self.sample(obs)
            proof = measure(obs, leg)
            self.mark("precontact", side=arm.side, **proof)
            if not proof["confirmed"]:
                raise Blocked("Wrist silhouette does not verify intended grasp")
        return (yield from super().straight(obs, arm, phase, goal, z, grip, **kwargs))

    def observe(self, obs, arm, support, plane, grip):
        start = self.t
        try:
            return (yield from super().observe(obs, arm, support, plane, grip))
        except Blocked as exc:
            # Only before any movement. Never resume from a stale observation.
            if (
                str(exc) != "Landing surface occluded"
                or self.t != start
                or self.choice != "S"
                or self.textured is None
            ):
                raise
        leg = self.textured
        floor = plane + support.height
        q, _ = arm.measured(obs["state"])
        view = expose(arm, q, support, floor)
        top = leg.place.at(arm, leg.top)
        if not path_clear(arm, view.joints, top, floor) or not np.isfinite(view.gap):
            raise Blocked("No raised route after observing support")
        self.inspect_surface(obs, "before_reveal")
        self.mark("second_view", side=arm.side, gap=view.gap, travel=view.travel)
        now = yield from self.drive(
            obs, arm, "expose", view.joints, grip, dwell=2, rate=0.075
        )
        self.inspect_surface(now, "after_reveal")
        actual, _ = arm.measured(now["state"])
        if clearance(arm, actual, support, floor) < 0.004 or not path_clear(
            arm, actual, top, floor
        ):
            raise Blocked("Insufficient observed approach clearance")
        current = fresh(frame(now), support, plane)
        if dist(current.xy, support.xy) > 0.008 or current.residual >= 0.43:
            raise Blocked("No stable support after additional observation")
        self.mark("visible_again", surface=current.dump())
        return now, current
