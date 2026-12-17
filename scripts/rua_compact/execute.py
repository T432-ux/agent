"""Execute a small set of transfers with public cameras, encoder checks and no task keys."""

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
import math
from time import monotonic_ns

import numpy as np

from choose import choose
from sensing import deposition_evidence, measure
from servo import MotionStop, Refusal, Servo, plan
from simulator import BudgetStop

WAIT_STEP = 50_000_000
IDLE = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -1.0]


def rebind(selected, current, *, receiving=False):
    """Only use a new frame's coordinates after an unambiguous measurement match."""
    matches = [
        k
        for k, p in current.patches.items()
        if np.linalg.norm(p.xy - selected.xy) < 0.008
        and abs(p.top - selected.top) < 0.005
        and abs(p.width - selected.width) < 0.008
        and abs(p.length - selected.length) < 0.012
        # Never pinch a cropped object. A visible subarea of a broad receiver
        # can still admit a deposit if its boundary and geometry did not change.
        and (
            not selected.clipped
            and not p.clipped
            or receiving
            and selected.clipped
            and p.clipped
            and max(abs(a - b) for a, b in zip(selected.box, p.box, strict=True)) <= 6
        )
    ]
    if len(matches) != 1:
        raise Refusal("The selected surface changed or was occluded")
    return matches[0]


def allocate(route, position, count):
    """Use opposite halves of an observed receiving area when there are two transfers."""
    if count == 1:
        return route
    if count != 2 or position not in (0, 1):
        raise Refusal("Invalid deposit group")
    dest = route.destination
    axis = np.array([math.cos(dest.yaw), math.sin(dest.yaw)])
    # If the selected patch is roughly square, the detector defaults to yaw zero.
    half = (dest.width if dest.length < 1.12 * dest.width else dest.length) / 2
    offset = min(0.036, half * 0.43)
    if half - offset < route.source.width / 2 + 0.005:
        raise Refusal("Insufficient space for two deposits")
    targets = list(route.waypoints)
    for idx in range(1, len(targets)):
        target = targets[idx].copy()
        target[:2] += axis * offset * (2 * position - 1)
        if np.max(np.abs(target[:2])) > 0.40:
            raise Refusal("Placement leaves workspace")
        targets[idx] = target
    return replace(route, waypoints=tuple(targets))


def clearance(view, route):
    """Slide along a long face to clear tall neighbours on vertical approach.

    Only use the visible depth above the intended pinch. The Panda fingers
    extend down from the broad palm. Its swept area is approximated in the
    two in-plane axes. Ignore the grasped surface (<= 23 mm above grasp_z).
    This is a local visibility check, not a collision-free path guarantee.
    """
    source = route.source
    points = view.frame.points().reshape(-1, 3)
    high = points[
        (points[:, 2] > route.grasp_z + 0.037) & (points[:, 2] < view.table + 0.24)
    ]
    axis = np.array([math.cos(source.yaw), math.sin(source.yaw)])
    local = high[:, :2] - source.xy
    along = local @ axis
    across = local @ np.array([-axis[1], axis[0]])
    near = along[np.abs(across) < 0.10]
    initial_gap = np.min(np.abs(near), initial=1.0)
    slide = 0.0
    if initial_gap < 0.023:
        # 8 mm half-pad, 4 mm edge allowance. Do not move off-centre
        # on round or nearly square objects with uncertain side support.
        room = min(0.026, source.length / 2 - 0.012)
        if room < 0.004 or source.length < 1.40 * source.width:
            raise Refusal("Insufficient observed clearance for the palm")
        shifts = [
            s * mm / 1000
            for mm in range(4, 27, 2)
            for s in (1, -1)
            if mm / 1000 <= room
        ]
        good = [x for x in shifts if np.min(np.abs(near - x)) >= 0.029]
        if not good:
            raise Refusal("No supported offset clears the palm")
        slide = good[0]
    offset = np.r_[axis * slide, 0.0]
    if any(
        np.max(np.abs(xy + offset[:2])) > 0.40
        for xy in [source.xy, *(p[:2] for p in route.waypoints)]
    ):
        raise Refusal("Offset leaves workspace")
    return offset


class PalmServo(Servo):
    """Offset the hand, keeping the selected object's route and validation centred."""

    def __init__(self, state, advance, photo, offset):
        super().__init__(state, advance, photo)
        self.offset = offset

    def drive(self, target, yaw, close, phase, **kwargs):
        # Restore the actual home pose. Otherwise shift the wrist both
        # during inspection and release so the before/after views agree.
        if phase != "clear":
            target = target + self.offset
        return super().drive(target, yaw, close, phase, **kwargs)


def needs_wrist(check):
    """Only missing coverage can trigger another view, never contrary evidence."""
    return (
        "source_footprint_pixels" in check
        and check["source_footprint_pixels"] < 20
        and check["matched_wrist_cells"] >= 40
        and check["raised_cells"] >= 14
    )


def execute(instruction, profile, mode, state, photo, advance):
    # Camera and simulator callbacks stay on this thread. The background worker
    # receives only two simultaneous exposures and the user's sentence.
    begin = monotonic_ns()
    original = measure(photo("look"), 1)
    close = photo("detail")
    when = monotonic_ns()
    intervals = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        work = pool.submit(choose, original, close, instruction, profile, mode)
        while not work.done():
            remaining = (when + (len(intervals) + 1) * WAIT_STEP - monotonic_ns()) / 1e9
            if remaining > 0 and wait([work], timeout=remaining).done:
                break
            if work.done():
                break
            start = monotonic_ns()
            advance(IDLE, "infer")
            intervals.append([start, monotonic_ns()])
        choice, requests = work.result()
    answer = monotonic_ns()
    actions = []
    status = "abstained"
    reason = None
    if choice:
        target = original.patches[choice[-1]]
        for index, item in enumerate(choice[:-1]):
            source = original.patches[item]
            t = monotonic_ns()
            current = measure(photo("recheck"), 2 * index + 2)
            step = current.frame.step
            rec = dict(
                source=item,
                receiver=choice[-1],
                camera=t,
                before=current.describe(),
                step=step,
                marks=[],
                dispatched=None,
                after=None,
                evidence=None,
            )
            actions.append(rec)
            try:
                pick = rebind(source, current)
                tray = rebind(target, current, receiving=True)
                rec["refs"] = [pick, tray]
                path = plan(
                    current, dict(source_ref=pick, target_ref=tray, relation="inside")
                )
                route = allocate(path, index, len(choice) - 1)
                offset = clearance(current, route)
                rec["offset_m"] = offset.tolist()
                servo = PalmServo(state, advance, photo, offset)
                rec["marks"] = servo.marks
                rec["dispatched"] = monotonic_ns()
                servo.run(route)
                final = measure(photo("after"), 2 * index + 3)
                rec["after"] = final.describe()
                check = deposition_evidence(
                    current,
                    final,
                    route.source,
                    route.destination,
                    servo.empty,
                    servo.wrist,
                )
                if needs_wrist(check):
                    rec["overhead"] = check
                    alternate = photo("source_wrist")
                    if alternate.step != final.frame.step:
                        raise ValueError(
                            "The verification exposures must be simultaneous"
                        )
                    check = deposition_evidence(
                        current,
                        replace(final, frame=alternate),
                        route.source,
                        route.destination,
                        servo.empty,
                        servo.wrist,
                    )
                rec["evidence"] = check
                if not check["supported"]:
                    status = "unconfirmed"
                    break
                status = "verified"
            except (Refusal, MotionStop, BudgetStop) as exc:
                status = type(exc).__name__
                reason = str(exc)
                break
    return dict(
        instruction=instruction,
        begin=begin,
        initial=original.describe(),
        submitted=when,
        holds=intervals,
        answer=answer,
        requests=requests,
        choice=choice,
        actions=actions,
        status=status,
        reason=reason,
        end=monotonic_ns(),
    )
