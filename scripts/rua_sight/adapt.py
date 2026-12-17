"""A partial view may adjust the contact. Only a new clear view can close the task."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Response:
    target_mm: float = 0.0
    release: bool = False
    evidence: int = 0


def stage(plan, index, mode):
    """Only recenter while turning against an external face.

    The midpoint can also be inside a recess. A lateral correction there
    can run one of the fingers into an adjacent part of the outline.
    """
    if mode not in ("outer", "bend"):
        return mode
    if "trim" in plan:
        return "record"
    plane = plan["planes"][0 if plan["forward"] else 1]
    if plane >= 0:
        return "record"
    if mode == "bend":
        path = plan["path"]
        end = min(index + 12, len(path) - 1)
        if abs(path[end][2] - path[index][2]) <= 0.2:
            return "record"
    return "adjust"


def update(last, vision, mode, left):
    if last.release:
        raise ValueError("Already left the surface")
    if mode not in ("record", "adjust", "withdraw"):
        raise ValueError("Unknown response")
    strong = (
        vision["status"] == "seen"
        and vision["gain"] >= 0.035
        and abs(vision["cross_mm"]) >= 4.0
        and vision["covered"] >= 0.83 * vision["colour"]
    )
    count = 0
    if strong:
        error = vision["cross_mm"]
        count = 1 if error > 0 else -1
        if last.evidence * count > 0:
            count += last.evidence
    target = last.target_mm
    leave = False
    if mode != "record" and left >= 3:
        if vision["status"] == "lost" and vision["colour"] >= 0.32 * vision["area"]:
            leave = True
        elif strong and mode == "withdraw" and abs(error) >= 8.0:
            leave = True
        elif strong and mode == "adjust":
            if abs(error) > 13.0:
                leave = True
            else:
                delta = max(-4.0, min(4.0, error * 0.72))
                target = round(max(-13.0, min(13.0, target + delta)), 4)
    return Response(target, leave, count)


def progress(value, target):
    return round(value + min(1.15, max(-1.15, target - value)), 5)
