"""Use the same grasp and place primitives, targeting one re-measured opening."""

from dataclasses import replace
import math

import numpy as np

from execute import clearance
from sensing import deposition_evidence, measure
from servo import Servo, MotionStop, Refusal, plan
from rua_pockets.regions import bounds, orientation, height_change, slots


def inspect(view, source, target, state, photo, advance, log):
    route = plan(view, dict(source_ref=source, target_ref=target, relation="inside"))
    if np.linalg.norm(clearance(view, route)) > 1e-6:
        raise Refusal("Need a centered vertical grasp")
    body = bounds(view, route.destination)
    pose = np.r_[body.center, body.table + 0.4]
    arm = Servo(state, advance, photo)
    home = arm.feedback[:3].copy()
    log.update(bounds=vars(body), marks=arm.marks)
    arm.drive(pose, 0.0, False, "survey_wrist", tolerance=0.006, sustain=2)
    f = photo("empty_wrist")
    areas = slots(f, body)
    log["offered"] = {k: v.dump() for k, v in areas.items()}
    return route, body, home, pose, f, areas


def revalidate(old, fresh):
    matches = [
        x
        for x in fresh.values()
        if x.step > old.step
        and math.dist(x.center, old.center) < 0.008
        and abs(old.length - x.length) < 0.012
        and abs(old.width - x.width) < 0.012
        and abs(old.wall - x.wall) < 0.012
        and abs(old.floor - x.floor) < 0.01
    ]
    if len(matches) != 1:
        raise Refusal("Missing or ambiguous compartment after selection")
    return matches[0]


def target_route(original, body, pocket, align):
    """Keep the gripper above the rim. Turn the held item to fit the opening."""
    source = original.source
    yaw = orientation(source, pocket) if align else source.yaw
    if max(abs(v) for v in pocket.center) > 0.434:
        raise Refusal("Opening outside the inspection workspace")
    height = max(
        original.waypoints[0][2], pocket.wall + original.grasp_z - body.table + 0.052
    )
    end = max(pocket.floor + original.grasp_z - body.table + 0.024, body.top + 0.019)
    if height < end + 0.016 or height > body.table + 0.425:
        raise Refusal("Insufficient overhead clearance")
    waypoints = (
        np.r_[source.xy, height],
        np.r_[pocket.center, height],
        np.r_[pocket.center, end],
    )
    return replace(original, waypoints=waypoints), yaw


class Place(Servo):
    def __init__(self, state, advance, photo, home, pose, yaw):
        super().__init__(state, advance, photo)
        self.home, self.pose, self.yaw = home, pose, yaw

    def drive(self, target, yaw, close, phase, **kw):
        if phase in ("inspect", "withdraw"):
            target, yaw = self.pose, 0.0
        elif phase in ("waypoint_2", "waypoint_3", "open"):
            yaw = self.yaw
        elif phase == "clear":
            target = self.home
        return super().drive(target, yaw, close, phase, **kw)


def deliver(before, scanning, tag, align, state, photo, advance, log):
    original, body, home, pose, f, areas = scanning
    if tag not in areas:
        raise Refusal("Unobserved compartment")
    live = photo("empty_wrist")
    if live.step <= f.step:
        raise Refusal("Missing fresh exposure")
    refreshed = slots(live, body)
    pocket = revalidate(areas[tag], refreshed)
    log.update(selected=tag, rebound=pocket.dump())
    route, yaw = target_route(original, body, pocket, align)
    arm = Place(state, advance, photo, home, pose, yaw)
    log.update(transfer=arm.marks, orientation=yaw)
    arm.run(route)
    after = measure(photo("after"), 3)
    check = deposition_evidence(
        before, after, route.source, route.destination, arm.empty, arm.wrist
    )
    changes = {
        k: height_change(live, arm.wrist, v, body.table) for k, v in refreshed.items()
    }
    positive = [k for k, r in changes.items() if r["present"]]
    target = next(k for k, v in refreshed.items() if v is pocket)
    ok = check.get("source_cleared", False) and positive == [target]
    log.update(previous=check, expected=target, changes=changes, placed=ok)
    if not ok:
        raise MotionStop("Cannot establish transfer into the selected compartment")
